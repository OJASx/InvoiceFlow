export type Role = "clerk" | "approver" | "admin";
export type Decision = "approved" | "needs_review" | "rejected";
export type Severity = "pass" | "warn" | "soft" | "hard";

export interface Me { id: string; email: string; full_name: string; role: Role }

export interface RuleResult {
  rule: string; severity: Severity; title: string; detail: string; stage: string;
  evidence: Record<string, unknown>;
}

export interface StageEvent {
  seq: number; stage: string; status: "running" | "pass" | "warn" | "fail" | "info";
  message: string; evidence: Record<string, unknown>; duration_ms: number | null; created_at: string;
}

export interface RunRow {
  id: string; status: "queued" | "running" | "completed" | "failed";
  decision: Decision | null; review_status: "pending" | "approved" | "rejected" | null;
  approvable_amount: number | null; approved_amount: number | null;
  created_at: string; finished_at: string | null; seconds: number | null;
  invoice_id: string; original_filename: string; invoice_number: string | null;
  invoice_date: string | null; total_amount: number | null; pdf_kind: string | null;
  is_seed: boolean; po_match_method: string | null;
  vendor_name: string | null; vendor_code: string | null; po_number: string | null;
  uploaded_by_name: string | null; issue_count: number;
}

export interface RunDetail extends RunRow {
  reasons: RuleResult[];
  invoice: {
    invoice_number: string | null; invoice_date: string | null; subtotal: number | null;
    tax_amount: number | null; total_amount: number | null; currency: string | null;
    vendor_gstin: string | null; bank_account_last4: string | null; bank_ifsc: string | null;
    extracted: Extracted | null; uploaded_by: string | null;
    file_sha256: string; file_size: number; page_count: number | null;
  };
  lines: { line_no: number; description: string; quantity: number | null; unit_price: number | null; amount: number | null }[];
  events: StageEvent[];
  reviews: { action: "approve" | "reject"; note: string; created_at: string; reviewer: string }[];
}

export interface Extracted {
  vendor_name: string | null; vendor_gstin: string | null; invoice_number: string | null;
  invoice_date: string | null; po_reference: string | null; subtotal: number | null;
  tax_amount: number | null; total_amount: number | null; bank_account_number: string | null;
  bank_ifsc: string | null;
  confidence: Record<string, number>;
  suspicious_instructions: string[];
}

export interface Sample { file: string; title: string; story: string; expect: Decision }

export interface PO {
  id: string; po_number: string; issued_on: string; status: string; total_amount: number;
  vendor_code: string; vendor_name: string;
  approved_amount: number; pending_amount: number; remaining_amount: number;
}
