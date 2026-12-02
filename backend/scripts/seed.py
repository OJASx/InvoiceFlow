"""Seed master data, demo users and demo history.

Usage (from backend/):
    uv run python -m scripts.seed              # Supabase: creates users via Auth admin API
    uv run python -m scripts.seed --local      # local Postgres: inserts into auth.users directly

Needs in .env:
    ADMIN_DATABASE_URL   postgres-role connection (master data is read-only to the app role)
    DATABASE_URL         invoiceflow_app connection (used for the demo reset)
    DEMO_PASSWORD        password for the three demo accounts
    SUPABASE_URL, SUPABASE_SERVICE_ROLE_KEY   (Supabase mode only)
"""

import argparse
import asyncio
import os
import sys
from uuid import UUID

import asyncpg
import httpx
from dotenv import load_dotenv

from app import db, demo
from app.config import get_settings
from app.crypto import bank_hmac, is_valid_gstin, last4
from app.fixtures import PURCHASE_ORDERS, VENDORS, po_total

DEMO_USERS = [
    ("admin@invoiceflow.demo", "Admin", "admin"),
    ("approver@invoiceflow.demo", "Approver", "approver"),
    ("clerk@invoiceflow.demo", "Clerk", "clerk"),
]


def _env(name: str) -> str:
    v = os.environ.get(name)
    if not v:
        sys.exit(f"Missing environment variable: {name}")
    return v


async def create_supabase_user(
    client: httpx.AsyncClient, email: str, password: str
) -> str:
    s = get_settings()
    key = s.supabase_service_role_key
    headers = {"apikey": key}
    if not key.startswith(
        "sb_secret_"
    ):  # legacy service_role JWT also goes in Authorization
        headers["Authorization"] = f"Bearer {key}"
    base = f"{s.supabase_url.rstrip('/')}/auth/v1/admin/users"
    r = await client.post(
        base,
        headers=headers,
        json={"email": email, "password": password, "email_confirm": True},
    )
    if r.status_code in (200, 201):
        return r.json()["id"]
    # Already exists -> find it
    r2 = await client.get(base, headers=headers, params={"per_page": 1000})
    r2.raise_for_status()
    for u in r2.json().get("users", []):
        if u["email"] == email:
            return u["id"]
    raise RuntimeError(
        f"Could not create or find user {email}: {r.status_code} {r.text}"
    )


async def main(local: bool) -> None:
    password = _env("DEMO_PASSWORD")
    admin = await asyncpg.connect(_env("ADMIN_DATABASE_URL"), statement_cache_size=0)

    # --- users ---------------------------------------------------------------
    user_ids: dict[str, str] = {}
    async with httpx.AsyncClient(timeout=20) as client:
        for email, name, role in DEMO_USERS:
            if local:
                uid = await admin.fetchval(
                    """insert into auth.users (email) values ($1)
                       on conflict do nothing returning id""",
                    email,
                ) or await admin.fetchval(
                    "select id from auth.users where email=$1", email
                )
            else:
                uid = await create_supabase_user(client, email, password)
            await admin.execute(
                """insert into profiles (id, email, full_name, role) values ($1,$2,$3,$4)
                   on conflict (id) do update set full_name=excluded.full_name, role=excluded.role""",
                UUID(str(uid)),
                email,
                name,
                role,
            )
            user_ids[role] = str(uid)
            print(f"  user  {role:<9} {email}")

    # --- vendors -------------------------------------------------------------
    for v in VENDORS:
        assert is_valid_gstin(v["gstin"]), v["gstin"]
        await admin.execute(
            """insert into vendors (code, name, aliases, gstin, bank_account_hmac,
                                    bank_account_last4, bank_ifsc, status)
               values ($1,$2,$3,$4,$5,$6,$7,$8)
               on conflict (code) do update set name=excluded.name, aliases=excluded.aliases,
                 gstin=excluded.gstin, bank_account_hmac=excluded.bank_account_hmac,
                 bank_account_last4=excluded.bank_account_last4, bank_ifsc=excluded.bank_ifsc,
                 status=excluded.status""",
            v["code"],
            v["name"],
            v["aliases"],
            v["gstin"],
            bank_hmac(v["bank_account"]),
            last4(v["bank_account"]),
            v["bank_ifsc"],
            v["status"],
        )
        print(f"  vendor {v['code']} {v['name']} ({v['status']})")

    # --- purchase orders -----------------------------------------------------
    for po in PURCHASE_ORDERS:
        vid = await admin.fetchval("select id from vendors where code=$1", po["vendor"])
        po_id = await admin.fetchval(
            """insert into purchase_orders (po_number, vendor_id, issued_on, total_amount)
               values ($1,$2,$3,$4)
               on conflict (po_number) do update set vendor_id=excluded.vendor_id,
                 issued_on=excluded.issued_on, total_amount=excluded.total_amount
               returning id""",
            po["po_number"],
            vid,
            po["issued_on"],
            po_total(po),
        )
        await admin.execute("delete from po_lines where po_id=$1", po_id)
        for i, (desc, q, p) in enumerate(po["lines"], start=1):
            await admin.execute(
                "insert into po_lines (po_id, line_no, description, quantity, unit_price) values ($1,$2,$3,$4,$5)",
                po_id,
                i,
                desc,
                q,
                p,
            )
        print(f"  po     {po['po_number']} {po['vendor']} INR {po_total(po):,.2f}")
    await admin.close()

    # --- demo history (through the app role, like the API does) --------------
    await db.connect()
    result = await demo.reset(UUID(user_ids["admin"]))
    await db.disconnect()
    print(f"  demo   reset done, {result['seed_invoices']} historical invoices seeded")


if __name__ == "__main__":
    load_dotenv()
    ap = argparse.ArgumentParser()
    ap.add_argument(
        "--local", action="store_true", help="insert users into auth.users directly"
    )
    asyncio.run(main(ap.parse_args().local))
