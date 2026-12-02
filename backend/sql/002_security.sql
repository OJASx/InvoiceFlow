-- =====================================================================
-- InvoiceFlow — 002_security.sql
-- Database-level security controls. Run after 001_schema.sql, as `postgres`.
--
--  1. Dedicated least-privilege role for the backend (invoiceflow_app)
--  2. Supabase's public API roles (anon, authenticated) get NOTHING
--  3. RLS on every table; only invoiceflow_app has policies
--  4. Append-only enforcement on stage_events, reviews, audit_log
--  5. Hash-chained audit log + verification function
--  6. Controlled demo reset (SECURITY DEFINER)
-- =====================================================================

-- ---------------------------------------------------------------------
-- 1. Backend role. Password is set separately (never committed):
--      alter role invoiceflow_app with password '...';
-- ---------------------------------------------------------------------
do $$
begin
  if not exists (select 1 from pg_roles where rolname = 'invoiceflow_app') then
    create role invoiceflow_app login noinherit;
  end if;
end $$;

grant usage on schema public to invoiceflow_app;
grant usage on schema extensions to invoiceflow_app;

-- Read everything it needs
grant select on all tables in schema public to invoiceflow_app;

-- Write only where the workflow requires it
grant insert, update on public.invoices, public.invoice_lines, public.runs to invoiceflow_app;
grant update (value, updated_at, updated_by) on public.settings to invoiceflow_app;
grant insert on public.stage_events, public.reviews, public.audit_log to invoiceflow_app;
grant usage, select on all sequences in schema public to invoiceflow_app;
-- Deliberately NOT granted: UPDATE/DELETE on audit tables, any DELETE/TRUNCATE,
-- any write on vendors / purchase_orders / po_lines / profiles.

-- ---------------------------------------------------------------------
-- 2. Supabase exposes the public schema over its REST API to the
--    `anon` and `authenticated` roles. Our frontend never talks to the
--    database directly, so those roles get no access at all.
-- ---------------------------------------------------------------------
do $$
begin
  if exists (select 1 from pg_roles where rolname = 'anon') then
    execute 'revoke all on all tables    in schema public from anon';
    execute 'revoke all on all sequences in schema public from anon';
    execute 'revoke all on all functions in schema public from anon';
    execute 'alter default privileges in schema public revoke all on tables    from anon';
    execute 'alter default privileges in schema public revoke all on functions from anon';
  end if;
  if exists (select 1 from pg_roles where rolname = 'authenticated') then
    execute 'revoke all on all tables    in schema public from authenticated';
    execute 'revoke all on all sequences in schema public from authenticated';
    execute 'revoke all on all functions in schema public from authenticated';
    execute 'alter default privileges in schema public revoke all on tables    from authenticated';
    execute 'alter default privileges in schema public revoke all on functions from authenticated';
  end if;
end $$;

