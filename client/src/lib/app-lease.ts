// BFF app-lease bootstrap (AUTH-SEL-2 #1). The app lease is the server-owned UUID of the caller's current
// tenant session lease. It is obtained SERVER-TO-SERVER with the session's own access token, kept only in
// the encrypted httpOnly session cookie, and forwarded by the proxy as `x-bam-app-lease`. The browser can
// neither read nor choose it (the proxy's header allowlist drops any browser-supplied value), and the API
// accepts a joined command only when it equals the lease its own central authority holds for the
// verified issuer/subject/sid/client/actor.
export const APP_LEASE_HEADER = "x-bam-app-lease";
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;

export const isAppLease = (value: unknown): value is string =>
  typeof value === "string" && UUID.test(value);

export async function fetchAppLease(
  apiUrl: string,
  accessToken: string,
  doFetch: typeof fetch = fetch,
  context?: string,
): Promise<string | undefined> {
  try {
    // The lease belongs to the TENANT session, so the API needs the signed workspace context (as `admit` sends it);
    // without a selected workspace there is no lease yet and it is retried on the next token pass.
    const res = await doFetch(`${apiUrl}/api/v1/auth/app-lease`, {
      method: "POST",
      headers: {
        authorization: `Bearer ${accessToken}`,
        ...(context ? { "x-bam-workspace": context } : {}),
      },
      cache: "no-store",
      redirect: "manual",
    });
    if (!res.ok) return undefined;
    const body: unknown = await res.json();
    const id = (body as { app_lease_id?: unknown } | null)?.app_lease_id;
    return isAppLease(id) ? id : undefined;
  } catch {
    return undefined; // fail closed: no lease -> the API refuses joined commands for this session
  }
}

export const APP_LEASE_TS_HEADER = "x-bam-app-lease-ts";
export const APP_LEASE_SIG_HEADER = "x-bam-app-lease-sig";

/** BFF attestation: HMAC-SHA256(key, lease \n METHOD \n path \n unix-seconds), hex. Mirrors the API's check. */
export async function signAppLease(
  key: string,
  lease: string,
  method: string,
  path: string,
  nowSeconds: number = Math.floor(Date.now() / 1000),
): Promise<{ ts: string; sig: string }> {
  const ts = String(nowSeconds);
  const enc = new TextEncoder();
  const k = await crypto.subtle.importKey(
    "raw",
    enc.encode(key),
    { name: "HMAC", hash: "SHA-256" },
    false,
    ["sign"],
  );
  const mac = await crypto.subtle.sign(
    "HMAC",
    k,
    enc.encode(`${lease}\n${method.toUpperCase()}\n${path}\n${ts}`),
  );
  const sig = Array.from(new Uint8Array(mac), (b) => b.toString(16).padStart(2, "0")).join("");
  return { ts, sig };
}
