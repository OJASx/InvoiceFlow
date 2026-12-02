"""Postgres connection pool (asyncpg).

We connect as `invoiceflow_app`, a role that can only do what the workflow
needs (see sql/002_security.sql). Even if the API were fully compromised,
that role cannot delete data or rewrite the audit trail.
"""
import json

import asyncpg

from .config import get_settings

_pool: asyncpg.Pool | None = None


async def _init_conn(conn: asyncpg.Connection) -> None:
    # Return jsonb columns as Python objects instead of strings.
    for t in ("json", "jsonb"):
        await conn.set_type_codec(t, encoder=json.dumps, decoder=json.loads, schema="pg_catalog")


async def connect() -> None:
    global _pool
    _pool = await asyncpg.create_pool(
        get_settings().database_url,
        min_size=1,
        max_size=10,
        # Required for Supabase's transaction-mode pooler (no prepared statements).
        statement_cache_size=0,
        init=_init_conn,
    )


async def disconnect() -> None:
    if _pool:
        await _pool.close()


def pool() -> asyncpg.Pool:
    if _pool is None:
        raise RuntimeError("Database pool not initialised")
    return _pool
