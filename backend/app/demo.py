"""Demo reset: wipe transactional data and restore the seeded invoice history.

The wipe itself happens inside the database (`demo_reset`, SECURITY DEFINER),
because the app role is not allowed to delete or truncate anything.
"""
import hashlib
from uuid import UUID

from . import audit
from .crypto import bank_hmac, last4
from .db import pool
from .fixtures import GST_RATE, SEED_INVOICES, VENDORS
from .normalize import norm_invoice_number


async def reset(actor_id: UUID) -> dict:
    vendors_by_code = {v["code"]: v for v in VENDORS}
    async with pool().acquire() as conn:
        async with conn.transaction():
            await conn.execute("select demo_reset($1)", actor_id)

            vendor_ids = {r["code"]: r["id"] for r in await conn.fetch("select id, code from vendors")}
            po_ids = {r["po_number"]: r["id"] for r in await conn.fetch("select id, po_number from purchase_orders")}

            for inv in SEED_INVOICES:
                v = vendors_by_code[inv["vendor"]]
                sub = round(sum(q * p for _, q, p in inv["lines"]), 2)
                tax = round(sub * GST_RATE, 2)
                total = round(sub + tax, 2)
                fake_sha = hashlib.sha256(f"seed:{inv['invoice_number']}".encode()).hexdigest()

                invoice_id = await conn.fetchval(
                    """insert into invoices (original_filename, storage_path, file_sha256, file_size,
                         page_count, pdf_kind, vendor_id, po_id, po_match_method, invoice_number,
                         invoice_number_norm, invoice_date, subtotal, tax_amount, total_amount,
                         vendor_gstin, bank_account_hmac, bank_account_last4, bank_ifsc, is_seed, created_at)
                       values ($1,'seed/none',$2,0,1,'digital',$3,$4,'explicit',$5,$6,$7,$8,$9,$10,
                               $11,$12,$13,$14,true, $7::date + time '10:00')
                       returning id""",
                    f"{inv['invoice_number'].replace('/', '-')}.pdf", fake_sha,
                    vendor_ids[inv["vendor"]], po_ids[inv["po_number"]],
                    inv["invoice_number"], norm_invoice_number(inv["invoice_number"]),
                    inv["invoice_date"], sub, tax, total, v["gstin"],
                    bank_hmac(v["bank_account"]), last4(v["bank_account"]), v["bank_ifsc"],
                )
                for i, (desc, q, p) in enumerate(inv["lines"], start=1):
                    await conn.execute(
                        """insert into invoice_lines (invoice_id, line_no, description, quantity, unit_price, amount)
                           values ($1,$2,$3,$4,$5,$6)""",
                        invoice_id, i, desc, q, p, round(q * p, 2))

                run_id = await conn.fetchval(
                    """insert into runs (invoice_id, status, decision, reasons, started_at, finished_at, created_at, approved_amount)
                       values ($1,'completed','approved',$2, $3::date + time '10:00',
                               $3::date + time '10:00:07', $3::date + time '10:00', $4)
                       returning id""",
                    invoice_id,
                    [{"rule": "seed", "severity": "pass",
                      "message": "Historical invoice, approved before this demo started"}],
                    inv["invoice_date"], total)
                await conn.execute(
                    """insert into stage_events (run_id, seq, stage, status, message)
                       values ($1, 1, 'seed', 'info', 'Pre-seeded historical invoice (approved)')""",
                    run_id)

            await audit.record(conn, "demo.seeded", actor_id=actor_id, entity_type="system",
                               details={"seed_invoices": len(SEED_INVOICES)})
    return {"ok": True, "seed_invoices": len(SEED_INVOICES)}
