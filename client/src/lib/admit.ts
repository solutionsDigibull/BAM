// Server-side admit of the BFF session against the CENTRAL AUTHORITY (the source of truth). The Auth.js
// cookie is only a token carrier: a stateless encrypted JWT looks "live" until its own expiry, so logout-all,
// a revoked admission or an epoch bump elsewhere would not end it. Every protected page and every session
// read therefore asks sbam-api (which re-admits on each request) and treats a 401 as "session over".
// Results are cached for a few seconds per session so a page of many requests costs one call, which also
// bounds how long a revoke can go unnoticed by the shell (the API itself re-admits every data request).
import { APP_LEASE_HEADER, APP_LEASE_SIG_HEADER, APP_LEASE_TS_HEADER, isAppLease, signAppLease } from "./app-lease";
import { CONTEXT_HEADER } from "./tenant-workspace";

export type Admit = "ok" | "revoked" | "unavailable";

export const ADMIT_TTL_MS = 5_000;
const MAX_ENTRIES = 1_000;
const cache = new Map<string, { at: number; result: Admit }>();

async function digest(text: string): Promise<string> {
  const bytes = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(text));
  return Array.from(new Uint8Array(bytes), (b) => b.toString(16).padStart(2, "0")).join("");
}

export function resetAdmitCache(): void {
  cache.clear();
}

export async function admit(
  input: { accessToken: string; appLease?: unknown; context?: string },
  apiUrl: string,
  doFetch: typeof fetch = fetch,
  now: number = Date.now(),
): Promise<Admit> {
  // the key never holds a token: its hash identifies (token, lease, workspace context) for a moment
  const key = await digest(`${input.accessToken}\n${String(input.appLease ?? "")}\n${input.context ?? ""}`);
  const hit = cache.get(key);
  if (hit && now - hit.at < ADMIT_TTL_MS) return hit.result;
  const path = "/api/v1/me";
  const headers = new Headers({ authorization: `Bearer ${input.accessToken}` });
  if (isAppLease(input.appLease)) {
    headers.set(APP_LEASE_HEADER, input.appLease);
    const attestKey = process.env.BFF_ATTESTATION_KEY;
    if (attestKey) {
      const signed = await signAppLease(attestKey, input.appLease, "GET", path, Math.floor(now / 1000));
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
  if (result !== "unavailable") {
    if (cache.size >= MAX_ENTRIES) cache.delete(cache.keys().next().value as string);
    cache.set(key, { at: now, result });
  }
  return result;
}
