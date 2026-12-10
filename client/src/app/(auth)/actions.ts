"use server";

import { cookies } from "next/headers";
import { notFound, redirect } from "next/navigation";

import { providerId, signIn, type Portal } from "@/auth";
import { terminateSession } from "@/lib/end-session";
import { landing, safeCallback } from "@/lib/landing";
import { loginUrl } from "@/lib/login-routing";
import { MAX_LOGIN_HINT, loginHint } from "@/lib/login-hint";
import { isAdmin, parseRoles } from "@/lib/roles";
import { DEV_ROLES_COOKIE, devAuthEnabled, keycloakEnabled } from "@/lib/session";

export async function devSignIn(formData: FormData) {
  if (!devAuthEnabled()) notFound();
  const roles = parseRoles(String(formData.get("roles") ?? ""));
  (await cookies()).set(DEV_ROLES_COOKIE, roles.join(","), {
    httpOnly: true,
    sameSite: "lax",
    path: "/",
  });
  // Straight to the landing page: a server-action redirect to "/" is not re-routed by src/proxy.ts.
  if (roles.length === 0) redirect(loginUrl());
  redirect(isAdmin(roles) ? landing("admin", roles) : landing("fde", roles));
}

export async function keycloakSignIn(formData: FormData) {
  if (!keycloakEnabled()) notFound();
  const portal: Portal = formData.get("portal") === "admin" ? "admin" : "fde";
  // Only a same-origin path inside this portal survives (open-redirect guard, E2.5-T05). Otherwise
  // the admin portal goes through "/" (src/proxy.ts sends it to projects) and the FDE
  // portal straight to its projects.
  const callback = safeCallback(String(formData.get("callbackUrl") ?? ""), portal);
  // A username or email typed on the login card travels to Keycloak as a hint, so its form arrives filled in. It is
  // checked here too and is never logged or stored. An empty one never reaches Keycloak (#1109): the card checks it,
  // and this catches a form sent without JavaScript, back to the same portal with the same message.
  const raw = formData.get("username");
  // Over the cap (#1158): a request that bypassed the field's maxlength goes back too, never to Keycloak.
  const refused =
    typeof raw !== "string" || !raw.trim()
      ? "UsernameRequired"
      : raw.trim().length > MAX_LOGIN_HINT
        ? "UsernameTooLong"
        : undefined;
  if (refused) {
    redirect(loginUrl({ workspace: portal, callbackUrl: callback, error: refused }));
  }
  const hint = loginHint(raw);
  // The login card is an explicit sign-in, so Keycloak always asks for the credentials (OIDC prompt=login, #1471,
  // DIG-16/DIG-17): a Keycloak SSO session that a failed sign-out left alive never signs the browser back in with
  // only a username, as whoever was signed in before. The hint pre-fills the typed username. The portal switch
  // below stays silent: it re-authorises a user who is already signed in.
  // Keycloak down: Auth.js redirects to pages.error (the login card) with error=Configuration.
  await signIn(
    providerId(portal),
    { redirectTo: callback ?? (portal === "admin" ? "/" : landing("fde", [])) },
    hint ? { login_hint: hint, prompt: "login" } : { prompt: "login" },
  );
}

/** The other portal's landing page (the portal switch in the header, #927). */
const switchTarget = (portal: Portal): string =>
  portal === "admin" ? "/admin/projects" : landing("fde", []);

/**
 * Switch portals (#927). The API only accepts a portal's own client token (`core/auth.py` checks `azp`, #917), and
 * the session holds the token of the portal the user signed in through. So with Keycloak the switch signs in again
 * through the other portal's provider: the Keycloak SSO session makes it silent, and the session then carries that
 * portal's token. Dev sign-in has no tokens, so it just navigates.
 */
export async function switchPortal(formData: FormData) {
  const portal: Portal = formData.get("portal") === "admin" ? "admin" : "fde";
  if (!keycloakEnabled()) redirect(switchTarget(portal));
  await signIn(providerId(portal), { redirectTo: switchTarget(portal) });
}

/** End this session and, with `everywhere`, every other session of the account (M6). */
async function endSession(everywhere: boolean): Promise<never> {
  redirect(await terminateSession(everywhere));
}

export async function signOut() {
  return endSession(false);
}

/** Sign out here AND on every other device: the API ends all of the account's sessions. */
export async function signOutEverywhere() {
  return endSession(true);
}
