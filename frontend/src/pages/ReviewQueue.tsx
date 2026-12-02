import { useEffect, useState } from "react";
import { useMe } from "../App";
import { api } from "../lib/api";
import type { RunRow } from "../lib/types";
import RunsTable from "../components/RunsTable";

export default function ReviewQueue() {
  const me = useMe();
  const [runs, setRuns] = useState<RunRow[] | null>(null);

  useEffect(() => {
    const load = () => api<RunRow[]>("/runs?decision=pending_review").then(setRuns).catch(() => {});
    load();
    const t = setInterval(load, 5000);
    return () => clearInterval(t);
  }, []);

  return (
    <div className="page">
      <header className="page-head">
        <h1>Review queue</h1>
        <p>
          Invoices the rules couldn't settle on their own. Open one to see what was flagged, then approve
          or reject it with a reason.
          {me.role === "clerk" && " Only approvers and administrators can decide."}
        </p>
      </header>
      {runs && <RunsTable runs={runs} empty="Nothing is waiting for review." />}
    </div>
  );
}
