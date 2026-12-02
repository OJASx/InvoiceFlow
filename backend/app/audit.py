"""Audit log writer.

The app only supplies *what happened*. The database trigger assigns the id,
timestamp, prev_hash and hash, so the application cannot forge the chain.
"""
from typing import Any
from uuid import UUID

import asyncpg


async def record(
    conn: asyncpg.Connection | asyncpg.Pool,
    action: str,
    *,
    actor_id: UUID | None = None,
    entity_type: str | None = None,
    entity_id: str | UUID | None = None,
    details: dict[str, Any] | None = None,
) -> None:
    await conn.execute(
        """insert into audit_log (actor_id, action, entity_type, entity_id, details, prev_hash, hash)
           values ($1, $2, $3, $4, $5, '', '')""",
        actor_id, action, entity_type,
        str(entity_id) if entity_id is not None else None,
        details or {},
    )


async def verify(conn: asyncpg.Connection | asyncpg.Pool) -> dict:
    row = await conn.fetchrow("select * from verify_audit_chain()")
    return dict(row)
