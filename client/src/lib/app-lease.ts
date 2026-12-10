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
): Promise<string | undefined> {
  try {
    const res = await doFetch(`${apiUrl}/api/v1/auth/app-lease`, {
      method: "POST",
      headers: { authorization: `Bearer ${accessToken}` },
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
