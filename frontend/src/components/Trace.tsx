import { useState } from "react";
import { inr, STAGES } from "../lib/format";
import type { RuleResult, StageEvent } from "../lib/types";

type Final = { status: string; message: string; evidence: Record<string, unknown>; duration: number | null };

/** Collapse the event stream into one row per stage (latest event wins). */
export function stageStates(events: StageEvent[]): Record<string, Final> {
  const out: Record<string, Final> = {};
  for (const e of events) {
    out[e.stage] = { status: e.status, message: e.message, evidence: e.evidence || {}, duration: e.duration_ms };
  }
  return out;
}

const STATUS_TEXT: Record<string, string> = {
  running: "Running", pass: "Passed", warn: "Passed with notes", fail: "Flagged", info: "Info", skipped: "Not reached",
};

export default function Trace({ events, finished }: { events: StageEvent[]; finished: boolean }) {
  const states = stageStates(events);
  const isSeed = events.some((e) => e.stage === "seed");
  if (isSeed) {
    return <p className="notice">This invoice was approved before the demo started, so it has no recorded pipeline run.</p>;
  }
  return (
    <ol className="trace" aria-live="polite">
      {STAGES.map((s, i) => {
        const st = states[s.key];
        const status = st ? st.status : finished ? "skipped" : "waiting";
        return <StageRow key={s.key} n={i + 1} label={s.label} blurb={s.blurb} status={status} st={st} />;
      })}
    </ol>
  );
}

function StageRow({ n, label, blurb, status, st }:
  { n: number; label: string; blurb: string; status: string; st?: Final }) {
  const checks = (st?.evidence?.checks as RuleResult[] | undefined) ?? [];
  const flagged = checks.some((c) => c.severity !== "pass");
  const [open, setOpen] = useState<boolean | null>(null);   // null = automatic
  const isDecide = label === "Decide";
  const expandable = !isDecide && !!st && status !== "running" && (checks.length > 0 || hasExtra(st.evidence));
  const decision = st?.evidence?.decision as string | undefined;
  const show = open ?? (flagged && status === "fail");

  return (
    <li className={`stage s-${status}`}>
      <span className="stage-n" aria-hidden="true">{n}</span>
      <div className="stage-body">
        <div className="stage-head">
          <h3>{label}</h3>
          <span className="stage-status">
            {status === "waiting" ? "Waiting"
              : isDecide && decision ? DECISION_TEXT[decision]
              : STATUS_TEXT[status] ?? status}
            {st?.duration != null && status !== "running" ? ` in ${fmtMs(st.duration)}` : ""}
          </span>
        </div>
        <p className="stage-msg">{st ? st.message : blurb}</p>
        {expandable && (
          <button className="link small" aria-expanded={show} onClick={() => setOpen(!show)}>
            {show ? "Hide details" : `Show ${checks.length} check${checks.length === 1 ? "" : "s"}`}
          </button>
        )}
        {expandable && show && (
          <div className="stage-detail">
            {checks.map((c, i) => <Check key={i} c={c} />)}
            <Extra ev={st!.evidence} />
          </div>
        )}
      </div>
    </li>
  );
}

const DECISION_TEXT: Record<string, string> = {
  approved: "Approved", needs_review: "Sent to review", rejected: "Rejected",
};

const SEV_TEXT = { pass: "OK", warn: "Note", soft: "Review", hard: "Block" } as const;

function Check({ c }: { c: RuleResult }) {
  return (
    <div className={`check sev-${c.severity}`}>
      <span className="sev">{SEV_TEXT[c.severity]}</span>
      <div>
        <strong>{c.title}</strong>
        {c.detail && <p>{c.detail}</p>}
        <Evidence ev={c.evidence} />
      </div>
    </div>
  );
}

