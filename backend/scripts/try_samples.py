"""Smoke test against a running API: logs in as the demo clerk via Supabase
Auth and pushes every bundled sample through the real pipeline.

    uv run uvicorn app.main:app            # terminal 1
    uv run python -m scripts.try_samples   # terminal 2

Needs SUPABASE_URL, SUPABASE_PUBLISHABLE_KEY and DEMO_PASSWORD in .env.
Run a demo reset first (the seed script does one) so duplicates/budgets start clean.
"""
import json
import os
import sys
import time

import httpx
from dotenv import load_dotenv

load_dotenv()
API = os.environ.get("API_URL", "http://localhost:8000/api")


def login(email: str) -> str:
    r = httpx.post(f"{os.environ['SUPABASE_URL'].rstrip('/')}/auth/v1/token",
                   params={"grant_type": "password"},
                   headers={"apikey": os.environ["SUPABASE_PUBLISHABLE_KEY"]},
                   json={"email": email, "password": os.environ["DEMO_PASSWORD"]}, timeout=20)
    if r.status_code != 200:
        sys.exit(f"Login failed for {email}: {r.status_code} {r.text}")
    return r.json()["access_token"]


def main() -> None:
    h = {"Authorization": f"Bearer {login('clerk@invoiceflow.demo')}"}
    with httpx.Client(timeout=60, headers=h) as c:
        samples = c.get(f"{API}/samples").raise_for_status().json()
        for s in samples:
            run_id = c.post(f"{API}/samples/{s['file']}/run").raise_for_status().json()["run_id"]
            for _ in range(90):
                d = c.get(f"{API}/runs/{run_id}").json()
                if d["status"] in ("completed", "failed"):
                    break
                time.sleep(1)
            mark = "OK" if d["decision"] == s["expect"] else "XX"
            print(f"{mark} {s['file']:<36} {d['decision']:<13} expect={s['expect']}  ({d['seconds'] or 0:.1f}s)")
            for x in d["reasons"]:
                if x["severity"] != "pass":
                    print(f"     [{x['severity']}] {x['title']}")
            time.sleep(7)   # stay under the 10/minute upload limit


if __name__ == "__main__":
    main()
