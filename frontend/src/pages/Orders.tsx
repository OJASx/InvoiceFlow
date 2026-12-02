import { useEffect, useState } from "react";
import { api } from "../lib/api";
import { day, inr } from "../lib/format";
import type { PO } from "../lib/types";

export default function Orders() {
  const [pos, setPos] = useState<PO[]>([]);
  useEffect(() => { api<PO[]>("/pos").then(setPos).catch(() => {}); }, []);

  return (
    <div className="page">
      <header className="page-head">
        <h1>Purchase orders</h1>
        <p>How much of each order is already approved, how much is waiting for review, and what's left.
           Pending invoices count as committed, so two invoices can't both use the same balance.</p>
      </header>
      <table className="ledger">
        <thead>
          <tr>
            <th>Order</th>
            <th className="num">Value</th>
            <th className="bar-col">Used</th>
            <th className="num">Remaining</th>
          </tr>
        </thead>
        <tbody>
          {pos.map((p) => {
            const w = (x: number) => `${Math.min(100, (x / p.total_amount) * 100)}%`;
            return (
              <tr key={p.id}>
                <td>
                  <strong>{p.po_number}</strong>
                  <span className="sub">{p.vendor_name}, issued {day(p.issued_on)}</span>
                </td>
                <td className="num">{inr(p.total_amount)}</td>
                <td className="bar-col">
                  <div className="bar" role="img"
                       aria-label={`Approved ${inr(p.approved_amount)}, pending ${inr(p.pending_amount)}`}>
                    <span className="b-approved" style={{ width: w(p.approved_amount) }} />
                    <span className="b-pending" style={{ width: w(p.pending_amount) }} />
                  </div>
                  <span className="sub">
                    {inr(p.approved_amount)} approved{p.pending_amount > 0 && `, ${inr(p.pending_amount)} pending`}
                  </span>
                </td>
                <td className={`num ${p.remaining_amount <= 0 ? "t-red" : ""}`}>{inr(p.remaining_amount)}</td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
