"""PDF storage: Supabase Storage (private bucket) or a local folder in dev.

Files are stored under random UUID names, never user-supplied names
(no path traversal, no guessing). The bucket is private and the browser
never gets a storage URL at all: the API streams the PDF only to an
authenticated user, and the frontend renders it with pdf.js (which does
not execute JavaScript embedded in PDFs).
"""
from pathlib import Path

import httpx

from .config import get_settings

def _supabase() -> bool:
    s = get_settings()
    return bool(s.supabase_url and s.supabase_service_role_key)


def _headers() -> dict:
    key = get_settings().supabase_service_role_key
    h = {"apikey": key}
    if not key.startswith("sb_secret_"):
        h["Authorization"] = f"Bearer {key}"
    return h


def _base() -> str:
    s = get_settings()
    return f"{s.supabase_url.rstrip('/')}/storage/v1"


async def put(path: str, data: bytes) -> None:
    s = get_settings()
    if not _supabase():
        dest = Path(s.local_storage_dir) / path
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(data)
        return
    async with httpx.AsyncClient(timeout=30) as c:
        r = await c.post(f"{_base()}/object/{s.storage_bucket}/{path}", content=data,
                         headers={**_headers(), "Content-Type": "application/pdf", "x-upsert": "false"})
        r.raise_for_status()


async def get(path: str) -> bytes:
    s = get_settings()
    if not _supabase():
        return (Path(s.local_storage_dir) / path).read_bytes()
    async with httpx.AsyncClient(timeout=30) as c:
        r = await c.get(f"{_base()}/object/{s.storage_bucket}/{path}", headers=_headers())
        r.raise_for_status()
        return r.content


async def remove_all() -> None:
    """Used by demo reset: empties the bucket (or local folder)."""
    s = get_settings()
    if not _supabase():
        import shutil
        shutil.rmtree(s.local_storage_dir, ignore_errors=True)
        return
    async with httpx.AsyncClient(timeout=30) as c:
        r = await c.post(f"{_base()}/object/list/{s.storage_bucket}",
                         json={"prefix": "", "limit": 1000}, headers=_headers())
        r.raise_for_status()
        names = [o["name"] for o in r.json() if o.get("id")]
        if names:
            await c.request("DELETE", f"{_base()}/object/{s.storage_bucket}",
                            json={"prefixes": names}, headers=_headers())