-- ---------------------------------------------------------------------
-- 3. Row Level Security: on for every table. No policy = no access.
--    Only the backend role gets a policy.
-- ---------------------------------------------------------------------
do $$
declare t text;
begin
  foreach t in array array['profiles','vendors','purchase_orders','po_lines','invoices',
                           'invoice_lines','runs','stage_events','reviews','audit_log','settings']
  loop
    execute format('alter table public.%I enable row level security', t);
    execute format('drop policy if exists backend_only on public.%I', t);
    execute format('create policy backend_only on public.%I for all to invoiceflow_app
                    using (true) with check (true)', t);
  end loop;
end $$;

-- Views run with the caller's permissions, so RLS above still applies through them.
alter view public.run_effective_status set (security_invoker = true);
alter view public.po_utilisation       set (security_invoker = true);

-- ---------------------------------------------------------------------
-- 4. Append-only. Fires for every role, including table owners —
--    defence in depth on top of the missing UPDATE/DELETE grants.
-- ---------------------------------------------------------------------
create or replace function public.forbid_mutation()
returns trigger language plpgsql as $$
begin
  raise exception 'Table %.% is append-only: % is not allowed',
    tg_table_schema, tg_table_name, tg_op
    using errcode = 'insufficient_privilege';
end $$;

do $$
declare t text;
begin
  foreach t in array array['stage_events','reviews','audit_log']
  loop
    execute format('drop trigger if exists append_only on public.%I', t);
    execute format('create trigger append_only before update or delete on public.%I
                    for each row execute function public.forbid_mutation()', t);
  end loop;
end $$;

-- ---------------------------------------------------------------------
-- 5. Hash-chained audit log.
--    hash_n = sha256( hash_{n-1} || canonical(row_n) )
--    Editing, deleting or reordering any row breaks every hash after it.
--    The database computes the hash itself, so the app cannot forge it.
-- ---------------------------------------------------------------------
create or replace function public.audit_canonical(
  p_id bigint, p_occurred_at timestamptz, p_actor uuid, p_action text,
  p_entity_type text, p_entity_id text, p_details jsonb)
returns text language sql immutable as $$
  select concat_ws('|',
    p_id::text,
    ((extract(epoch from p_occurred_at) * 1000000)::bigint)::text,   -- timezone-independent
    coalesce(p_actor::text, 'system'),
    p_action,
    coalesce(p_entity_type, ''),
    coalesce(p_entity_id, ''),
    p_details::text)                                                    -- jsonb text is canonical
$$;

create or replace function public.audit_chain_insert()
returns trigger language plpgsql
set search_path = public, extensions, pg_temp
as $$
declare
  v_prev text;
begin
  -- Serialize writers so the chain has exactly one "previous" row.
  perform pg_advisory_xact_lock(hashtext('invoiceflow.audit_chain'));

  -- Assign id and time *after* taking the lock so id order == chain order.
  new.id          := nextval(pg_get_serial_sequence('public.audit_log', 'id'));
  new.occurred_at := clock_timestamp();

  select hash into v_prev from public.audit_log order by id desc limit 1;
  new.prev_hash := coalesce(v_prev, repeat('0', 64));     -- genesis
  new.hash := encode(
    digest(new.prev_hash || public.audit_canonical(
             new.id, new.occurred_at, new.actor_id, new.action,
             new.entity_type, new.entity_id, new.details), 'sha256'),
    'hex');
  return new;
end $$;

-- id is assigned inside the trigger (after the lock), not by the column default.
alter table public.audit_log alter column id drop default;
alter sequence public.audit_log_id_seq owned by public.audit_log.id;

drop trigger if exists audit_chain on public.audit_log;
create trigger audit_chain before insert on public.audit_log
  for each row execute function public.audit_chain_insert();

-- Walks the chain and reports the first broken link.
create or replace function public.verify_audit_chain()
returns table (ok boolean, entries_checked bigint, broken_at_id bigint, reason text)
language plpgsql stable
set search_path = public, extensions, pg_temp
as $$
declare
  r          record;
  v_expected text := repeat('0', 64);
  v_calc     text;
  v_count    bigint := 0;
begin
  for r in select * from public.audit_log order by id loop
    v_count := v_count + 1;
    if r.prev_hash <> v_expected then
      return query select false, v_count, r.id, 'prev_hash does not match previous entry (row deleted or reordered)';
      return;
    end if;
    v_calc := encode(digest(r.prev_hash || public.audit_canonical(
                r.id, r.occurred_at, r.actor_id, r.action,
                r.entity_type, r.entity_id, r.details), 'sha256'), 'hex');
    if r.hash <> v_calc then
      return query select false, v_count, r.id, 'content hash mismatch (row was modified)';
      return;
    end if;
    v_expected := r.hash;
  end loop;
  return query select true, v_count, null::bigint, 'chain intact';
end $$;

-- ---------------------------------------------------------------------
-- 6. Settings defaults + controlled demo reset.
-- ---------------------------------------------------------------------
create or replace function public.apply_default_settings()
returns void language sql
set search_path = public, pg_temp
as $$
  insert into public.settings (key, value, description) values
    ('price_tolerance_pct',    '2',      'Allowed % variance between invoice and PO amounts'),
    ('price_tolerance_abs',    '500',    'Allowed absolute variance in INR (the lower of % and absolute applies)'),
    ('arithmetic_tolerance',   '1.00',   'Max INR difference when line items + tax are summed against the stated total'),
    ('duplicate_window_days',  '7',      'Invoices from the same vendor with the same amount within this many days are probable duplicates'),
    ('min_field_confidence',   '0.80',   'Extraction confidence below this on a critical field sends the invoice to review'),
    ('vendor_fuzzy_threshold', '88',     'Minimum name-similarity score (0-100) to match a vendor without a GSTIN'),
    ('auto_approve_limit',     '200000', 'Invoices above this INR total always need a human approver')
  on conflict (key) do update
    set value = excluded.value, description = excluded.description,
        updated_at = now(), updated_by = null;
$$;

-- The app role cannot TRUNCATE or DELETE anything. This one function,
-- owned by postgres, can wipe transactional data — and it records itself
-- as the new genesis entry of the audit chain.
create or replace function public.demo_reset(p_actor uuid)
returns void language plpgsql security definer
set search_path = public, extensions, pg_temp
as $$
begin
  if not exists (select 1 from public.profiles where id = p_actor and role = 'admin') then
    raise exception 'demo_reset requires an admin' using errcode = 'insufficient_privilege';
  end if;
  truncate public.stage_events, public.reviews, public.runs,
           public.invoice_lines, public.invoices, public.audit_log
    restart identity;
  perform public.apply_default_settings();
  insert into public.audit_log (actor_id, action, entity_type, details, prev_hash, hash)
  values (p_actor, 'demo.reset', 'system', '{"note":"transactional data wiped; chain restarted"}', '', '');
end $$;

revoke all on function public.demo_reset(uuid)       from public;
revoke all on function public.verify_audit_chain()   from public;
grant execute on function public.demo_reset(uuid)     to invoiceflow_app;
grant execute on function public.verify_audit_chain() to invoiceflow_app;

select public.apply_default_settings();
