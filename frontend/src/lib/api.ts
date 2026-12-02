import { createClient, type Session } from "@supabase/supabase-js";

export const API = (import.meta.env.VITE_API_URL as string) || "http://localhost:8000/api";

// Only the public (publishable) key lives in the browser. Everything privileged
// happens in the backend, which re-verifies the JWT and the user's role.
export const supabase = createClient(
  import.meta.env.VITE_SUPABASE_URL || "http://localhost",
  import.meta.env.VITE_SUPABASE_PUBLISHABLE_KEY || "public-anon-placeholder",
  { auth: { persistSession: true, autoRefreshToken: true } },
);

// Local development hook for automated UI checks: a token injected by the test
// harness. Compiled out of production builds (import.meta.env.DEV is false there).
function devToken(): string | null {
  if (!import.meta.env.DEV) return null;
  try { return localStorage.getItem("invoiceflow-dev-token"); } catch { return null; }
}

let session: Session | null = null;
supabase.auth.onAuthStateChange((_e, s) => { session = s; });

export async function token(): Promise<string | null> {
  const dev = devToken();
  if (dev) return dev;
  if (!session) session = (await supabase.auth.getSession()).data.session;
  return session?.access_token ?? null;
}

export class ApiError extends Error {
  constructor(public status: number, message: string) { super(message); }
}

export async function api<T = unknown>(path: string, init: RequestInit = {}): Promise<T> {
  const t = await token();
  const headers = new Headers(init.headers);
  if (t) headers.set("Authorization", `Bearer ${t}`);
  if (init.body && !(init.body instanceof FormData)) headers.set("Content-Type", "application/json");
  const res = await fetch(`${API}${path}`, { ...init, headers });
  if (res.status === 401 && !devToken()) {
    await supabase.auth.signOut();
  }
  if (!res.ok) {
    let msg = `Request failed (${res.status})`;
    try {
      const body = await res.json();
      if (body?.error) msg = body.error;
    } catch { /* not JSON */ }
    throw new ApiError(res.status, msg);
  }
  const type = res.headers.get("content-type") || "";
  return (type.includes("application/json") ? res.json() : res.blob()) as Promise<T>;
}

export const post = <T,>(path: string, body?: unknown) =>
  api<T>(path, { method: "POST", body: body === undefined ? undefined : JSON.stringify(body) });
