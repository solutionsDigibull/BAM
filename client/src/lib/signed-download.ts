// Authenticated download gateway (A-04). A signed download link is no longer a bearer credential:
// the API binds it to the account and session it was issued to and requires that session's access
// token. The browser holds only the httpOnly Auth.js cookie, so this server-side handler (wrapped in
// Auth.js `auth()`) attaches the access token, exactly like the API proxy. Without a session it
// answers 401 and never contacts the API; a copied URL opened elsewhere reaches nothing.
import type { NextRequest } from "next/server";

import { auth } from "@/auth";
import { apiSessionHeaders, type ApiSessionRequest } from "@/lib/api-session-headers";

import { privateResponse } from "@/lib/auth-browser-policy";

export const problem = (status: number, title: string, detail?: string) =>
  Response.json(
    { type: "about:blank", title, status, ...(detail ? { detail } : {}) },
    { status, headers: { "content-type": "application/problem+json" } },
  );

type AuthedRequest = ApiSessionRequest;

export async function forwardDownload(
  req: AuthedRequest,
  path: string,
  forwardResponse: readonly string[],
): Promise<Response> {
  const accessToken = req.auth?.accessToken;
  if (typeof accessToken !== "string") return problem(401, "Unauthorized");

  let upstream: Response;
  try {
    upstream = await fetch(`${process.env.SBAM_API_URL ?? "http://localhost:8000"}${path}`, {
      method: "GET",
      // Allowlist: the browser's own Cookie/Authorization never reach the API; only the session's
      // access token, workspace context and application lease, attached here, do.
      headers: await apiSessionHeaders(req, path),
      cache: "no-store",
      redirect: "manual",
    });
  } catch {
    return problem(502, "Bad Gateway", "API unreachable.");
  }

  const type = upstream.headers.get("content-type") ?? "";
  if (upstream.status >= 500 && !type.includes("json")) {
    return problem(502, "Bad Gateway", "API returned a non-JSON error.");
  }
  const out = new Headers();
  for (const name of forwardResponse) {
    const value = upstream.headers.get(name);
    if (value) out.set(name, value);
  }
  return new Response(upstream.body, { status: upstream.status, headers: out });
}

/** Wrap a download handler in Auth.js when it is configured; otherwise there is no session (401). */
export function withSession<C>(
  handler: (req: AuthedRequest, ctx: C) => Promise<Response>,
): (req: NextRequest, ctx: C) => Promise<Response> {
  return async (req, ctx) =>
    privateResponse(
      await (process.env.AUTH_SECRET && process.env.KEYCLOAK_ISSUER
        ? (auth(handler as never) as unknown as (r: NextRequest, c: C) => Promise<Response>)(
            req,
            ctx,
          )
        : handler(req, ctx)),
    );
}
