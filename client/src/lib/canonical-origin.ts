/**
 * One browser origin per deployment. Auth.js builds its callback from AUTH_URL and keeps its state/PKCE cookies on the host
 * the sign-in started on, so a sign-in begun on `127.0.0.1` while AUTH_URL says `localhost` returns to a host that has no
 * such cookies (`/login?error=Configuration`). Only LOOPBACK aliases of the configured origin are redirected (never an
 * arbitrary host: no open redirect), and only for safe methods.
 */
const LOOPBACK = new Set(["localhost", "127.0.0.1", "[::1]"]);

export function canonicalRedirect(
  authUrl: string | undefined,
  requestUrl: string,
  method: string,
): string | null {
  if (!authUrl || (method !== "GET" && method !== "HEAD")) return null;
  let canonical: URL;
  let requested: URL;
  try {
    canonical = new URL(authUrl);
    requested = new URL(requestUrl);
  } catch {
    return null;
  }
  if (!LOOPBACK.has(canonical.hostname) || !LOOPBACK.has(requested.hostname)) return null;
  if (canonical.hostname === requested.hostname) return null;
  return `${canonical.origin}${requested.pathname}${requested.search}`;
}
