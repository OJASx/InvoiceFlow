import { useNavigate } from "react-router-dom";
import { ago, inr, outcome } from "../lib/format";
import type { RunRow } from "../lib/types";

export default function RunsTable({ runs, empty }: { runs: RunRow[]; empty: string }) {
  const nav = useNavigate();
  if (!runs.length) return <p className="empty">{empty}</p>;
  return (
    <table className="ledger">
      <thead>
        <tr>
          <th>Invoice</th>
          <th>Purchase order</th>
          <th className="num">Amount</th>
          <th>Outcome</th>
          <th className="num">Issues</th>
          <th>Received</th>
        </tr>
      </thead>
      <tbody>
        {runs.map((r) => {
          const oc = outcome(r);
          return (
            <tr key={r.id} onClick={() => nav(`/runs/${r.id}`)} className="clickable">
              <td>
                <a href={`/runs/${r.id}`} onClick={(e) => { e.preventDefault(); nav(`/runs/${r.id}`); }}>
                  {r.invoice_number ?? r.original_filename}
                </a>
                <span className="sub">{r.vendor_name ?? "Unknown vendor"}{r.is_seed ? ", seeded history" : ""}</span>
              </td>
              <td className="nowrap">{r.po_number ?? <span className="muted">none</span>}{r.po_match_method === "inferred" && <span className="sub">inferred</span>}</td>
              <td className="num">{inr(r.total_amount)}</td>
              <td><span className={`pill tone-${oc.tone}`}>{oc.label}</span></td>
              <td className="num">{r.issue_count || ""}</td>
              <td className="muted">{ago(r.created_at)}</td>
            </tr>
          );
        })}
      </tbody>
    </table>
  );
}
