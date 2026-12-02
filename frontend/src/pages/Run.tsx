import { lazy, Suspense, useCallback, useEffect, useRef, useState, type FormEvent } from "react";
import { Link, useParams } from "react-router-dom";
import { useMe } from "../App";
import { API, api, post } from "../lib/api";
import { day, inr, outcome } from "../lib/format";
import type { RunDetail, StageEvent } from "../lib/types";
import Stamp from "../components/Stamp";
import Trace from "../components/Trace";

// pdf.js is large; load it only when a run is opened.
const PdfView = lazy(() => import("../components/PdfView"));

export default function Run() {
  const { id } = useParams<{ id: string }>();
  const [run, setRun] = useState<RunDetail | null>(null);
  const [events, setEvents] = useState<StageEvent[]>([]);
  const [live, setLive] = useState(false);
  const [justDecided, setJustDecided] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const replayTimer = useRef<number | null>(null);
  const [replaying, setReplaying] = useState(false);

  const load = useCallback(async () => {
    const d = await api<RunDetail>(`/runs/${id}`);
    setRun(d);
    return d;
  }, [id]);

  // Initial load, then follow the live stream if the run is still going.
  useEffect(() => {
    let es: EventSource | null = null;
    let closed = false;
    setEvents([]);
    setJustDecided(false);
    (async () => {
      try {
        const d = await load();
        if (d.status === "completed" || d.status === "failed") {
          setEvents(d.events);
          return;
        }
        const { token } = await post<{ token: string }>(`/runs/${id}/stream-token`);
        if (closed) return;
        es = new EventSource(`${API}/runs/${id}/events?token=${encodeURIComponent(token)}`);
        setLive(true);
        es.addEventListener("stage", (m) => {
          const ev = JSON.parse((m as MessageEvent).data) as StageEvent;
          setEvents((prev) => (prev.some((p) => p.seq === ev.seq) ? prev : [...prev, ev]));
        });
        es.addEventListener("done", async () => {
          es?.close();
          setLive(false);
          await load();
          setJustDecided(true);
        });
        es.onerror = () => { es?.close(); setLive(false); load().then((d2) => setEvents(d2.events)); };
      } catch (e) {
        setError((e as Error).message);
      }
    })();
    return () => { closed = true; es?.close(); if (replayTimer.current) clearInterval(replayTimer.current); };
  }, [id, load]);

  function replay() {
    if (!run) return;
    setJustDecided(false);
    setReplaying(true);
    setEvents([]);
    let i = 0;
    replayTimer.current = window.setInterval(() => {
      i += 1;
      setEvents(run.events.slice(0, i));
      if (i >= run.events.length) {
        clearInterval(replayTimer.current!);
        replayTimer.current = null;
        setReplaying(false);
        setJustDecided(true);
      }
    }, 180);
  }

  if (error) return <div className="page"><p className="error" role="alert">{error}</p></div>;
  if (!run) return <div className="page" aria-busy="true" />;

  const finished = run.status === "completed" || run.status === "failed";
  const decided = finished && !replaying && events.some((e) => e.stage === "decide" && e.status !== "running");
  const oc = outcome(run);
  const ex = run.invoice.extracted;

  return (
    <div className="page run">
      <header className="run-head">
        <div>
          <p className="crumb"><Link to="/dashboard">Dashboard</Link> / Run</p>
          <h1>{run.vendor_name ?? ex?.vendor_name ?? run.original_filename}</h1>
          <p className="muted">
            Invoice {run.invoice_number ?? ex?.invoice_number ?? "not read"}, dated {day(run.invoice_date)}
            {run.po_number && <>, against {run.po_number}{run.po_match_method === "inferred" ? " (inferred)" : ""}</>}
          </p>
        </div>
        <div className="run-total">
          <span className="muted">Total</span>
          {run.total_amount != null || !finished
            ? <strong>{inr(run.total_amount)}</strong>
            : <span className="unverified">Not verified</span>}
          {live ? <span className="live">Processing live</span>
                : finished && !run.is_seed && <button className="link" onClick={replay} disabled={replaying}>Replay run</button>}
        </div>
      </header>

      <div className="run-grid">
        <section aria-labelledby="trace-h">
          <h2 id="trace-h" className="sr-only">Pipeline</h2>
          {decided && <DecisionPanel run={run} onReviewed={load} />}
          <Trace events={events} finished={finished && !replaying} />
        </section>

        <aside aria-label="Invoice">
          <Suspense fallback={<div className="sheet" />}>
          <PdfView runId={run.id} available={!run.is_seed}>
            {decided && oc.tone !== "muted" && (
              <Stamp tone={oc.tone} animate={justDecided}
                     word={{ green: "Approved", amber: "Review", red: "Rejected" }[oc.tone]}
                     sub={run.review_status && run.review_status !== "pending" ? "after review" : day(run.finished_at)} />
            )}
          </PdfView>
          </Suspense>
          {ex && <ExtractedFields run={run} />}
        </aside>
      </div>
    </div>
  );
}

