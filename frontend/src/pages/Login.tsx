import { useState, type FormEvent } from "react";
import { supabase } from "../lib/api";

const DEMO = [
  { email: "clerk@invoiceflow.demo", role: "AP clerk", does: "submits invoices" },
  { email: "approver@invoiceflow.demo", role: "Approver", does: "reviews flagged invoices" },
  { email: "admin@invoiceflow.demo", role: "Administrator", does: "rules, audit, demo reset" },
];

export default function Login({ onSignedIn }: { onSignedIn: () => void }) {
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    const { error } = await supabase.auth.signInWithPassword({ email, password });
    setBusy(false);
    if (error) setError("Email or password is incorrect.");
    else onSignedIn();
  }

  return (
    <div className="login">
      <section className="login-copy">
        <div className="login-brand">
          <img src="/logo-mark.png" alt="" width="64" height="46" />
          <span>InvoiceFlow</span>
        </div>
        <h1>Every invoice, checked the same way, with the reasons written down.</h1>
        <p>
          InvoiceFlow reads a vendor invoice, matches it to the vendor and purchase order, applies
          your accounts-payable rules and decides: approve, send to a person, or reject.
          Every step is recorded.
        </p>
      </section>
      <form className="login-form" onSubmit={submit}>
        <h2>Sign in</h2>
        <label>
          Email
          <input type="email" autoComplete="username" required value={email} onChange={(e) => setEmail(e.target.value)} />
        </label>
        <label>
          Password
          <input type="password" autoComplete="current-password" required value={password} onChange={(e) => setPassword(e.target.value)} />
        </label>
        {error && <p className="error" role="alert">{error}</p>}
        <button className="primary" disabled={busy}>{busy ? "Signing in…" : "Sign in"}</button>
        <fieldset className="demo-accounts">
          <legend>Demo accounts</legend>
          {DEMO.map((d) => (
            <button type="button" key={d.email} className="demo" onClick={() => setEmail(d.email)}>
              <strong>{d.role}</strong> <span>{d.does}</span>
            </button>
          ))}
        </fieldset>
      </form>
    </div>
  );
}
