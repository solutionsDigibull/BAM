// CSRF: the session cookie is SameSite=Lax; state-changing requests must also come from this origin.
import type { NextRequest } from "next/server";

/** Compare with the Host the browser used: in a container nextUrl.origin is the bind address. */
export function sameOrigin(req: NextRequest): boolean {
  const origin = req.headers.get("origin");
  const host = req.headers.get("x-forwarded-host") ?? req.headers.get("host");
  if (!origin || !host) return false;
  try {
    const incoming = new URL(origin);
    if (process.env.AUTH_URL) return incoming.origin === new URL(process.env.AUTH_URL).origin;
    // Local container development may expose a host differing from the bind address.
    return incoming.host === host && incoming.protocol === req.nextUrl.protocol;
  } catch {
    return false; // "null" or malformed Origin
  }
}
