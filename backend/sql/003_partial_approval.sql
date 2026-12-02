-- =====================================================================
-- InvoiceFlow — 003_partial_approval.sql
-- An approval is for an *amount*, not just a yes/no. When an invoice
-- overruns its PO, approving it approves only what the PO still allows;
-- the rest stays unpaid. PO utilisation counts approved amounts, not totals.
-- Run after 002_security.sql, as `postgres`. Safe to re-run.
-- =====================================================================
alter table public.runs add column if not exists approved_amount numeric(14,2);

create or replace view public.po_utilisation with (security_invoker = true) as
select po.id as po_id,
       po.po_number,
       po.vendor_id,
       po.total_amount,
       coalesce(sum(coalesce(r.approved_amount, i.total_amount))
                filter (where s.effective_status = 'approved'), 0)                 as approved_amount,
       coalesce(sum(i.total_amount) filter (where s.effective_status = 'pending'), 0) as pending_amount,
       po.total_amount
         - coalesce(sum(coalesce(r.approved_amount, i.total_amount))
                    filter (where s.effective_status = 'approved'), 0)
         - coalesce(sum(i.total_amount) filter (where s.effective_status = 'pending'), 0)
         as remaining_amount
from public.purchase_orders po
left join public.invoices i on i.po_id = po.id
left join public.runs r on r.invoice_id = i.id
left join public.run_effective_status s on s.run_id = r.id
group by po.id;

grant select on public.po_utilisation to invoiceflow_app;
