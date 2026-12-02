"""Invoice, run, review, stats and settings endpoints."""
import asyncio
import hashlib
import json
import time
from collections import defaultdict, deque
from pathlib import Path
from uuid import UUID, uuid4

import jwt
from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, UploadFile, status
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel, Field

from . import audit, events, storage
from .auth import User, current_user, require_role
from .config import get_settings
from .db import pool
from .inspect_pdf import PdfRejected, validate_upload
from .pipeline import run_pipeline

router = APIRouter(prefix="/api")
SAMPLES_DIR = Path(__file__).resolve().parent.parent / "samples"

# Background tasks must be referenced or they can be garbage-collected mid-run.
_tasks: set[asyncio.Task] = set()


# ---------------------------------------------------------------------------
# Rate limiting: per user, sliding window. Each upload costs an AI call, so
# without this anyone with an account could burn the quota (cost DoS).
# ---------------------------------------------------------------------------
_hits: dict[UUID, deque] = defaultdict(deque)


def _rate_limit(user: User) -> None:
    count, per = get_settings().upload_rate_limit.split("/")
    window = {"second": 1, "minute": 60, "hour": 3600}[per]
    now, q = time.monotonic(), _hits[user.id]
    while q and now - q[0] > window:
        q.popleft()
    if len(q) >= int(count):
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS,
                            f"Upload limit reached ({count} per {per}). Try again shortly.")
    q.append(now)


# ---------------------------------------------------------------------------
# Ingestion (shared by uploads and bundled samples)
# ---------------------------------------------------------------------------
async def _ingest(data: bytes, filename: str, user: User) -> dict:
    s = get_settings()
    try:
        pages = validate_upload(data, s.max_pdf_pages)
    except PdfRejected as e:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(e))

    sha = hashlib.sha256(data).hexdigest()
    path = f"{uuid4()}.pdf"
    await storage.put(path, data)
    safe_name = "".join(ch for ch in filename if ch.isalnum() or ch in "._- ")[:120] or "invoice.pdf"

    async with pool().acquire() as conn, conn.transaction():
        invoice_id = await conn.fetchval(
            """insert into invoices (uploaded_by, original_filename, storage_path, file_sha256,
                                     file_size, page_count)
               values ($1,$2,$3,$4,$5,$6) returning id""",
            user.id, safe_name, path, sha, len(data), pages)
        run_id = await conn.fetchval("insert into runs (invoice_id) values ($1) returning id", invoice_id)
        await audit.record(conn, "invoice.uploaded", actor_id=user.id, entity_type="invoice",
                           entity_id=invoice_id, details={"filename": safe_name, "sha256": sha,
                                                          "size": len(data), "run_id": str(run_id)})

    task = asyncio.create_task(run_pipeline(run_id, invoice_id, data, user.id, safe_name))
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)
    return {"run_id": str(run_id), "invoice_id": str(invoice_id)}


@router.post("/invoices", status_code=202)
async def upload_invoice(file: UploadFile = File(...),
                         user: User = Depends(require_role("clerk", "admin"))):
    _rate_limit(user)
    limit = get_settings().max_upload_mb * 1024 * 1024
    data = await file.read(limit + 1)          # never read more than the limit
    if len(data) > limit:
        raise HTTPException(status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                            f"File exceeds {get_settings().max_upload_mb} MB")
    return await _ingest(data, file.filename or "invoice.pdf", user)


def _manifest() -> list[dict]:
    path = SAMPLES_DIR / "manifest.json"
    return json.loads(path.read_text()) if path.exists() else []


@router.get("/samples")
async def list_samples(_: User = Depends(current_user)):
    return [{k: m[k] for k in ("file", "title", "story", "expect")} for m in _manifest()]


@router.post("/samples/{name}/run", status_code=202)
async def run_sample(name: str, user: User = Depends(require_role("clerk", "admin"))):
    allowed = {m["file"] for m in _manifest()}          # whitelist: no path traversal
    if name not in allowed:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Unknown sample")
    _rate_limit(user)
    return await _ingest((SAMPLES_DIR / name).read_bytes(), name, user)