function DecisionPanel({ run, onReviewed }: { run: RunDetail; onReviewed: () => Promise<unknown> }) {
  const blocking = run.reasons.filter((r) => r.severity === "hard" || r.severity === "soft");
  const notes = run.reasons.filter((r) => r.severity === "warn");
  const oc = outcome(run);
  const partial = run.approvable_amount != null && run.total_amount != null && run.approvable_amount < run.total_amount
    && run.decision === "needs_review";

  return (
    <section className={`decision tone-${oc.tone}`} aria-labelledby="dec-h">
      <h2 id="dec-h">{oc.label}</h2>
      {blocking.length > 0 && (
        <ul className="reasons">
          {blocking.map((r, i) => (
            <li key={i} className={`sev-${r.severity}`}>
              <strong>{r.title}.</strong> {r.detail}
            </li>
          ))}
        </ul>
      )}
      {blocking.length === 0 && run.decision === "approved" && (
        <p>Every check passed{notes.length ? ` with ${notes.length} note${notes.length > 1 ? "s" : ""}` : ""}. Ready for payment of {inr(run.approved_amount ?? run.total_amount)}.</p>
      )}
      {notes.length > 0 && (
        <p className="muted small">Notes: {notes.map((n) => n.title).join("; ")}.</p>
      )}
      {partial && (
        <p className="small">If approved, only <strong>{inr(run.approvable_amount)}</strong> will be paid (what the PO still allows).</p>
      )}
      {run.reviews.map((rv, i) => (
        <p key={i} className="review-record">
          {rv.action === "approve" ? "Approved" : "Rejected"} by {rv.reviewer} on {day(rv.created_at)}
          {run.approved_amount != null && rv.action === "approve" ? ` for ${inr(run.approved_amount)}` : ""}: “{rv.note}”
        </p>
      ))}
      {run.decision === "needs_review" && run.review_status === "pending" && <ReviewForm run={run} onDone={onReviewed} />}
    </section>
  );
}

function ReviewForm({ run, onDone }: { run: RunDetail; onDone: () => Promise<unknown> }) {
  const me = useMe();
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  if (me.role === "clerk") {
    return <p className="muted small">Waiting for an approver. Clerks can't approve invoices.</p>;
  }
  if (run.invoice.uploaded_by === me.id) {
    return <p className="muted small">You submitted this invoice, so another approver has to review it (separation of duties).</p>;
  }

  async function act(action: "approve" | "reject", e?: FormEvent) {
    e?.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await post(`/runs/${run.id}/review`, { action, note });
      await onDone();
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <form className="review-form" onSubmit={(e) => act("approve", e)}>
      <label>
        Reason for your decision
        <textarea required minLength={5} maxLength={1000} value={note} rows={2}
                  placeholder="For example: confirmed new account with vendor by phone on file"
                  onChange={(e) => setNote(e.target.value)} />
      </label>
      {error && <p className="error" role="alert">{error}</p>}
      <div className="row">
        <button className="primary" disabled={busy || note.trim().length < 5}>
          Approve{run.approvable_amount != null && run.total_amount != null && run.approvable_amount < run.total_amount
            ? ` ${inr(run.approvable_amount)}` : ""}
        </button>
        <button type="button" className="danger" disabled={busy || note.trim().length < 5} onClick={() => act("reject")}>
          Reject
        </button>
      </div>
    </form>
  );
}

function ExtractedFields({ run }: { run: RunDetail }) {
  const ex = run.invoice.extracted!;
  const c = ex.confidence || {};
  const rows: [string, string, number | undefined][] = [
    ["Vendor", ex.vendor_name ?? "—", c.vendor_name],
    ["GSTIN", ex.vendor_gstin ?? "—", undefined],
    ["Invoice number", ex.invoice_number ?? "—", c.invoice_number],
    ["Invoice date", ex.invoice_date ?? "—", c.invoice_date],
    ["PO reference", ex.po_reference ?? "none printed", c.po_reference],
    ["Taxable value", inr(ex.subtotal), undefined],
    ["GST", inr(ex.tax_amount), undefined],
    ["Total", inr(ex.total_amount), c.total_amount],
    ["Bank account", ex.bank_account_number ? `${ex.bank_account_number} / ${ex.bank_ifsc ?? ""}` : "—", c.bank_account],
  ];
  return (
    <section className="extracted" aria-labelledby="ex-h">
      <h2 id="ex-h">What the AI read</h2>
      <p className="muted small">Raw extraction. The pipeline re-checks every value before using it.</p>
      <dl>
        {rows.map(([k, v, conf]) => (
          <div key={k}>
            <dt>{k}</dt>
            <dd>
              <span className="num">{v}</span>
              {conf !== undefined && (
                <meter min={0} max={1} low={0.8} optimum={1} value={conf} title={`Confidence ${Math.round(conf * 100)}%`}
                       aria-label={`Confidence ${Math.round(conf * 100)}%`} />
              )}
            </dd>
          </div>
        ))}
      </dl>
      {run.lines.length > 0 && (
        <table className="mini lines">
          <thead><tr><th>Item</th><th className="num">Qty</th><th className="num">Rate</th><th className="num">Amount</th></tr></thead>
          <tbody>
            {run.lines.map((l) => (
              <tr key={l.line_no}>
                <td>{l.description}</td><td className="num">{l.quantity ?? "—"}</td>
                <td className="num">{inr(l.unit_price)}</td><td className="num">{inr(l.amount)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </section>
  );
}
