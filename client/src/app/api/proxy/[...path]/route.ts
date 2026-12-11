// API proxy (TD §9.1, E1.14): the browser calls /api/proxy/api/v1/*. This handler attaches the access
// token from the encrypted httpOnly session cookie, so the token never reaches browser JS or storage.
// Silent refresh (E2.5): wrapped in Auth.js `auth()`, so the jwt callback refreshes a token that is about to
// expire and the rotated tokens are written back to the session cookie on this response. A failed refresh
// answers 401 and the UI sends the user to login.
import type { NextRequest } from "next/server";

import { auth } from "@/auth";
import { admit } from "@/lib/admit";

import {
  APP_LEASE_HEADER,
  APP_LEASE_SIG_HEADER,
  APP_LEASE_TS_HEADER,
  isAppLease,
  signAppLease,
} from "@/lib/app-lease";
import { privateResponse } from "@/lib/auth-browser-policy";
import { upstreamPath } from "@/lib/proxy-path";
import { sameOrigin } from "@/lib/same-origin";
import { CONTEXT_HEADER, EXPECTED_HEADER, cookieName } from "@/lib/tenant-workspace";

const API_URL = process.env.SBAM_API_URL ?? "http://localhost:8000";
const FORWARD_REQUEST = [
  "accept",
  "content-type",
  "if-match",
  "idempotency-key",
  "x-correlation-id",
  EXPECTED_HEADER, // the tenant this page believes it is in: a stale page is refused (409)
  "mcp-session-id", // the workflow UI's MCP client in Staging (staging/mcp): the session its server opened
  "mcp-protocol-version",
];
const FORWARD_RESPONSE = [
  "cache-control", // no-store on downloads of tenant data (masters export)
  "content-disposition", // the file name of a download
  "content-type",
  "etag",
  "location",
  "retry-after",
  "x-correlation-id",
  "mcp-session-id", // the Staging MCP server's reply to `initialize`: without it the next call has no session
  "mcp-protocol-version",
];

const problem = (status: number, title: string, detail?: string) =>
  Response.json(
    { type: "about:blank", title, status, ...(detail ? { detail } : {}) },
    { status, headers: { "content-type": "application/problem+json" } },
  );

const isSecure = () => (process.env.AUTH_URL ?? "").startsWith("https://");

type Ctx = { params: Promise<{ path: string[] }> };

async function forward(
  req: NextRequest & { auth?: { accessToken?: string; appLease?: string } | null },
  ctx: Ctx,
) {
  const path = upstreamPath((await ctx.params).path);
  if (!path) return problem(400, "Bad Request", "Proxy only forwards /api/v1/ paths.");

  // CSRF: the session cookie is SameSite=Lax; writes must also come from this origin. Compare with the
  // Host the browser used: in a container nextUrl.origin is the bind address (0.0.0.0), not the site.
  if (req.method !== "GET" && !sameOrigin(req)) {
    return problem(403, "Forbidden", "Cross-origin write refused.");
  }

  const accessToken = req.auth?.accessToken;
  if (typeof accessToken !== "string") return problem(401, "Unauthorized");

  // Central session admit (S6c), the same one /me and the protected pages use: a REVOKED session answers 401
  // here too. Without it, routes the API does not re-admit (e.g. /workspaces) kept answering a revoked cookie.
  // Unreachable authority is not a revoke: the API still refuses every data request on its own.
  const admitted = await admit(
    {
      accessToken,
      appLease: req.auth?.appLease,
      context: req.cookies.get(cookieName(isSecure()))?.value,
    },
    API_URL,
  );
  if (admitted === "revoked") return problem(401, "Unauthorized");
  if (admitted === "unavailable") {
    // Fail-open ONLY where the API re-admits on its own (tenant-scoped data routes). The account routes
    // (/workspaces, /workspaces/select) check the token's identity but not the central session, so for them the
    // proxy admit is the only revoke check: they fail CLOSED. Every occurrence is logged (no token, no path
    // beyond the route family) so a common "unavailable" is seen instead of silently masking a problem.
    const accountRoute = /^\/api\/v1\/workspaces(?:\/|$|\?)/.test(path);
    console.warn(JSON.stringify({ event: "proxy_admit_unavailable", failClosed: accountRoute }));
    if (accountRoute) return problem(503, "Service Unavailable", "Session check unavailable.");
  }

  // Allowlist: the browser's Authorization and Cookie never reach sbam-api.
  const headers = new Headers({ authorization: `Bearer ${accessToken}` });
  for (const name of FORWARD_REQUEST) {
    const value = req.headers.get(name);
    if (value) headers.set(name, value);
  }
  // AUTH-SEL-2 #1: the server-owned app lease comes ONLY from the encrypted session (never a browser header).
  const appLease = req.auth?.appLease;
  if (isAppLease(appLease)) {
    headers.set(APP_LEASE_HEADER, appLease);
    const attestKey = process.env.BFF_ATTESTATION_KEY;
    if (attestKey) {
      const signed = await signAppLease(attestKey, appLease, req.method, `${path}`);
      headers.set(APP_LEASE_TS_HEADER, signed.ts);
      headers.set(APP_LEASE_SIG_HEADER, signed.sig);
    }
  }

  // DIG-5: the site the browser used, so the API can point uploads at this site's /files/ instead of a
  // localhost default. The edge proxy's value wins; in a container nextUrl is the bind address.
  const host = req.headers.get("x-forwarded-host") ?? req.headers.get("host");
  if (host) headers.set("x-forwarded-host", host);
  headers.set(
    "x-forwarded-proto",
    req.headers.get("x-forwarded-proto") ?? req.nextUrl.protocol.replace(/:$/, ""),
  );

  // The server-signed workspace context comes ONLY from the httpOnly cookie, never from a request
  // header the page could set (the allowlist above drops any browser-supplied x-bam-workspace).
  const context = req.cookies.get(cookieName(isSecure()))?.value;
  if (context) headers.set(CONTEXT_HEADER, context);

  let upstream: Response;
  try {
    upstream = await fetch(`${API_URL}${path}${req.nextUrl.search}`, {
      method: req.method,
      headers,
      body: req.method === "GET" || req.method === "DELETE" ? undefined : req.body,
      // @ts-expect-error -- Node fetch needs duplex to stream a request body (not in the DOM types).
      duplex: "half",
      cache: "no-store",
      redirect: "manual",
    });
  } catch {
    return problem(502, "Bad Gateway", "API unreachable.");
  }

  const type = upstream.headers.get("content-type") ?? "";
  if (upstream.status >= 500 && !type.includes("json")) {
    return problem(
      upstream.status === 503 ? 503 : 502,
      "Bad Gateway",
      "API returned a non-JSON error.",
    );
  }
  const out = new Headers();
  for (const name of FORWARD_RESPONSE) {
    const value = upstream.headers.get(name);
    if (value) out.set(name, value);
  }
  return new Response(upstream.body, { status: upstream.status, headers: out });
}

// Auth.js needs AUTH_SECRET and an issuer; without them there is no session, so forward() still
// validates the path and origin, then answers 401.
const handle = async (req: NextRequest, ctx: Ctx) =>
  privateResponse(
    await (process.env.AUTH_SECRET && process.env.KEYCLOAK_ISSUER
      ? (auth(forward as never) as unknown as (r: NextRequest, c: Ctx) => Promise<Response>)(
          req,
          ctx,
        )
      : forward(req, ctx)),
  );

export { handle as DELETE, handle as GET, handle as PATCH, handle as POST, handle as PUT };
