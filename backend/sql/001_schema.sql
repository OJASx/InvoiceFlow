-- =====================================================================
-- InvoiceFlow — 001_schema.sql
-- Core tables. Run in the Supabase SQL editor (or psql) as `postgres`.
-- =====================================================================

create schema if not exists extensions;
create extension if not exists pgcrypto with schema extensions;

-- ---------------------------------------------------------------------
-- Users & roles
-- Supabase Auth owns auth.users (login, passwords, JWTs).
-- We keep only the app-level role here.
-- ---------------------------------------------------------------------
create table if not exists public.profiles (
    id          uuid primary key references auth.users(id) on delete cascade,
    email       text not null,
    full_name   text not null,
    role        text not null check (role in ('clerk', 'approver', 'admin')),
    created_at  timestamptz not null default now()
);

-- ---------------------------------------------------------------------
-- Master data
-- ---------------------------------------------------------------------
create table if not exists public.vendors (
    id                 uuid primary key default gen_random_uuid(),
    code               text not null unique,              -- e.g. V-001
    name               text not null,
    aliases            text[] not null default '{}',      -- trading names seen on invoices
    gstin              text not null unique,
    -- Bank account is NEVER stored in plaintext:
    -- HMAC-SHA256(server secret, account number) for comparison + last 4 for display.
    bank_account_hmac  text not null,
    bank_account_last4 text not null check (bank_account_last4 ~ '^[0-9]{4}$'),
    bank_ifsc          text not null check (bank_ifsc ~ '^[A-Z]{4}0[A-Z0-9]{6}$'),
    status             text not null default 'approved' check (status in ('approved', 'blocked')),
    created_at         timestamptz not null default now()
);

create table if not exists public.purchase_orders (
    id            uuid primary key default gen_random_uuid(),
    po_number     text not null unique,                    -- e.g. PO-2026-0142
    vendor_id     uuid not null references public.vendors(id),
    issued_on     date not null,
    total_amount  numeric(14,2) not null check (total_amount > 0),   -- INR, tax inclusive
    status        text not null default 'open' check (status in ('open', 'closed')),
    created_at    timestamptz not null default now()
);

create table if not exists public.po_lines (
    id          uuid primary key default gen_random_uuid(),
    po_id       uuid not null references public.purchase_orders(id) on delete cascade,
    line_no     int  not null,
    description text not null,
    quantity    numeric(12,3) not null check (quantity > 0),
    unit_price  numeric(14,2) not null check (unit_price >= 0),     -- INR, pre-tax
    tax_rate    numeric(5,2)  not null default 18.00,               -- GST %
    unique (po_id, line_no)
);

-- ---------------------------------------------------------------------
-- Transactional data
-- ---------------------------------------------------------------------
create table if not exists public.invoices (
    id                  uuid primary key default gen_random_uuid(),
    uploaded_by         uuid references public.profiles(id),
    original_filename   text not null,
    storage_path        text not null,                     -- random UUID path, never user-supplied
    file_sha256         text not null,
    file_size           int  not null,
    page_count          int,
    pdf_kind            text check (pdf_kind in ('digital', 'scanned')),

    -- resolved references (null until matched)
    vendor_id           uuid references public.vendors(id),
    po_id               uuid references public.purchase_orders(id),
    po_match_method     text check (po_match_method in ('explicit', 'inferred')),

    -- normalized extracted header
    invoice_number      text,
    invoice_number_norm text,
    invoice_date        date,
    subtotal            numeric(14,2),
    tax_amount          numeric(14,2),
    total_amount        numeric(14,2),
    currency            text default 'INR',
    vendor_gstin        text,
    bank_account_hmac   text,
    bank_account_last4  text,
    bank_ifsc           text,

    extracted           jsonb,                             -- raw model output, for transparency
    is_seed             boolean not null default false,    -- pre-seeded history for demos
    created_at          timestamptz not null default now()
);
create index if not exists invoices_vendor_idx   on public.invoices (vendor_id);
create index if not exists invoices_po_idx       on public.invoices (po_id);
create index if not exists invoices_sha_idx      on public.invoices (file_sha256);
create index if not exists invoices_numnorm_idx  on public.invoices (vendor_id, invoice_number_norm);

