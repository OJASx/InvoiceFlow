import { useEffect, useState } from "react";
import { useMe } from "../App";
import { api } from "../lib/api";

interface Setting { key: string; value: number; description: string; updated_at: string }

const LABEL: Record<string, string> = {
  price_tolerance_pct: "Amount tolerance (%)",
  price_tolerance_abs: "Amount tolerance (₹)",
  arithmetic_tolerance: "Rounding allowance (₹)",
  duplicate_window_days: "Duplicate window (days)",
  min_field_confidence: "Minimum AI confidence (0 to 1)",
  vendor_fuzzy_threshold: "Vendor name match (0 to 100)",
  auto_approve_limit: "Automatic approval limit (₹)",
};

export default function Rules() {
  const me = useMe();
  const admin = me.role === "admin";
  const [rows, setRows] = useState<Setting[]>([]);
  const [draft, setDraft] = useState<Record<string, string>>({});
  const [msg, setMsg] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = () => api<Setting[]>("/settings").then((r) => {
    setRows(r);
    setDraft(Object.fromEntries(r.map((s) => [s.key, String(s.value)])));
  });
  useEffect(() => { load().catch(() => {}); }, []);

  async function save(key: string) {
    setMsg(null); setError(null);
    const value = Number(draft[key]);
    if (!Number.isFinite(value) || value < 0) return setError("Enter a number zero or above.");
    try {
      await api(`/settings/${key}`, { method: "PATCH", body: JSON.stringify({ value }) });
      setMsg(`Saved ${LABEL[key] ?? key}. New invoices use it immediately.`);
      await load();
    } catch (e) { setError((e as Error).message); }
  }

  async function reset() {
    if (!window.confirm("Reset the demo? This deletes every processed invoice and restores the starting history.")) return;
    setMsg(null); setError(null);
    try {
      await api("/demo/reset", { method: "POST" });
      setMsg("Demo reset. Rules are back to their defaults and the starting history is restored.");
      await load();
    } catch (e) { setError((e as Error).message); }
  }

  return (
    <div className="page">
      <header className="page-head">
        <h1>Rules</h1>
        <p>The thresholds the pipeline applies. {admin ? "Changes are recorded in the audit trail." : "Only administrators can change them."}</p>
      </header>
      <table className="ledger rules">
        <thead><tr><th>Rule</th><th className="num">Value</th>{admin && <th><span className="sr-only">Save</span></th>}</tr></thead>
        <tbody>
          {rows.map((s) => (
            <tr key={s.key}>
              <td><strong>{LABEL[s.key] ?? s.key}</strong><span className="sub">{s.description}</span></td>
              <td className="num">
                {admin
                  ? <input inputMode="decimal" aria-label={LABEL[s.key]} value={draft[s.key] ?? ""}
                           onChange={(e) => setDraft({ ...draft, [s.key]: e.target.value })} />
                  : s.value}
              </td>
              {admin && (
                <td>
                  <button disabled={String(s.value) === draft[s.key]} onClick={() => save(s.key)}>Save</button>
                </td>
              )}
            </tr>
          ))}
        </tbody>
      </table>
      {msg && <p className="notice" role="status">{msg}</p>}
      {error && <p className="error" role="alert">{error}</p>}
      {admin && (
        <section className="danger-zone">
          <h2>Demo data</h2>
          <p>Deletes every processed invoice and uploaded file, restores the seeded history, and starts a new audit chain.</p>
          <button className="danger" onClick={reset}>Reset demo</button>
        </section>
      )}
    </div>
  );
}