# ---------------------------------------------------------------------------
# Live stream (Server-Sent Events)
# EventSource can't send an Authorization header, and putting the main JWT
# in a URL would leak it into logs. So the client trades its JWT for a
# 5-minute token that is valid for one run only.
# ---------------------------------------------------------------------------
@router.post("/runs/{run_id}/stream-token")
async def stream_token(run_id: UUID, user: User = Depends(current_user)):
    if not await pool().fetchval("select 1 from runs where id=$1", run_id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Run not found")
    token = jwt.encode({"sub": str(user.id), "run": str(run_id), "typ": "stream",
                        "exp": int(time.time()) + 300},
                       get_settings().stream_token_secret, algorithm="HS256")
    return {"token": token}


@router.get("/runs/{run_id}/events")
async def stream_events(run_id: UUID, request: Request, token: str = Query(...)):
    try:
        claims = jwt.decode(token, get_settings().stream_token_secret, algorithms=["HS256"])
    except jwt.PyJWTError:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid stream token")
    if claims.get("typ") != "stream" or claims.get("run") != str(run_id):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Token not valid for this run")

    async def gen():
        q = events.subscribe(run_id)            # subscribe first so nothing is missed
        try:
            sent = 0
            for row in await pool().fetch(
                    """select seq, stage, status, message, evidence, duration_ms, created_at
                       from stage_events where run_id=$1 order by seq""", run_id):
                sent = row["seq"]
                yield _sse("stage", events._jsonable(dict(row)))
            run = await pool().fetchrow("select status, decision from runs where id=$1", run_id)
            if run["status"] in ("completed", "failed"):
                yield _sse("done", {"decision": run["decision"]})
                return
            while True:
                if await request.is_disconnected():
                    return
                try:
                    msg = await asyncio.wait_for(q.get(), timeout=15)
                except asyncio.TimeoutError:
                    yield ": keep-alive\n\n"
                    continue
                if msg["type"] == "stage":
                    if msg["seq"] <= sent:      # already sent from history
                        continue
                    sent = msg["seq"]
                    yield _sse("stage", {k: v for k, v in msg.items() if k != "type"})
                else:
                    yield _sse("done", msg)
                    return
        finally:
            events.unsubscribe(run_id, q)

    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


def _sse(event: str, data: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(data, default=str)}\n\n"


# ---------------------------------------------------------------------------
# Runs
# ---------------------------------------------------------------------------
RUN_LIST_SQL = """
select r.id, r.status, r.decision, r.review_status, r.approvable_amount, r.approved_amount,
       r.created_at,
       r.finished_at, extract(epoch from (r.finished_at - r.started_at)) as seconds,
       i.id as invoice_id, i.original_filename, i.invoice_number, i.invoice_date,
       i.total_amount, i.pdf_kind, i.is_seed, i.po_match_method,
       v.name as vendor_name, v.code as vendor_code, po.po_number,
       p.full_name as uploaded_by_name,
       coalesce(jsonb_array_length(
         (select jsonb_agg(x) from jsonb_array_elements(r.reasons) x
          where x->>'severity' in ('soft','hard'))), 0) as issue_count
from runs r
join invoices i on i.id = r.invoice_id
left join vendors v on v.id = i.vendor_id
left join purchase_orders po on po.id = i.po_id
left join profiles p on p.id = i.uploaded_by
"""


@router.get("/runs")
async def list_runs(decision: str | None = None, q: str | None = None,
                    limit: int = Query(50, le=200), _: User = Depends(current_user)):
    where, args = [], []
    if decision == "pending_review":
        where.append("r.decision = 'needs_review' and r.review_status = 'pending'")
    elif decision in ("approved", "needs_review", "rejected"):
        args.append(decision)
        where.append(f"r.decision = ${len(args)}")
    if q:
        args.append(f"%{q}%")
        n = len(args)
        where.append(f"(i.invoice_number ilike ${n} or v.name ilike ${n} or po.po_number ilike ${n}"
                     f" or i.original_filename ilike ${n})")
    args.append(limit)
    sql = (RUN_LIST_SQL + (" where " + " and ".join(where) if where else "")
           + f" order by r.created_at desc limit ${len(args)}")
    return [events._jsonable(dict(r)) for r in await pool().fetch(sql, *args)]


@router.get("/runs/{run_id}")
async def run_detail(run_id: UUID, _: User = Depends(current_user)):
    p = pool()
    run = await p.fetchrow(RUN_LIST_SQL + " where r.id = $1", run_id)
    if not run:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Run not found")
    full = await p.fetchrow("select reasons, error from runs where id=$1", run_id)
    inv = await p.fetchrow(
        """select invoice_number, invoice_date, subtotal, tax_amount, total_amount, currency,
                  vendor_gstin, bank_account_last4, bank_ifsc, extracted, uploaded_by,
                  file_sha256, file_size, page_count
           from invoices where id=$1""", run["invoice_id"])
    inv = dict(inv)
    if inv.get("extracted"):                     # never return a full account number
        acct = inv["extracted"].get("bank_account_number")
        if acct:
            inv["extracted"]["bank_account_number"] = "XXXX" + acct[-4:]
    lines = await p.fetch("""select line_no, description, quantity, unit_price, amount
                             from invoice_lines where invoice_id=$1 order by line_no""", run["invoice_id"])
    evs = await p.fetch("""select seq, stage, status, message, evidence, duration_ms, created_at
                           from stage_events where run_id=$1 order by seq""", run_id)
    reviews = await p.fetch("""select rv.action, rv.note, rv.created_at, pr.full_name as reviewer
                               from reviews rv join profiles pr on pr.id = rv.reviewer_id
                               where rv.run_id=$1 order by rv.created_at""", run_id)
    return events._jsonable({
        **dict(run), "reasons": full["reasons"], "invoice": inv,
        "lines": [dict(l) for l in lines], "events": [dict(e) for e in evs],
        "reviews": [dict(r) for r in reviews],
    })


@router.get("/runs/{run_id}/pdf")
async def run_pdf(run_id: UUID, user: User = Depends(current_user)):
    row = await pool().fetchrow(
        """select i.storage_path, i.is_seed from runs r join invoices i on i.id=r.invoice_id
           where r.id=$1""", run_id)
    if not row or row["is_seed"]:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No file for this run")
    data = await storage.get(row["storage_path"])
    return Response(data, media_type="application/pdf",
                    headers={"Content-Disposition": "inline; filename=invoice.pdf",
                             "Content-Security-Policy": "sandbox"})


# ---------------------------------------------------------------------------
# Human review — with separation of duties
# ---------------------------------------------------------------------------
class ReviewIn(BaseModel):
    action: str = Field(pattern="^(approve|reject)$")
    note: str = Field(min_length=5, max_length=1000)


@router.post("/runs/{run_id}/review")
async def review_run(run_id: UUID, body: ReviewIn,
                     user: User = Depends(require_role("approver", "admin"))):
    sod_violation = False
    async with pool().acquire() as conn, conn.transaction():
        row = await conn.fetchrow(
            """select r.decision, r.review_status, r.approvable_amount, i.uploaded_by, i.total_amount
               from runs r join invoices i on i.id = r.invoice_id
               where r.id=$1 for update of r""", run_id)
        if not row:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Run not found")
        if row["decision"] != "needs_review" or row["review_status"] != "pending":
            raise HTTPException(status.HTTP_409_CONFLICT, "This run is not awaiting review")
        if row["uploaded_by"] == user.id:
            await audit.record(conn, "review.blocked_sod", actor_id=user.id, entity_type="run",
                               entity_id=run_id, details={"reason": "reviewer uploaded this invoice"})
            sod_violation = True    # leave the block normally so the audit entry commits
        else:
            await conn.execute(
                "insert into reviews (run_id, reviewer_id, action, note) values ($1,$2,$3,$4)",
                run_id, user.id, body.action, body.note.strip())
            new_status = "approved" if body.action == "approve" else "rejected"
            approved_amount = None
            if new_status == "approved":
                # Never approve beyond what the PO allows: an overrun becomes a partial approval.
                total, cap = row["total_amount"], row["approvable_amount"]
                approved_amount = min(total, cap) if (total is not None and cap is not None) else total
            await conn.execute("update runs set review_status=$2, approved_amount=$3 where id=$1",
                               run_id, new_status, approved_amount)
            await audit.record(conn, f"review.{new_status}", actor_id=user.id, entity_type="run",
                               entity_id=run_id, details={"note": body.note.strip(),
                                                          "approved_amount": str(approved_amount)
                                                          if approved_amount is not None else None,
                                                          "invoice_total": str(row["total_amount"])})
    if sod_violation:
        raise HTTPException(status.HTTP_403_FORBIDDEN,
                            "Separation of duties: you cannot review an invoice you uploaded.")
    return {"ok": True, "review_status": new_status,
            "approved_amount": float(approved_amount) if approved_amount is not None else None}


# ---------------------------------------------------------------------------
# Dashboard stats
# ---------------------------------------------------------------------------
@router.get("/stats")
async def stats(_: User = Depends(current_user)):
    row = await pool().fetchrow("""
        select count(*) filter (where not i.is_seed)                                    as total_runs,
               count(*) filter (where r.decision='approved' and not i.is_seed)          as auto_approved,
               count(*) filter (where r.decision='needs_review' and not i.is_seed)      as needs_review,
               count(*) filter (where r.decision='rejected' and not i.is_seed)          as rejected,
               count(*) filter (where r.review_status='pending')                        as awaiting_review,
               count(*) filter (where r.status in ('queued','running'))                 as in_progress,
               avg(extract(epoch from (r.finished_at - r.started_at)))
                 filter (where r.finished_at is not null and not i.is_seed)             as avg_seconds,
               coalesce(sum(i.total_amount) filter (where r.decision='rejected'), 0)    as blocked_amount
        from runs r join invoices i on i.id = r.invoice_id""")
    d = events._jsonable(dict(row))
    decided = (d["auto_approved"] or 0) + (d["needs_review"] or 0) + (d["rejected"] or 0)
    d["auto_approval_rate"] = round(d["auto_approved"] / decided, 3) if decided else None
    flags = await pool().fetch("""
        select x->>'rule' as rule, x->>'title' as title, count(*) as n
        from runs r join invoices i on i.id=r.invoice_id,
             jsonb_array_elements(r.reasons) x
        where x->>'severity' in ('soft','hard') and not i.is_seed
        group by 1,2 order by n desc limit 6""")
    d["top_flags"] = [dict(f) for f in flags]
    return d


# ---------------------------------------------------------------------------
# Settings (admin)
# ---------------------------------------------------------------------------
class SettingIn(BaseModel):
    value: float = Field(ge=0, le=10_000_000)


@router.patch("/settings/{key}")
async def update_setting(key: str, body: SettingIn, user: User = Depends(require_role("admin"))):
    async with pool().acquire() as conn, conn.transaction():
        old = await conn.fetchval("select value from settings where key=$1", key)
        if old is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Unknown setting")
        await conn.execute("update settings set value=$2, updated_at=now(), updated_by=$3 where key=$1",
                           key, body.value, user.id)
        await audit.record(conn, "settings.updated", actor_id=user.id, entity_type="setting",
                           entity_id=key, details={"old": old, "new": body.value})
    return {"ok": True}


@router.get("/audit")
async def audit_log(limit: int = Query(100, le=500), _: User = Depends(require_role("admin", "approver"))):
    rows = await pool().fetch(
        """select a.id, a.occurred_at, a.action, a.entity_type, a.entity_id, a.details,
                  left(a.hash, 16) as hash, left(a.prev_hash, 16) as prev_hash, p.full_name as actor
           from audit_log a left join profiles p on p.id = a.actor_id
           order by a.id desc limit $1""", limit)
    return [events._jsonable(dict(r)) for r in rows]
