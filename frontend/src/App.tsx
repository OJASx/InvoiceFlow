import { createContext, useContext, useEffect, useState, type ReactNode } from "react";
import { BrowserRouter, NavLink, Navigate, Route, Routes } from "react-router-dom";
import { api, supabase, token } from "./lib/api";
import type { Me } from "./lib/types";
import Login from "./pages/Login";
import Process from "./pages/Process";
import Run from "./pages/Run";
import Dashboard from "./pages/Dashboard";
import ReviewQueue from "./pages/ReviewQueue";
import Orders from "./pages/Orders";
import Audit from "./pages/Audit";
import Rules from "./pages/Rules";

const MeCtx = createContext<Me | null>(null);
export const useMe = () => useContext(MeCtx)!;

export default function App() {
  const [me, setMe] = useState<Me | null | undefined>(undefined);

  async function load() {
    if (!(await token())) return setMe(null);
    try { setMe(await api<Me>("/me")); } catch { setMe(null); }
  }

  useEffect(() => {
    load();
    const { data } = supabase.auth.onAuthStateChange((evt) => {
      if (evt === "SIGNED_IN" || evt === "SIGNED_OUT") load();
    });
    return () => data.subscription.unsubscribe();
  }, []);

  if (me === undefined) return <div className="boot" aria-busy="true" />;
  if (me === null) return <Login onSignedIn={load} />;

  return (
    <MeCtx.Provider value={me}>
      <BrowserRouter future={{ v7_startTransition: true, v7_relativeSplatPath: true }}>
        <Shell>
          <Routes>
            <Route path="/" element={<Process />} />
            <Route path="/runs/:id" element={<Run />} />
            <Route path="/dashboard" element={<Dashboard />} />
            <Route path="/review" element={<ReviewQueue />} />
            <Route path="/orders" element={<Orders />} />
            <Route path="/audit" element={<Audit />} />
            <Route path="/rules" element={<Rules />} />
            <Route path="*" element={<Navigate to="/" replace />} />
          </Routes>
        </Shell>
      </BrowserRouter>
    </MeCtx.Provider>
  );
}

function Shell({ children }: { children: ReactNode }) {
  const me = useMe();
  const [pending, setPending] = useState<number | null>(null);
  useEffect(() => {
    const tick = () => api<{ awaiting_review: number }>("/stats").then((s) => setPending(s.awaiting_review)).catch(() => {});
    tick();
    const t = setInterval(tick, 10000);
    return () => clearInterval(t);
  }, []);

  const roleLabel = { clerk: "AP clerk", approver: "Approver", admin: "Administrator" }[me.role];
  return (
    <div className="shell">
      <a className="skip" href="#main">Skip to content</a>
      <nav className="rail" aria-label="Main">
        <div className="brand">
          <svg viewBox="0 0 32 32" aria-hidden="true"><rect x="3" y="3" width="26" height="26" rx="3" fill="none" stroke="currentColor" strokeWidth="3"/><path d="M10 16.5l4 4 8-9" fill="none" stroke="currentColor" strokeWidth="3" strokeLinecap="round" strokeLinejoin="round"/></svg>
          <span>InvoiceFlow</span>
        </div>
        <NavLink to="/" end>Process invoice</NavLink>
        <NavLink to="/dashboard">Dashboard</NavLink>
        <NavLink to="/review">
          Review queue {pending ? <span className="count" aria-label={`${pending} waiting`}>{pending}</span> : null}
        </NavLink>
        <NavLink to="/orders">Purchase orders</NavLink>
        <NavLink to="/audit">Audit trail</NavLink>
        <NavLink to="/rules">Rules</NavLink>
        <div className="who">
          <strong>{me.full_name}</strong>
          <span>{roleLabel}</span>
          <button className="link" onClick={() => { localStorage.removeItem("invoiceflow-dev-token"); supabase.auth.signOut(); }}>
            Sign out
          </button>
        </div>
      </nav>
      <main id="main">{children}</main>
    </div>
  );
}