create table if not exists public.invoice_lines (
    id          uuid primary key default gen_random_uuid(),
    invoice_id  uuid not null references public.invoices(id) on delete cascade,
    line_no     int  not null,
    description text not null,
    quantity    numeric(12,3),
    unit_price  numeric(14,2),
    amount      numeric(14,2),
    unique (invoice_id, line_no)
);

-- One run per processing attempt of an invoice.
create table if not exists public.runs (
    id                uuid primary key default gen_random_uuid(),
    invoice_id        uuid not null references public.invoices(id) on delete cascade,
    status            text not null default 'queued'
                        check (status in ('queued', 'running', 'completed', 'failed')),
    -- system decision
    decision          text check (decision in ('approved', 'needs_review', 'rejected')),
    reasons           jsonb not null default '[]'::jsonb,
    approvable_amount numeric(14,2),
    -- human decision (only for needs_review)
    review_status     text check (review_status in ('pending', 'approved', 'rejected')),
    started_at        timestamptz,
    finished_at       timestamptz,
    error             text,
    created_at        timestamptz not null default now()
);
create index if not exists runs_created_idx on public.runs (created_at desc);
create index if not exists runs_invoice_idx on public.runs (invoice_id);

-- Effective financial state of a run:
--   'approved' -> counts as billed against the PO
--   'pending'  -> counts as committed (awaiting human review)
--   'excluded' -> rejected / failed / still processing
create or replace view public.run_effective_status as
select r.id as run_id,
       r.invoice_id,
       case
         when r.decision = 'approved'                                   then 'approved'
         when r.decision = 'needs_review' and r.review_status = 'approved' then 'approved'
         when r.decision = 'needs_review' and r.review_status = 'pending'  then 'pending'
         else 'excluded'
       end as effective_status
from public.runs r;

-- PO utilisation breakout: approved | pending | remaining
create or replace view public.po_utilisation as
select po.id as po_id,
       po.po_number,
       po.vendor_id,
       po.total_amount,
       coalesce(sum(i.total_amount) filter (where s.effective_status = 'approved'), 0) as approved_amount,
       coalesce(sum(i.total_amount) filter (where s.effective_status = 'pending'),  0) as pending_amount,
       po.total_amount
         - coalesce(sum(i.total_amount) filter (where s.effective_status in ('approved','pending')), 0)
         as remaining_amount
from public.purchase_orders po
left join public.invoices i on i.po_id = po.id
left join public.run_effective_status s on s.invoice_id = i.id
group by po.id;

-- Live-run trace. Append-only (see 002_security.sql).
create table if not exists public.stage_events (
    id           bigserial primary key,
    run_id       uuid not null references public.runs(id) on delete cascade,
    seq          int  not null,
    stage        text not null,
    status       text not null check (status in ('running', 'pass', 'warn', 'fail', 'info')),
    message      text not null,
    evidence     jsonb not null default '{}'::jsonb,
    duration_ms  int,
    created_at   timestamptz not null default now(),
    unique (run_id, seq)
);

-- Human review actions. Append-only.
create table if not exists public.reviews (
    id          uuid primary key default gen_random_uuid(),
    run_id      uuid not null references public.runs(id) on delete cascade,
    reviewer_id uuid not null references public.profiles(id),
    action      text not null check (action in ('approve', 'reject')),
    note        text not null check (length(trim(note)) >= 5),
    created_at  timestamptz not null default now()
);

-- Tamper-evident audit log. Append-only + hash chained (see 002_security.sql).
create table if not exists public.audit_log (
    id           bigserial primary key,
    occurred_at  timestamptz not null default now(),
    actor_id     uuid,                       -- null = system
    action       text not null,              -- e.g. invoice.uploaded, run.decided, review.approved
    entity_type  text,
    entity_id    text,
    details      jsonb not null default '{}'::jsonb,
    prev_hash    text not null,
    hash         text not null
);

-- Tunable business rules.
create table if not exists public.settings (
    key          text primary key,
    value        jsonb not null,
    description  text not null,
    updated_at   timestamptz not null default now(),
    updated_by   uuid references public.profiles(id)
);
