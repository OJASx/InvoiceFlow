import { useEffect, useRef, useState, type ReactNode } from "react";
import * as pdfjs from "pdfjs-dist";
import workerUrl from "pdfjs-dist/build/pdf.worker.min.mjs?url";
import { api } from "../lib/api";

pdfjs.GlobalWorkerOptions.workerSrc = workerUrl;

/**
 * Renders page 1 of the invoice to a <canvas> with pdf.js.
 * The PDF is fetched with the user's token (the storage bucket is private) and
 * never opened in the browser's own PDF viewer, so embedded PDF JavaScript
 * cannot run (pdf.js does not execute document scripts; XFA forms are off).
 */
export default function PdfView({ runId, available, children }:
  { runId: string; available: boolean; children?: ReactNode }) {
  const canvas = useRef<HTMLCanvasElement>(null);
  const [state, setState] = useState<"loading" | "ready" | "none" | "error">(available ? "loading" : "none");

  useEffect(() => {
    if (!available) return;
    let cancelled = false;
    (async () => {
      try {
        const blob = await api<Blob>(`/runs/${runId}/pdf`);
        const data = new Uint8Array(await blob.arrayBuffer());
        const doc = await pdfjs.getDocument({ data, enableXfa: false }).promise;
        const page = await doc.getPage(1);
        if (cancelled || !canvas.current) return;
        const base = page.getViewport({ scale: 1 });
        const scale = (canvas.current.parentElement!.clientWidth / base.width) * (window.devicePixelRatio || 1);
        const vp = page.getViewport({ scale });
        canvas.current.width = vp.width;
        canvas.current.height = vp.height;
        await page.render({ canvas: canvas.current, viewport: vp }).promise;
        if (!cancelled) setState("ready");
      } catch {
        if (!cancelled) setState("error");
      }
    })();
    return () => { cancelled = true; };
  }, [runId, available]);

  return (
    <div className={`sheet pdf-${state}`}>
      {state === "none" && <p className="sheet-empty">No file: this invoice was part of the seeded history.</p>}
      {state === "error" && <p className="sheet-empty">The invoice file couldn't be displayed.</p>}
      <canvas ref={canvas} aria-label="Invoice page 1" role="img" hidden={state !== "ready" && state !== "loading"} />
      {children}
    </div>
  );
}
