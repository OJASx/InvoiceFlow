"""The invoice pipeline: PDF in, reasoned decision out.

    1 ingest     file facts, exact-file duplicate check
    2 inspect    text layer, hidden text, instruction-like text
    3 extract    Gemini -> strict schema
    4 verify     normalise, arithmetic, confidence, grounding
    5 vendor     vendor master match, status, bank details
    6 po         explicit or inferred purchase order
    7 validate   duplicates, PO budget (approved + pending), line checks, limits
    8 decide     hard -> rejected, soft -> needs_review, else approved

Every check produces a *rule result* with a severity:
    pass  - fine
    warn  - worth noting, does not block
    soft  - a human must look (needs_review)
    hard  - must not be paid (rejected)
"""
import asyncio
import logging
import re
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from decimal import ROUND_HALF_UP, Decimal
from typing import Any
from uuid import UUID

from rapidfuzz import fuzz

from . import audit
from .crypto import bank_hmac, is_valid_gstin, last4
from .db import pool
from .events import StageEmitter, _jsonable, publish
from .extract import Extraction, ExtractionError, extract
from .inspect_pdf import inspect
from .normalize import norm_invoice_number

log = logging.getLogger("invoiceflow.pipeline")

SEVERITY_ORDER = {"pass": 0, "warn": 1, "soft": 2, "hard": 3}
STAGE_STATUS = {"pass": "pass", "warn": "warn", "soft": "fail", "hard": "fail"}
VALID_GST_RATES = (Decimal("5"), Decimal("12"), Decimal("18"), Decimal("28"))

# One lock per vendor: two invoices against the same PO can't both pass the
# budget check at the same moment. (Single instance; see events.py note.)
_vendor_locks: dict[Any, asyncio.Lock] = defaultdict(asyncio.Lock)


