import { useEffect, useState } from "react";
import { api } from "../lib/api";
import { inr } from "../lib/format";
import type { RunRow } from "../lib/types";
import RunsTable from "../components/RunsTable";

interface Stats {
  total_runs: number; auto_approved: number; needs_review: number; rejected: number;
  awaiting_review: number; in_progress: number; avg_seconds: number | null;
  blocked_amount: number; auto_approval_rate: number | null;
  top_flags: { rule: string; title: string; n: number }[];
}

const FILTERS = [
  { key: "", label: "All" },
  { key: "approved", label: "Approved" },
  { key: "needs_review", label: "Sent to review" },
  { key: "rejected", label: "Rejected" },
];

export default function Dashboard() {
  const [stats, setStats] = useState<Stats | null>(null);
  const [runs, setRuns] = useState<RunRow[]>([]);
  const [filter, setFilter] = useState("");
  const [q, setQ] = useState("");

  useEffect(() => {
    const load = () => {
      api<Stats>("/stats").then(setStats).catch(() => {});
      const p = new URLSearchParams();
      if (filter) p.set("decision", filter);
      if (q.trim()) p.set("q", q.trim());
      api<RunRow[]>(`/runs?${p}`).then(setRuns).catch(() => {});
    };
    load();
    const t = setInterval(load, 5000);
    return () => clearInterval(t);
  }, [filter, q]);

  return (
    <div className="page">
      <header className="page-head">
        <h1>Dashboard</h1>
        <p>Every invoice processed, what was decided and why.</p>
      </header>

      {stats && (
        <dl className="figures">
          <div><dt>Processed</dt><dd>{stats.total_runs}</dd></div>
          <div><dt>Approved automatically</dt><dd>{stats.auto_approved}
            {stats.auto_approval_rate != null && <small>{Math.round(stats.auto_approval_rate * 100)}%</small>}</dd></div>
          <div><dt>Waiting for a person</dt><dd className="t-amber">{stats.awaiting_review}</dd></div>
          <div><dt>Rejected</dt><dd className="t-red">{stats.rejected}</dd></div>
          <div><dt>Payments stopped</dt><dd>{inr(stats.blocked_amount)}</dd></div>
          <div><dt>Average time</dt><dd>{stats.avg_seconds != null ? `${stats.avg_seconds.toFixed(1)} s` : "—"}</dd></div>
        </dl>
      )}

      <div className="dash-grid">
        <section aria-labelledby="runs-h">
          <div className="toolbar">
            <h2 id="runs-h">Runs</h2>
            <div className="seg" role="group" aria-label="Filter by outcome">
              {FILTERS.map((f) => (
                <button key={f.key} aria-pressed={filter === f.key} onClick={() => setFilter(f.key)}>{f.label}</button>
              ))}
            </div>
            <input type="search" placeholder="Search invoice, vendor or PO" aria-label="Search runs"
                   value={q} onChange={(e) => setQ(e.target.value)} />
          </div>
          <RunsTable runs={runs} empty="No invoices match. Process one from the first page." />
        </section>

        <aside aria-labelledby="flags-h" className="flags">
          <h2 id="flags-h">Why invoices get stopped</h2>
          {stats?.top_flags.length ? (
            <ol>
              {stats.top_flags.map((f) => (
                <li key={`${f.rule}:${f.title}`}>
                  <span>{f.title}</span>
                  <span className="num">{f.n}</span>
                </li>
              ))}
            </ol>
          ) : <p className="muted">Nothing flagged yet.</p>}
        </aside>
      </div>
    </div>
  );
}