/** Specialised renderers for the evidence that tells the story; generic fallback otherwise. */
function Evidence({ ev }: { ev: Record<string, unknown> }) {
  if (!ev || !Object.keys(ev).length) return null;
  const parts: JSX.Element[] = [];
  if (Array.isArray(ev.hidden)) {
    parts.push(
      <ul key="h" className="quote-list">
        {(ev.hidden as { kind: string; text: string }[]).map((h, i) => (
          <li key={i}><span className="muted">{h.kind}:</span> “{h.text}”</li>
        ))}
      </ul>,
    );
  }
  if (Array.isArray(ev.matches) || Array.isArray(ev.text)) {
    const arr = (ev.matches || ev.text) as string[];
    parts.push(<ul key="m" className="quote-list">{arr.map((t, i) => <li key={i}>“{t}”</li>)}</ul>);
  }
  if (ev.discarded && typeof ev.discarded === "object") {
    parts.push(
      <dl key="d" className="kv">
        {Object.entries(ev.discarded as Record<string, unknown>).map(([k, v]) => (
          <div key={k}><dt>{k.replace(/_/g, " ")}</dt><dd><s>{String(v)}</s> discarded</dd></div>
        ))}
      </dl>,
    );
  }
  if (ev.on_invoice && ev.on_file) {
    parts.push(
      <dl key="b" className="kv">
        <div><dt>On this invoice</dt><dd className="bad">{String(ev.on_invoice)}</dd></div>
        <div><dt>On file</dt><dd>{String(ev.on_file)}</dd></div>
      </dl>,
    );
  }
  if (typeof ev.po_total === "number") {
    parts.push(<Budget key="p" ev={ev as unknown as BudgetEv} />);
  }
  if (Array.isArray(ev.candidates)) {
    parts.push(
      <table key="c" className="mini">
        <thead><tr><th>Open PO</th><th className="num">Match score</th><th className="num">Remaining</th></tr></thead>
        <tbody>
          {(ev.candidates as { po_number: string; score: number; remaining: number }[]).map((c) => (
            <tr key={c.po_number}><td>{c.po_number}</td><td className="num">{c.score}</td><td className="num">{inr(c.remaining)}</td></tr>
          ))}
        </tbody>
      </table>,
    );
  }
  if (ev.fields && typeof ev.fields === "object") {
    parts.push(
      <dl key="f" className="kv">
        {Object.entries(ev.fields as Record<string, unknown>).map(([k, v]) => (
          <div key={k}><dt>{k.replace(/_/g, " ")}</dt><dd>{typeof v === "number" ? `${Math.round(v * 100)}%` : String(v)}</dd></div>
        ))}
      </dl>,
    );
  }
  return parts.length ? <>{parts}</> : null;
}

interface BudgetEv { po_total: number; approved: number; pending: number; this_invoice: number; tolerance: number }

function Budget({ ev }: { ev: BudgetEv }) {
  const max = Math.max(ev.po_total, ev.approved + ev.pending + ev.this_invoice);
  const w = (x: number) => `${(x / max) * 100}%`;
  return (
    <figure className="budget">
      <div className="bar" role="img"
           aria-label={`PO ${inr(ev.po_total)}: approved ${inr(ev.approved)}, pending ${inr(ev.pending)}, this invoice ${inr(ev.this_invoice)}`}>
        <span className="b-approved" style={{ width: w(ev.approved) }} />
        <span className="b-pending" style={{ width: w(ev.pending) }} />
        <span className="b-this" style={{ width: w(ev.this_invoice) }} />
        <span className="b-limit" style={{ left: w(ev.po_total) }} />
      </div>
      <figcaption>
        <span><i className="k b-approved" />Approved {inr(ev.approved)}</span>
        <span><i className="k b-pending" />Pending {inr(ev.pending)}</span>
        <span><i className="k b-this" />This invoice {inr(ev.this_invoice)}</span>
        <span><i className="k b-limit-k" />PO limit {inr(ev.po_total)}</span>
      </figcaption>
    </figure>
  );
}

const SKIP = new Set(["checks", "extracted", "blocking", "warnings", "decision"]);
const hasExtra = (ev: Record<string, unknown>) => Object.keys(ev || {}).some((k) => !SKIP.has(k));

function Extra({ ev }: { ev: Record<string, unknown> }) {
  const entries = Object.entries(ev || {}).filter(([k, v]) => !SKIP.has(k) && v !== null && typeof v !== "object");
  if (!entries.length) return null;
  return (
    <dl className="kv extra">
      {entries.map(([k, v]) => (
        <div key={k}><dt>{k.replace(/_/g, " ")}</dt><dd>{k.includes("amount") ? inr(Number(v)) : String(v)}</dd></div>
      ))}
    </dl>
  );
}

const fmtMs = (ms: number) => (ms < 1000 ? `${ms} ms` : `${(ms / 1000).toFixed(1)} s`);
