import type { Decision } from "./types";

const inrFmt = new Intl.NumberFormat("en-IN", { style: "currency", currency: "INR", minimumFractionDigits: 2 });

export const inr = (n: number | null | undefined) => (n === null || n === undefined ? "—" : inrFmt.format(n));

export const day = (iso: string | null | undefined) =>
  iso ? new Date(iso).toLocaleDateString("en-IN", { day: "numeric", month: "short", year: "numeric" }) : "—";

export function ago(iso: string): string {
  const s = (Date.now() - new Date(iso).getTime()) / 1000;
  if (s < 60) return "just now";
  if (s < 3600) return `${Math.floor(s / 60)} min ago`;
  if (s < 86400) return `${Math.floor(s / 3600)} h ago`;
  return day(iso);
}

export const DECISION_LABEL: Record<Decision, string> = {
  approved: "Approved",
  needs_review: "Needs review",
  rejected: "Rejected",
};

/** Final state a person cares about, combining the system decision and human review. */
export function outcome(r: { decision: Decision | null; review_status: string | null; status: string }):
  { label: string; tone: "green" | "amber" | "red" | "muted" } {
  if (r.status === "queued" || r.status === "running") return { label: "Processing", tone: "muted" };
  if (r.decision === "needs_review") {
    if (r.review_status === "approved") return { label: "Approved after review", tone: "green" };
    if (r.review_status === "rejected") return { label: "Rejected after review", tone: "red" };
    return { label: "Needs review", tone: "amber" };
  }
  if (r.decision === "approved") return { label: "Approved", tone: "green" };
  if (r.decision === "rejected") return { label: "Rejected", tone: "red" };
  return { label: "—", tone: "muted" };
}

export const STAGES: { key: string; label: string; blurb: string }[] = [
  { key: "ingest", label: "Receive file", blurb: "Size, fingerprint, exact-file duplicates" },
  { key: "inspect", label: "Inspect document", blurb: "Text layer, hidden text, embedded instructions" },
  { key: "extract", label: "Read with AI", blurb: "Gemini extracts fields into a fixed schema" },
  { key: "verify", label: "Verify values", blurb: "Arithmetic, confidence, grounding in visible text" },
  { key: "vendor", label: "Match vendor", blurb: "GSTIN, name, status, bank details" },
  { key: "po", label: "Match purchase order", blurb: "Explicit reference or inferred match" },
  { key: "validate", label: "Apply rules", blurb: "Duplicates, PO balance, line items, limits" },
  { key: "decide", label: "Decide", blurb: "Approve, send for review, or reject" },
];