def D(x: Any) -> Decimal | None:
    if x is None:
        return None
    return Decimal(str(x)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def inr(x: Decimal | float | None) -> str:
    """Indian digit grouping, matching the UI: 141600 -> ₹1,41,600.00"""
    if x is None:
        return "—"
    neg, s = Decimal(x) < 0, f"{abs(Decimal(x)):.2f}"
    whole, frac = s.split(".")
    if len(whole) > 3:
        head, tail = whole[:-3], whole[-3:]
        groups = []
        while len(head) > 2:
            groups.insert(0, head[-2:])
            head = head[:-2]
        whole = ",".join([head] * bool(head) + groups) + "," + tail
    return f"{'-' if neg else ''}₹{whole}.{frac}"


@dataclass
class Rule:
    rule: str
    severity: str
    title: str
    detail: str
    stage: str
    evidence: dict = field(default_factory=dict)

    def as_dict(self) -> dict:
        return _jsonable(self.__dict__)


@dataclass
class Ctx:
    run_id: UUID
    invoice_id: UUID
    pdf: bytes
    actor_id: UUID | None
    settings: dict[str, Decimal] = field(default_factory=dict)
    rules: list[Rule] = field(default_factory=list)
    inspection: Any = None
    ex: Extraction | None = None
    kind: str = "digital"
    # normalised
    invoice_number_norm: str | None = None
    invoice_date: date | None = None
    subtotal: Decimal | None = None
    tax: Decimal | None = None
    total: Decimal | None = None
    vendor: dict | None = None
    po: dict | None = None
    approvable: Decimal | None = None

    def add(self, stage: str, rule: str, severity: str, title: str, detail: str, **ev) -> Rule:
        r = Rule(rule, severity, title, detail, stage, ev)
        self.rules.append(r)
        return r

    def stage_rules(self, stage: str) -> list[Rule]:
        return [r for r in self.rules if r.stage == stage]


def _summarise(st, ctx: Ctx, stage: str, ok_message: str) -> None:
    """Set a stage's status/message from the worst rule it produced."""
    rules = ctx.stage_rules(stage)
    worst = max((r.severity for r in rules), key=SEVERITY_ORDER.get, default="pass")
    flagged = [r for r in rules if r.severity != "pass"]
    message = ok_message if not flagged else "; ".join(r.title for r in flagged)
    st.set(STAGE_STATUS[worst], message, checks=[r.as_dict() for r in rules])


# ---------------------------------------------------------------------------
async def run_pipeline(run_id: UUID, invoice_id: UUID, pdf: bytes, actor_id: UUID | None,
                       filename: str) -> None:
    em = StageEmitter(run_id)
    ctx = Ctx(run_id, invoice_id, pdf, actor_id)
    p = pool()
    await p.execute("update runs set status='running', started_at=now() where id=$1", run_id)
    try:
        ctx.settings = {r["key"]: Decimal(str(r["value"]))
                        for r in await p.fetch("select key, value from settings")}

        async with em.stage("ingest", "Receiving file") as st:
            await stage_ingest(ctx, filename)
            _summarise(st, ctx, "ingest", "File accepted")
            st.set(st.status, st.message, filename=filename, size_kb=round(len(pdf) / 1024, 1))

        async with em.stage("inspect", "Inspecting document structure") as st:
            await stage_inspect(ctx)
            _summarise(st, ctx, "inspect",
                       f"{ctx.kind.capitalize()} PDF, {ctx.inspection.page_count} page(s), no hidden content")
            st.set(st.status, st.message, pdf_kind=ctx.kind,
                   path="text layer + vision" if ctx.kind == "digital" else "vision only (no text layer)")

        async with em.stage("extract", "Extracting fields with AI") as st:
            ok = await stage_extract(ctx)
            _summarise(st, ctx, "extract", "Structured data extracted")
            if ok:
                st.set(st.status, st.message, extracted=ctx.ex.model_dump())

        if ctx.ex is not None:
            async with em.stage("verify", "Normalising and verifying values") as st:
                await stage_verify(ctx)
                _summarise(st, ctx, "verify", "Values consistent and grounded in the document")

            async with em.stage("vendor", "Matching vendor master") as st:
                await stage_vendor(ctx)
                name = ctx.vendor["name"] if ctx.vendor else "no vendor"
                _summarise(st, ctx, "vendor", f"Matched {name}")

            if ctx.vendor:
                async with em.stage("po", "Matching purchase order") as st:
                    await stage_po(ctx)
                    _summarise(st, ctx, "po",
                               f"Matched {ctx.po['po_number']}" if ctx.po else "No purchase order")

                async with _vendor_locks[ctx.vendor["id"]]:
                    async with em.stage("validate", "Applying business rules") as st:
                        await stage_validate(ctx)
                        _summarise(st, ctx, "validate", "All business rules passed")
                    await finish(ctx, em)
                return
        await finish(ctx, em)

    except Exception as e:  # never leave a run hanging
        log.exception("Pipeline crashed for run %s", run_id)
        ctx.add("decide", "processing_error", "soft", "Processing error",
                f"The pipeline could not finish ({type(e).__name__}). A human must review this invoice.")
        await finish(ctx, em, failed=True)


# ---------------------------------------------------------------------------
async def stage_ingest(ctx: Ctx, filename: str) -> None:
    row = await pool().fetchrow(
        """select i.id, i.invoice_number, s.effective_status, r.id as run_id
           from invoices i join runs r on r.invoice_id = i.id
           join run_effective_status s on s.run_id = r.id
           where i.file_sha256 = (select file_sha256 from invoices where id=$1) and i.id <> $1
           order by i.created_at limit 1""", ctx.invoice_id)
    if row is None:
        ctx.add("ingest", "exact_file_duplicate", "pass", "New file", "No identical file has been submitted before.")
    elif row["effective_status"] in ("approved", "pending"):
        ctx.add("ingest", "exact_file_duplicate", "hard", "Identical file already submitted",
                "This exact file (same SHA-256) was already processed and is approved or awaiting review.",
                original_run_id=row["run_id"], original_status=row["effective_status"])
    else:
        ctx.add("ingest", "exact_file_duplicate", "warn", "Resubmission of a rejected file",
                "This exact file was submitted before and was rejected.", original_run_id=row["run_id"])


async def stage_inspect(ctx: Ctx) -> None:
    ins = await asyncio.to_thread(inspect, ctx.pdf)
    ctx.inspection, ctx.kind = ins, ins.kind
    await pool().execute("update invoices set pdf_kind=$2, page_count=$3 where id=$1",
                         ctx.invoice_id, ins.kind, ins.page_count)
    if ins.hidden_spans:
        ctx.add("inspect", "hidden_content", "soft", "Hidden text found",
                f"{len(ins.hidden_spans)} piece(s) of text are invisible to a human reader "
                "(white, microscopic or off-page). Possible document tampering.",
                hidden=ins.hidden_spans[:10])
    else:
        ctx.add("inspect", "hidden_content", "pass", "No hidden text", "All text on the page is visible.")
    if ins.injection_hits:
        ctx.add("inspect", "injection_text", "soft", "Instructions aimed at automation",
                "The document contains text that tries to instruct an automated system. "
                "It was not followed; the AI only extracts data and never decides.",
                matches=ins.injection_hits)


async def stage_extract(ctx: Ctx) -> bool:
    try:
        ctx.ex, source = await extract(ctx.pdf)
    except ExtractionError as e:
        ctx.add("extract", "extraction_failed", "soft", "Could not extract data", str(e))
        return False
    ctx.add("extract", "extraction", "pass", "Extraction complete", f"Extracted by {source}.",
            extractor=source, line_items=len(ctx.ex.line_items))
    if ctx.ex.suspicious_instructions:
        ctx.add("extract", "model_reported_instructions", "soft", "AI reported embedded instructions",
                "While reading, the model found text addressed to an AI and reported it instead of obeying it.",
                text=ctx.ex.suspicious_instructions[:5])
    await pool().execute("update invoices set extracted=$2 where id=$1", ctx.invoice_id, ctx.ex.model_dump())
    return True


def _numbers_in(text: str) -> set[Decimal]:
    out = set()
    for m in re.findall(r"\d[\d,]*(?:\.\d+)?", text):
        try:
            out.add(D(m.replace(",", "")))
        except Exception:
            pass
    return out


async def stage_verify(ctx: Ctx) -> None:
    ex, s = ctx.ex, ctx.settings
    # --- normalise ----------------------------------------------------------
    ctx.invoice_number_norm = norm_invoice_number(ex.invoice_number)
    try:
        ctx.invoice_date = date.fromisoformat(ex.invoice_date) if ex.invoice_date else None
    except ValueError:
        ctx.invoice_date = None
    ctx.subtotal, ctx.tax, ctx.total = D(ex.subtotal), D(ex.tax_amount), D(ex.total_amount)

    # --- required fields ----------------------------------------------------
    missing = [n for n, v in [("vendor name", ex.vendor_name or ex.vendor_gstin),
                              ("invoice number", ex.invoice_number),
                              ("invoice date", ctx.invoice_date),
                              ("total amount", ctx.total)] if not v]
    if missing:
        ctx.add("verify", "missing_fields", "soft", "Missing required fields",
                f"Could not find: {', '.join(missing)}.", missing=missing)
    else:
        ctx.add("verify", "missing_fields", "pass", "All required fields present", "")

    # --- confidence ---------------------------------------------------------
    floor = float(s["min_field_confidence"])
    conf = ex.confidence.model_dump()
    low = {k: round(v, 2) for k, v in conf.items()
           if k in ("vendor_name", "invoice_number", "total_amount") and v < floor}
    if low:
        ctx.add("verify", "low_confidence", "soft", "Low extraction confidence",
                f"Critical fields below the {floor:.0%} confidence floor.", fields=low)
    else:
        ctx.add("verify", "low_confidence", "pass", "Confident extraction", "", confidence=conf)

    # --- grounding: every extracted value must be visibly printed ----------
    # A value that fails grounding is DISCARDED, not just flagged: untrusted
    # values never reach PO matching, budgets, duplicate checks or payment.
    if ctx.kind == "digital":
        vis = ctx.inspection.visible_text
        nums = _numbers_in(vis)
        alnum = re.sub(r"[^A-Z0-9]", "", vis.upper())
        claimed: dict[str, Any] = {}
        for k, v in [("total_amount", ctx.total), ("subtotal", ctx.subtotal), ("tax_amount", ctx.tax)]:
            if v is not None and v not in nums:
                claimed[k] = v
        for k, v in [("invoice_number", ex.invoice_number), ("po_reference", ex.po_reference),
                     ("vendor_gstin", ex.vendor_gstin), ("bank_account_number", ex.bank_account_number)]:
            if v and re.sub(r"[^A-Z0-9]", "", v.upper()) not in alnum:
                claimed[k] = v
        if claimed:
            if "total_amount" in claimed: ctx.total = None
            if "subtotal" in claimed: ctx.subtotal = None
            if "tax_amount" in claimed: ctx.tax = None
            ex = ctx.ex = ex.model_copy(update={k: None for k in claimed if k in
                                                ("invoice_number", "po_reference", "vendor_gstin",
                                                 "bank_account_number")})
            if "invoice_number" in claimed:
                ctx.invoice_number_norm = None
            shown = {k: ("XXXX" + str(v)[-4:] if k == "bank_account_number" else _jsonable(v))
                     for k, v in claimed.items()}
            ctx.add("verify", "grounding", "soft", "Values not visible in document were discarded",
                    "The AI returned these values but they do not appear anywhere in the visible text "
                    "(they may come from hidden text, or be hallucinated). They were thrown away and "
                    "not used for matching or payment.", discarded=shown)
        else:
            ctx.add("verify", "grounding", "pass", "All values grounded",
                    "Every extracted amount and reference appears in the visible text.")
    else:
        ctx.add("verify", "grounding", "warn", "Grounding skipped (scanned)",
                "No text layer to cross-check against; relying on extraction confidence.")

    # --- arithmetic ---------------------------------------------------------
    tol = s["arithmetic_tolerance"]
    line_sum = D(sum((li.amount or 0) for li in ex.line_items)) if ex.line_items else None
    problems = []
    if line_sum is not None and ctx.subtotal is not None and abs(line_sum - ctx.subtotal) > tol:
        if ctx.total is not None and abs(line_sum - ctx.total) <= tol:
            ctx.add("verify", "tax_inclusive", "warn", "Line prices include tax",
                    "Line items add up to the total, not the taxable value: prices are tax-inclusive.")
        else:
            problems.append(f"line items {inr(line_sum)} ≠ taxable value {inr(ctx.subtotal)}")
    if None not in (ctx.subtotal, ctx.tax, ctx.total) and abs(ctx.subtotal + ctx.tax - ctx.total) > tol:
        problems.append(f"taxable {inr(ctx.subtotal)} + GST {inr(ctx.tax)} ≠ total {inr(ctx.total)}")
    if problems:
        ctx.add("verify", "arithmetic", "soft", "Amounts don't add up", "; ".join(problems))
    elif ctx.total is None:
        ctx.add("verify", "arithmetic", "warn", "Total not verified",
                "There is no trustworthy total to check the line items and GST against.")
    else:
        ctx.add("verify", "arithmetic", "pass", "Arithmetic checks out",
                f"Lines {inr(line_sum)} + GST {inr(ctx.tax)} = {inr(ctx.total)}")
    if ctx.subtotal and ctx.tax:
        rate = (ctx.tax / ctx.subtotal * 100).quantize(Decimal("0.1"))
        if not any(abs(rate - r) <= Decimal("0.5") for r in VALID_GST_RATES):
            ctx.add("verify", "gst_rate", "warn", "Unusual GST rate",
                    f"Effective GST is {rate}%, not a standard slab (5/12/18/28%).")

    # --- persist normalised values -----------------------------------------
    acct = ex.bank_account_number
    await pool().execute(
        """update invoices set invoice_number=$2, invoice_number_norm=$3, invoice_date=$4,
             subtotal=$5, tax_amount=$6, total_amount=$7, currency=$8, vendor_gstin=$9,
             bank_account_hmac=$10, bank_account_last4=$11, bank_ifsc=$12 where id=$1""",
        ctx.invoice_id, ex.invoice_number, ctx.invoice_number_norm, ctx.invoice_date,
        ctx.subtotal, ctx.tax, ctx.total, (ex.currency or "INR").upper()[:3],
        (ex.vendor_gstin or "").upper() or None,
        bank_hmac(acct) if acct else None, last4(acct) if acct else None,
        (ex.bank_ifsc or "").upper() or None)
    for i, li in enumerate(ex.line_items, start=1):
        await pool().execute(
            """insert into invoice_lines (invoice_id, line_no, description, quantity, unit_price, amount)
               values ($1,$2,$3,$4,$5,$6)""",
            ctx.invoice_id, i, li.description[:500], li.quantity, D(li.unit_price), D(li.amount))


async def stage_vendor(ctx: Ctx) -> None:
    ex, p = ctx.ex, pool()
    vendors = [dict(r) for r in await p.fetch("select * from vendors")]
    gstin = (ex.vendor_gstin or "").strip().upper() or None
    by_gstin = next((v for v in vendors if gstin and v["gstin"] == gstin), None)

    if gstin and not is_valid_gstin(gstin):
        ctx.add("vendor", "gstin_checksum", "soft", "Invalid GSTIN",
                f"{gstin} fails the GSTIN format/checksum test.", gstin=gstin)

    # Best name match over legal name + known aliases
    best, best_score = None, 0.0
    if ex.vendor_name:
        for v in vendors:
            score = max(fuzz.token_set_ratio(ex.vendor_name.lower(), n.lower())
                        for n in [v["name"], *v["aliases"]])
            if score > best_score:
                best, best_score = v, score
    threshold = float(ctx.settings["vendor_fuzzy_threshold"])

    if by_gstin:
        ctx.vendor = by_gstin
        ctx.add("vendor", "vendor_match", "pass", "Vendor matched by GSTIN",
                f"{by_gstin['name']} ({by_gstin['code']})", method="gstin", gstin=gstin)
        if best and best["id"] != by_gstin["id"] and best_score >= threshold:
            ctx.add("vendor", "name_gstin_conflict", "soft", "Name and GSTIN point to different vendors",
                    f"Printed name looks like {best['name']}, but the GSTIN belongs to {by_gstin['name']}.")
    elif best and best_score >= threshold:
        ctx.vendor = best
        if gstin:
            ctx.add("vendor", "gstin_mismatch", "soft", "GSTIN not on vendor record",
                    f"Name matches {best['name']} ({best_score:.0f}%), but the invoice's GSTIN {gstin} "
                    f"is not theirs ({best['gstin']}). Possible impersonation.")
        else:
            ctx.add("vendor", "vendor_match", "warn", "Vendor matched by name only",
                    f"{best['name']} ({best_score:.0f}% similarity); no GSTIN printed.",
                    method="name", score=round(best_score))
    else:
        ctx.add("vendor", "vendor_match", "soft", "Unknown vendor",
                f"'{ex.vendor_name}' is not in the vendor master"
                + (f" (closest: {best['name']}, {best_score:.0f}%)" if best else "") + ".")
        return

    v = ctx.vendor
    await p.execute("update invoices set vendor_id=$2 where id=$1", ctx.invoice_id, v["id"])
    if v["status"] == "blocked":
        ctx.add("vendor", "vendor_status", "hard", "Vendor is blocked",
                f"{v['name']} is blocked in the vendor master. Invoices from blocked vendors are not paid.")
    else:
        ctx.add("vendor", "vendor_status", "pass", "Vendor approved", "")

    # Bank details — the classic payment-diversion fraud signal
    if not ex.bank_account_number:
        ctx.add("vendor", "bank_details", "warn", "No bank details on invoice",
                f"Payment will go to the account on file (XXXX{v['bank_account_last4']}).")
    else:
        same_acct = bank_hmac(ex.bank_account_number) == v["bank_account_hmac"]
        same_ifsc = (ex.bank_ifsc or "").upper() in ("", v["bank_ifsc"])
        if same_acct and same_ifsc:
            ctx.add("vendor", "bank_details", "pass", "Bank details match records",
                    f"XXXX{last4(ex.bank_account_number)} matches the vendor master.")
        else:
            ctx.add("vendor", "bank_details", "soft", "Bank details differ from records",
                    "The invoice asks for payment to a different account than the one on file. "
                    "This is the most common invoice-fraud pattern: verify with the vendor using "
                    "contact details already on file, never the ones on this invoice.",
                    fraud_risk=True,
                    on_invoice=f"XXXX{last4(ex.bank_account_number)} / {ex.bank_ifsc}",
                    on_file=f"XXXX{v['bank_account_last4']} / {v['bank_ifsc']}")


async def stage_po(ctx: Ctx) -> None:
    ex, p, v = ctx.ex, pool(), ctx.vendor
    if ex.po_reference:
        norm = re.sub(r"[^A-Z0-9]", "", ex.po_reference.upper())
        po = await p.fetchrow(
            """select po.*, u.approved_amount, u.pending_amount, u.remaining_amount
               from purchase_orders po join po_utilisation u on u.po_id = po.id
               where regexp_replace(upper(po.po_number), '[^A-Z0-9]', '', 'g') = $1""", norm)
        if po is None:
            ctx.add("po", "po_exists", "soft", "PO not found",
                    f"{ex.po_reference} does not exist. Trying to infer the right PO.")
        elif po["vendor_id"] != v["id"]:
            ctx.add("po", "po_vendor", "hard", "PO belongs to another vendor",
                    f"{po['po_number']} was issued to a different vendor, not {v['name']}.")
            return
        else:
            ctx.po = dict(po)
            if po["status"] == "closed":
                ctx.add("po", "po_status", "soft", "PO is closed", f"{po['po_number']} is closed.")
            ctx.add("po", "po_match", "pass", "PO referenced on invoice",
                    f"{po['po_number']}, {inr(po['total_amount'])}", method="explicit")
            await p.execute("update invoices set po_id=$2, po_match_method='explicit' where id=$1",
                            ctx.invoice_id, po["id"])
            return

    await infer_po(ctx)


async def infer_po(ctx: Ctx) -> None:
    p, v = pool(), ctx.vendor
    rows = await p.fetch(
        """select po.*, u.approved_amount, u.pending_amount, u.remaining_amount
           from purchase_orders po join po_utilisation u on u.po_id = po.id
           where po.vendor_id=$1 and po.status='open'""", v["id"])
    tol = ctx.settings["price_tolerance_abs"]
    scored = []
    for po in rows:
        lines = await p.fetch("select description from po_lines where po_id=$1", po["id"])
        descs = [l["description"].lower() for l in lines]
        line_scores = [max((fuzz.token_set_ratio(li.description.lower(), d) for d in descs), default=0)
                       for li in ctx.ex.line_items]
        line_part = (sum(line_scores) / len(line_scores)) * 0.6 if line_scores else 0
        if ctx.total is not None and ctx.total <= po["remaining_amount"] + tol:
            amount_part = 40
        elif ctx.total is not None and ctx.total <= po["total_amount"]:
            amount_part = 20
        else:
            amount_part = 0
        scored.append((round(line_part + amount_part), dict(po)))
    scored.sort(key=lambda t: t[0], reverse=True)
    ranked = [{"po_number": po["po_number"], "score": s, "remaining": po["remaining_amount"]}
              for s, po in scored]

    if not scored:
        ctx.add("po", "po_inference", "soft", "No open PO for this vendor",
                f"{v['name']} has no open purchase orders.")
        return
    top_score, top = scored[0]
    gap = top_score - (scored[1][0] if len(scored) > 1 else 0)
    if top_score >= 70 and gap >= 15:
        ctx.po = top
        ctx.add("po", "po_inference", "warn", f"PO inferred: {top['po_number']}",
                f"No PO on the invoice. {top['po_number']} is the clear best match "
                f"(score {top_score}/100, next best {top_score - gap}).", method="inferred", candidates=ranked)
        await p.execute("update invoices set po_id=$2, po_match_method='inferred' where id=$1",
                        ctx.invoice_id, top["id"])
    else:
        ctx.add("po", "po_inference", "soft", "PO could not be determined",
                "No PO on the invoice and no single open PO is a clear match. A reviewer must choose.",
                candidates=ranked)


async def stage_validate(ctx: Ctx) -> None:
    p, s, v = pool(), ctx.settings, ctx.vendor

    # --- duplicates ---------------------------------------------------------
    dup = None
    if ctx.invoice_number_norm:
        dup = await p.fetchrow(
            """select i.invoice_number, i.total_amount, r.id as run_id, s.effective_status
               from invoices i join runs r on r.invoice_id=i.id
               join run_effective_status s on s.run_id=r.id
               where i.vendor_id=$1 and i.invoice_number_norm=$2 and i.id<>$3
                 and s.effective_status in ('approved','pending')
               limit 1""", v["id"], ctx.invoice_number_norm, ctx.invoice_id)
    if dup:
        ctx.add("validate", "duplicate_invoice", "hard", "Duplicate invoice",
                f"'{ctx.ex.invoice_number}' is the same invoice as '{dup['invoice_number']}' "
                f"({dup['effective_status']}), once formatting is ignored. Paying it would pay twice.",
                original_run_id=dup["run_id"], normalized=ctx.invoice_number_norm)
    else:
        ctx.add("validate", "duplicate_invoice", "pass", "Invoice number is new",
                "", normalized=ctx.invoice_number_norm)
        if ctx.total is not None and ctx.invoice_date is not None:
            prob = await p.fetchrow(
                """select i.invoice_number, i.invoice_date, r.id as run_id
                   from invoices i join runs r on r.invoice_id=i.id
                   join run_effective_status s on s.run_id=r.id
                   where i.vendor_id=$1 and i.total_amount=$2 and i.id<>$3
                     and abs(i.invoice_date - $4::date) <= $5
                     and s.effective_status in ('approved','pending') limit 1""",
                v["id"], ctx.total, ctx.invoice_id, ctx.invoice_date, int(s["duplicate_window_days"]))
            if prob:
                ctx.add("validate", "probable_duplicate", "soft", "Possible duplicate",
                        f"Same vendor and same amount ({inr(ctx.total)}) as '{prob['invoice_number']}' "
                        f"dated {prob['invoice_date']:%d %b %Y}, within {int(s['duplicate_window_days'])} days.",
                        original_run_id=prob["run_id"])

    # --- PO budget: approved + pending already committed --------------------
    if ctx.po and ctx.total is not None:
        po = await p.fetchrow("select * from po_utilisation where po_id=$1", ctx.po["id"])
        committed = po["approved_amount"] + po["pending_amount"]
        total_po = po["total_amount"]
        tol = min(total_po * s["price_tolerance_pct"] / 100, s["price_tolerance_abs"])
        after = committed + ctx.total
        ev = dict(po_total=total_po, approved=po["approved_amount"], pending=po["pending_amount"],
                  this_invoice=ctx.total, tolerance=D(tol))
        if after > total_po + tol:
            ctx.approvable = max(Decimal("0"), total_po - committed)
            ctx.add("validate", "po_budget", "soft", "Exceeds PO balance",
                    f"{inr(committed)} already approved/pending + this {inr(ctx.total)} = {inr(after)}, "
                    f"over the PO's {inr(total_po)} (tolerance {inr(tol)}). "
                    f"Up to {inr(ctx.approvable)} can be approved.",
                    approvable=ctx.approvable, overrun=after - total_po, **ev)
        elif after > total_po:
            ctx.add("validate", "po_budget", "warn", "Within tolerance",
                    f"Over the PO by {inr(after - total_po)}, inside the {inr(tol)} tolerance.", **ev)
        else:
            ctx.add("validate", "po_budget", "pass", "Within PO balance",
                    f"{inr(total_po - after)} will remain on {ctx.po['po_number']}.", **ev)

        # --- line items vs PO lines ----------------------------------------
        po_lines = [dict(r) for r in await p.fetch("select * from po_lines where po_id=$1", ctx.po["id"])]
        pct = s["price_tolerance_pct"]
        issues = []
        for li in ctx.ex.line_items:
            match, score = None, 0
            for pl in po_lines:
                sc = fuzz.token_set_ratio(li.description.lower(), pl["description"].lower())
                if sc > score:
                    match, score = pl, sc
            if not match or score < 75:
                issues.append(f"'{li.description}' is not on the PO")
                continue
            if li.unit_price is not None:
                diff = (D(li.unit_price) - match["unit_price"]) / match["unit_price"] * 100
                if diff > pct:
                    issues.append(f"'{li.description}' unit price {inr(D(li.unit_price))} is "
                                  f"{diff:.1f}% above PO price {inr(match['unit_price'])}")
            if li.quantity is not None and Decimal(str(li.quantity)) > match["quantity"]:
                issues.append(f"'{li.description}' quantity {li.quantity:g} exceeds PO quantity "
                              f"{match['quantity']:g}")
        if issues:
            ctx.add("validate", "po_lines", "soft", "Line items don't match the PO", "; ".join(issues),
                    issues=issues)
        else:
            ctx.add("validate", "po_lines", "pass", "Line items match the PO", "")

    # --- approval limit -----------------------------------------------------
    limit = s["auto_approve_limit"]
    if ctx.total is not None and ctx.total > limit:
        ctx.add("validate", "approval_limit", "soft", "Above auto-approval limit",
                f"{inr(ctx.total)} exceeds the {inr(limit)} limit for automatic approval.")


# ---------------------------------------------------------------------------
async def finish(ctx: Ctx, em: StageEmitter, failed: bool = False) -> None:
    worst = max((r.severity for r in ctx.rules), key=SEVERITY_ORDER.get, default="pass")
    decision = {"hard": "rejected", "soft": "needs_review"}.get(worst, "approved")
    if decision == "approved":
        ctx.approvable = ctx.total
    elif decision == "rejected":
        ctx.approvable = Decimal("0")

    blocking = [r for r in ctx.rules if r.severity in ("hard", "soft")]
    warnings = [r for r in ctx.rules if r.severity == "warn"]
    headline = {
        "approved": "Approved for payment" + (f" with {len(warnings)} note(s)" if warnings else ""),
        "needs_review": f"Needs human review: {len(blocking)} issue(s)",
        "rejected": "Rejected: " + "; ".join(r.title for r in blocking if r.severity == "hard"),
    }[decision]

    async with em.stage("decide", "Making decision") as st:
        st.set({"approved": "pass", "needs_review": "warn", "rejected": "fail"}[decision], headline,
               decision=decision, approvable_amount=ctx.approvable,
               blocking=[r.as_dict() for r in blocking], warnings=[r.as_dict() for r in warnings])

    p = pool()
    await p.execute(
        """update runs set status=$2, decision=$3, reasons=$4, approvable_amount=$5,
             review_status=$6, approved_amount=$7, finished_at=now() where id=$1""",
        ctx.run_id, "failed" if failed else "completed", decision,
        [r.as_dict() for r in ctx.rules], ctx.approvable,
        "pending" if decision == "needs_review" else None,
        ctx.total if decision == "approved" else None)
    await audit.record(p, "run.decided", actor_id=None, entity_type="run", entity_id=ctx.run_id,
                       details={"decision": decision, "invoice_id": str(ctx.invoice_id),
                                "total": str(ctx.total) if ctx.total is not None else None,
                                "blocking_rules": [r.rule for r in blocking]})
    publish(ctx.run_id, {"type": "done", "decision": decision, "headline": headline,
                         "at": datetime.now(timezone.utc).isoformat()})
