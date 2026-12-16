import type { NextRequest } from "next/server";

import { handlers } from "@/auth";
import { admit } from "@/lib/admit";
import { privateResponse } from "@/lib/auth-browser-policy";
import { keycloakEnabled } from "@/lib/session";
import { cookieName } from "@/lib/tenant-workspace";

// Without KEYCLOAK_ISSUER Auth.js has no valid provider and answers every request with a 500.
const notConfigured = () =>
  Response.json(
    {
      type: "about:blank",
      title: "Not Found",
      status: 404,
      detail: "Keycloak sign-in is not configured.",
    },
    { status: 404, headers: { "content-type": "application/problem+json" } },
  );

// The server-side session carries the tokens (for /api/proxy and logout). The browser-facing session
// endpoint must never return them, so they are removed here (E2.5-T06).
const SERVER_ONLY = ["accessToken", "idToken", "refreshToken", "appLease"];

const API_URL = process.env.SBAM_API_URL ?? "http://localhost:8000";
const isSecure = () => (process.env.AUTH_URL ?? "").startsWith("https://");

const noSession = (res: Response): Response => {
  const headers = new Headers(res.headers);
  headers.delete("content-length");
  return new Response("null", { status: res.status, headers });
};

async function withoutTokens(res: Response, req: NextRequest): Promise<Response> {
  if (!res.headers.get("content-type")?.includes("json")) return res;
  const body = await res.json();
  // S6c, completed: ask the central authority HERE, on the session read itself, so a revoked cookie reads as
  // `null` on the very first /api/auth/session without any BFF page visit having ended it first (never cached; an unreachable authority
  // is not a revoke but also never an identity).
  if (body && typeof body === "object" && typeof body.accessToken === "string" && !body.error) {
    const verdict = await admit(
      {
        accessToken: body.accessToken,
        appLease: body.appLease,
        context: req.cookies.get(cookieName(isSecure()))?.value,
      },
      API_URL,
    );
    if (verdict === "revoked") return noSession(res);
    if (verdict === "unavailable") {
      // FAIL CLOSED: an identity is never returned on a guess. Nothing is persisted (only this body is null, the
      // cookie is untouched), so the next read once the authority is back is the live session again.
      console.warn(JSON.stringify({ event: "session_admit_unavailable" }));
      return noSession(res);
    }
  }
  // S6c: a session the authority ended (error set by the jwt callback) is NO session: null, not an identity
  // shell, so a revoked or replayed cookie learns nothing (no name, no email, no roles).
  if (body && typeof body === "object" && body.error) return noSession(res);
  for (const key of SERVER_ONLY) if (body && typeof body === "object") delete body[key];
  const headers = new Headers(res.headers);
  headers.delete("content-length");
  return new Response(JSON.stringify(body), { status: res.status, headers });
}

export const GET = async (req: NextRequest) => {
  if (!keycloakEnabled()) return privateResponse(notConfigured());
  const res = await handlers.GET(req);
  return privateResponse(
    await (req.nextUrl.pathname.endsWith("/session") ? withoutTokens(res, req) : res),
  );
};
export const POST = async (req: NextRequest) =>
  privateResponse(keycloakEnabled() ? await handlers.POST(req) : notConfigured());
