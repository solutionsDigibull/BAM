// Automatic workspace continuation (M8). An account that authenticated through one workspace's
// Keycloak client but whose verified roles belong to the other is sent here by the Auth.js signIn
// callback; the sign-in is simply started through the right client (Keycloak's SSO session and its
// per-client assurance policy decide whether a further step-up is needed). Starting an OIDC login is
// idempotent and carries no authority: nothing here trusts a request field beyond the two known names.
import type { NextRequest } from "next/server";

import { providerId, signIn } from "@/auth";
import { loginHint } from "@/lib/login-hint";
import { continueTarget, workspaceHint } from "@/lib/login-routing";
import { keycloakEnabled } from "@/lib/session";

export async function GET(req: NextRequest) {
  if (!keycloakEnabled()) return Response.redirect(new URL("/login", req.url), 303);
  const workspace = workspaceHint(req.nextUrl.searchParams.get("workspace"));
  // The account the first leg authenticated, so Keycloak's form arrives with the username filled in (UI only).
  const hint = loginHint(req.nextUrl.searchParams.get("login_hint"));
  await signIn(
    providerId(workspace),
    { redirectTo: continueTarget(workspace) },
    hint ? { login_hint: hint } : undefined,
  );
  return Response.redirect(new URL("/login", req.url), 303); // signIn redirects; this is the net
}
