// Server-side admit of the BFF session against the CENTRAL AUTHORITY (the source of truth). The Auth.js
// cookie is only a token carrier: a stateless encrypted JWT looks "live" until its own expiry, so logout-all,
// a revoked admission or an epoch bump elsewhere would not end it. Every protected page and every session
// read therefore asks sbam-api (which re-admits on each request) and treats a 401 as "session over".
// NOTHING is cached: a revoked session must never be served from a stale "ok" (the 5 s result cache let a
// logout-everywhere go unseen on /api/auth/session, the jwt callback and the proxy for up to 5 s: proved live).
// Concurrent asks for the same session share ONE in-flight call, so a page of parallel requests still costs one
// call, and the answer is never older than the request that asked. This is the ONE admit every session-read path
// uses (direct GET /api/auth/session, the jwt/session callbacks and refresh, the proxy, the page guard).
import {
  APP_LEASE_HEADER,
  APP_LEASE_SIG_HEADER,
  APP_LEASE_TS_HEADER,
  isAppLease,
  signAppLease,
} from "./app-lease";
import { CONTEXT_HEADER } from "./tenant-workspace";

export type Admit = "ok" | "revoked" | "unavailable";

export const ADMIT_TTL_MS = 0; // no result cache: see the header
const inflight = new Map<string, Promise<Admit>>();

async function digest(text: string): Promise<string> {
  const bytes = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(text));
  return Array.from(new Uint8Array(bytes), (b) => b.toString(16).padStart(2, "0")).join("");
}

export function resetAdmitCache(): void {
  inflight.clear();
}

export async function admit(
  input: { accessToken: string; appLease?: unknown; context?: string },
  apiUrl: string,
  doFetch: typeof fetch = fetch,
  now: number = Date.now(),
): Promise<Admit> {
  // the key never holds a token: its hash identifies (token, lease, workspace context) for a moment
  const key = await digest(
    `${input.accessToken}\n${String(input.appLease ?? "")}\n${input.context ?? ""}`,
  );
  const pending = inflight.get(key);
  if (pending) return pending; // an identical ask is already on its way: share it, never reuse its past answer
  const run = ask(input, apiUrl, doFetch, now);
  inflight.set(key, run);
  try {
    return await run;
  } finally {
    inflight.delete(key);
  }
}

async function ask(
  input: { accessToken: string; appLease?: unknown; context?: string },
  apiUrl: string,
  doFetch: typeof fetch,
  now: number,
): Promise<Admit> {
  const path = "/api/v1/me";
  const headers = new Headers({ authorization: `Bearer ${input.accessToken}` });
  if (isAppLease(input.appLease)) {
    headers.set(APP_LEASE_HEADER, input.appLease);
    const attestKey = process.env.BFF_ATTESTATION_KEY;
    if (attestKey) {
      const signed = await signAppLease(
        attestKey,
        input.appLease,
        "GET",
        path,
        Math.floor(now / 1000),
      );
      headers.set(APP_LEASE_TS_HEADER, signed.ts);
      headers.set(APP_LEASE_SIG_HEADER, signed.sig);
    }
  }
  if (input.context) headers.set(CONTEXT_HEADER, input.context);
  let result: Admit;
  try {
    const res = await doFetch(`${apiUrl}${path}`, {
      headers,
      cache: "no-store",
      redirect: "manual",
      signal: AbortSignal.timeout(3000),
    });
    // 401 is the authority saying this session is over; 5xx/network is NOT a revoke (the API still
    // refuses every data request on its own), so it is reported, never cached as ok.
    result = res.ok ? "ok" : res.status === 401 ? "revoked" : "unavailable";
  } catch {
    result = "unavailable";
  }
  return result;
}
