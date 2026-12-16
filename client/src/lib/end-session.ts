import { cookies } from "next/headers";

import { signOut as authSignOut } from "@/auth";
import { revokeApiSession } from "@/lib/api-logout";
import { loginUrl } from "@/lib/login-routing";
import { DEV_ROLES_COOKIE, keycloakEnabled, logoutHint } from "@/lib/session";
import { cookieName } from "@/lib/tenant-workspace";

const PORTAL_CLIENT = { admin: "sbam-admin", fde: "sbam-fde" } as const;

/**
 * End this browser session EVERYWHERE it lives and return where to send the browser next:
 *  (a) the local httpOnly Auth.js session cookie and the workspace-context cookie,
 *  (b) the central-authority session (sbam-api revokes the admission), everywhere with `everywhere`,
 *  (c) the Keycloak SSO session (RP-initiated end_session), so the next sign-in needs real credentials.
 * Used by sign-out AND by the "session ended" path (an API 401), so a stale cookie can never loop:
 * the local cookie is gone BEFORE the browser reaches the login page.
 */
export async function terminateSession(everywhere: boolean): Promise<string> {
  const jar = await cookies();
  jar.delete(DEV_ROLES_COOKIE);
  jar.delete(cookieName(true)); // the workspace context is bound to this session (both cookie names)
  jar.delete(cookieName(false));
  if (!keycloakEnabled()) return loginUrl();
  let hint: Awaited<ReturnType<typeof logoutHint>> = {};
  try {
    hint = await logoutHint();
  } finally {
    await authSignOut({ redirect: false }); // clear even if decoding fails or the IdP token is missing
  }
  const { portal = "fde", idToken, accessToken } = hint;
  const apiUrl = process.env.SBAM_API_URL ?? "http://localhost:8000";
  await (everywhere
    ? revokeApiSession(accessToken, apiUrl, undefined, true)
    : revokeApiSession(accessToken, apiUrl));
  if (!process.env.KEYCLOAK_ISSUER) return loginUrl();
  const url = new URL(`${process.env.KEYCLOAK_ISSUER}/protocol/openid-connect/logout`);
  const site = (process.env.AUTH_URL ?? "http://localhost:3000").replace(/\/$/, "");
  url.searchParams.set("post_logout_redirect_uri", `${site}/login-${portal}`);
  // id_token_hint ends the SSO session without a prompt; without it Keycloak needs the client id, so the
  // SSO session is ended (after its confirmation) instead of silently staying alive.
  if (idToken) url.searchParams.set("id_token_hint", idToken);
  else url.searchParams.set("client_id", PORTAL_CLIENT[portal]);
  return url.toString();
}
