import type { NextRequest } from "next/server";

import { privateResponse, redirectTo } from "@/lib/auth-browser-policy";
import { terminateSession } from "@/lib/end-session";

/**
 * The browser's session is over (the API answered 401): drop the local cookie, the workspace context, the
 * central-authority session and the Keycloak SSO session, THEN go to login. Doing it here, before the
 * login page, is what stops the stale-cookie loop (a live-looking cookie + a dead API session + a silent
 * SSO would otherwise bounce between /login and the app). A GET (it is a navigation) that only ever ends
 * the caller's own session, so a cross-site GET can at worst sign the user out: it is same-origin-gated.
 */
export async function GET(req: NextRequest) {
  const mine = req.headers.get("sec-fetch-site");
  if (mine && mine !== "same-origin" && mine !== "none") {
    return privateResponse(new Response(null, { status: 403 }));
  }
  const target = await terminateSession(false);
  return privateResponse(redirectTo(new URL(target, req.url)));
}
