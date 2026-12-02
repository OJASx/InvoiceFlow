import { useEffect, useRef, useState, type DragEvent } from "react";
import { useNavigate } from "react-router-dom";
import { useMe } from "../App";
import { api, post } from "../lib/api";
import { DECISION_LABEL } from "../lib/format";
import type { Sample } from "../lib/types";

export default function Process() {
  const me = useMe();
  const nav = useNavigate();
  const [samples, setSamples] = useState<Sample[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [over, setOver] = useState(false);
  const input = useRef<HTMLInputElement>(null);
  const canSubmit = me.role === "clerk" || me.role === "admin";

  useEffect(() => { api<Sample[]>("/samples").then(setSamples).catch(() => {}); }, []);

  async function upload(file: File) {
    setError(null);
    if (file.type && file.type !== "application/pdf") return setError("Only PDF invoices can be processed.");
    if (file.size > 10 * 1024 * 1024) return setError("This file is larger than 10 MB.");
    setBusy("upload");
    const fd = new FormData();
    fd.append("file", file);
    try {
      const r = await api<{ run_id: string }>("/invoices", { method: "POST", body: fd });
      nav(`/runs/${r.run_id}`);
    } catch (e) {
      setError((e as Error).message);
      setBusy(null);
    }
  }

  async function runSample(s: Sample) {
    setError(null);
    setBusy(s.file);
    try {
      const r = await post<{ run_id: string }>(`/samples/${encodeURIComponent(s.file)}/run`);
      nav(`/runs/${r.run_id}`);
    } catch (e) {
      setError((e as Error).message);
      setBusy(null);
    }
  }

  function onDrop(e: DragEvent) {
    e.preventDefault();
    setOver(false);
    const f = e.dataTransfer.files?.[0];
    if (f) upload(f);
  }

  return (
    <div className="page">
      <header className="page-head">
        <h1>Process an invoice</h1>
        <p>Upload a vendor invoice as a PDF. You'll watch each check run and get a decision with its reasons.</p>
      </header>

      {!canSubmit && (
        <p className="notice">
          Approvers don't submit invoices. Keeping submission and approval with different people is a
          separation-of-duties control. Open the <a href="/review">review queue</a> instead.
        </p>
      )}

      {canSubmit && (
        <>
          <div
            className={`drop ${over ? "over" : ""}`}
            onDragOver={(e) => { e.preventDefault(); setOver(true); }}
            onDragLeave={() => setOver(false)}
            onDrop={onDrop}
          >
            <p className="drop-title">Drop a PDF invoice here</p>
            <p className="muted">One file at a time, up to 10 MB and 10 pages.</p>
            <button className="primary" onClick={() => input.current?.click()} disabled={!!busy}>
              {busy === "upload" ? "Uploading…" : "Choose file"}
            </button>
            <input ref={input} type="file" accept="application/pdf" hidden
                   onChange={(e) => e.target.files?.[0] && upload(e.target.files[0])} />
          </div>
          {error && <p className="error" role="alert">{error}</p>}

          <section className="samples" aria-labelledby="samples-h">
            <h2 id="samples-h">Or run a prepared invoice</h2>
            <p className="muted">Each one exercises a different path through the rules.</p>
            <ul>
              {samples.map((s) => (
                <li key={s.file}>
                  <div>
                    <h3>{s.title}</h3>
                    <p>{s.story}</p>
                  </div>
                  <span className={`expect tone-${toneOf(s.expect)}`}>Expected: {DECISION_LABEL[s.expect]}</span>
                  <button onClick={() => runSample(s)} disabled={!!busy}>
                    {busy === s.file ? "Starting…" : "Run"}
                  </button>
                </li>
              ))}
            </ul>
          </section>
        </>
      )}
    </div>
  );
}

const toneOf = (d: string) => (d === "approved" ? "green" : d === "rejected" ? "red" : "amber");
