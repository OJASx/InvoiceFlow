"""Stage events: persisted first, then broadcast to live viewers.

Because every event is in the database, the live view and the replay of
an old run are the same thing: read history, then follow live updates.
(Single backend instance -> in-memory fan-out is enough. With several
instances this would become Postgres LISTEN/NOTIFY or Redis pub/sub.)
"""
import asyncio
import time
from collections import defaultdict
from typing import Any
from uuid import UUID

from .db import pool

_subscribers: dict[UUID, set[asyncio.Queue]] = defaultdict(set)


def subscribe(run_id: UUID) -> asyncio.Queue:
    q: asyncio.Queue = asyncio.Queue()
    _subscribers[run_id].add(q)
    return q


def unsubscribe(run_id: UUID, q: asyncio.Queue) -> None:
    _subscribers[run_id].discard(q)
    if not _subscribers[run_id]:
        _subscribers.pop(run_id, None)


def publish(run_id: UUID, message: dict) -> None:
    for q in list(_subscribers.get(run_id, ())):
        q.put_nowait(message)


class StageEmitter:
    """Used by the pipeline: `async with emitter.stage("extract", "Reading invoice") as st:`"""

    def __init__(self, run_id: UUID):
        self.run_id = run_id
        self.seq = 0

    async def emit(self, stage: str, status: str, message: str,
                   evidence: dict[str, Any] | None = None, duration_ms: int | None = None) -> None:
        self.seq += 1
        row = await pool().fetchrow(
            """insert into stage_events (run_id, seq, stage, status, message, evidence, duration_ms)
               values ($1,$2,$3,$4,$5,$6,$7)
               returning seq, stage, status, message, evidence, duration_ms, created_at""",
            self.run_id, self.seq, stage, status, message, evidence or {}, duration_ms)
        publish(self.run_id, {"type": "stage", **_jsonable(dict(row))})

    def stage(self, name: str, running_message: str) -> "_Stage":
        return _Stage(self, name, running_message)


class _Stage:
    def __init__(self, em: StageEmitter, name: str, running_message: str):
        self.em, self.name, self.running_message = em, name, running_message
        self.status, self.message, self.evidence = "pass", "", {}

    def set(self, status: str, message: str, **evidence: Any) -> None:
        self.status, self.message = status, message
        self.evidence.update(evidence)

    async def __aenter__(self) -> "_Stage":
        self.t0 = time.perf_counter()
        await self.em.emit(self.name, "running", self.running_message)
        return self

    async def __aexit__(self, exc_type, exc, tb) -> bool:
        ms = int((time.perf_counter() - self.t0) * 1000)
        if exc is not None:
            await self.em.emit(self.name, "fail", f"Stage failed: {exc}", {"error": type(exc).__name__}, ms)
            return False
        await self.em.emit(self.name, self.status, self.message or "Done", _jsonable(self.evidence), ms)
        return False


def _jsonable(obj: Any) -> Any:
    from datetime import date, datetime
    from decimal import Decimal
    if isinstance(obj, dict):
        return {k: _jsonable(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_jsonable(v) for v in obj]
    if isinstance(obj, Decimal):
        return float(obj)
    if isinstance(obj, (datetime, date)):
        return obj.isoformat()
    if isinstance(obj, UUID):
        return str(obj)
    return obj
