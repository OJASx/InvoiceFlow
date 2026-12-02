import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { useMe } from "../App";
import { api } from "../lib/api";

interface Entry {
  id: number; occurred_at: string; action: string; entity_type: string | null; entity_id: string | null;
  details: Record<string, unknown>; hash: string; prev_hash: string; actor: string | null;
}
interface Verify { ok: boolean; entries_checked: number; broken_at_id: number | null; reason: string }

const ACTION_TEXT: Record<string, string> = {
  "invoice.uploaded": "Invoice submitted",
  "run.decided": "Decision recorded",
  "review.approved": "Approved after review",
  "review.rejected": "Rejected after review",
  "review.blocked_sod": "Blocked: tried to review own invoice",
  "settings.updated": "Rule changed",
  "demo.reset": "Demo data reset",
  "demo.seeded": "Demo history loaded",
};

export default function Audit() {
  const me = useMe();
  const [rows, setRows] = useState<Entry[] | null>(null);
  const [verify, setVerify] = useState<Verify | null>(null);
  const [checking, setChecking] = useState(false);
  const allowed = me.role !== "clerk";

  useEffect(() => { if (allowed) api<Entry[]>("/audit").then(setRows).catch(() => {}); }, [allowed]);

  async function check() {
    setChecking(true);
    try { setVerify(await api<Verify>("/audit/verify")); } finally { setChecking(false); }
  }

  if (!allowed) {
    return <div className="page"><header className="page-head"><h1>Audit trail</h1>
      <p>The audit trail is available to approvers and administrators.</p></header></div>;
  }

  return (
    <div className="page">
      <header className="page-head">
        <h1>Audit trail</h1>
        <p>
          Every action is written once and can't be edited. Each entry includes a fingerprint of the one
          before it, so changing or deleting any entry breaks the chain from that point on.
        </p>
      </header>
      <div className="toolbar">
        <button className="primary" onClick={check} disabled={checking}>{checking ? "Checking…" : "Verify integrity"}</button>
        {verify && (
          <p className={`verify ${verify.ok ? "t-green" : "t-red"}`} role="status">
            {verify.ok
              ? `Intact: all ${verify.entries_checked} entries check out.`
              : `Broken at entry #${verify.broken_at_id}: ${verify.reason}.`}
          </p>
        )}
      </div>
      <table className="ledger audit">
        <thead>
          <tr><th className="num">#</th><th>When</th><th>Who</th><th>What</th><th>Fingerprint</th></tr>
        </thead>
        <tbody>
          {rows?.map((r) => (
            <tr key={r.id} className={verify && !verify.ok && verify.broken_at_id === r.id ? "broken" : ""}>
              <td className="num">{r.id}</td>
              <td className="muted">{new Date(r.occurred_at).toLocaleString("en-IN", { dateStyle: "medium", timeStyle: "medium" })}</td>
              <td>{r.actor ?? <span className="muted">System</span>}</td>
              <td>
                {ACTION_TEXT[r.action] ?? r.action}
                {typeof r.details.decision === "string" && <span className="sub">Outcome: {String(r.details.decision).replace("_", " ")}</span>}
                {r.entity_type === "run" && r.entity_id && <span className="sub"><Link to={`/runs/${r.entity_id}`}>Open run</Link></span>}
                {typeof r.details.note === "string" && <span className="sub">“{r.details.note}”</span>}
              </td>
              <td className="hash" title={`previous ${r.prev_hash}…`}>{r.hash}…</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
