import "server-only";

import { createHash } from "node:crypto";

import { getToken, type JWT } from "next-auth/jwt";
import { cookies, headers } from "next/headers";

import type { Portal } from "./landing";
import { pastMaxLifespan } from "./session-lifetime";
import { parseRoles, type Role } from "./roles";

/** `user`: the email or name to show as signed in (#785); absent for the dev cookie. */
export type Session = { roles: Role[]; user?: string; portal?: Portal };

export const DEV_ROLES_COOKIE = "sbam_dev_roles";

/** Keycloak sign-in (Auth.js) is on when KEYCLOAK_ISSUER and AUTH_SECRET are set. */
export function keycloakEnabled(): boolean {
  return Boolean(process.env.KEYCLOAK_ISSUER && process.env.AUTH_SECRET);
}

/**
 * The dev role picker needs SBAM_DEV_AUTH=1, is never available in a production build, and is off
 * whenever Keycloak is on: its cookie holds roles but no access token, so the API answers 401 to
 * every call and the UI bounced the user back to login. With Keycloak there is one way in.
 */
export function devAuthEnabled(): boolean {
  return (
    process.env.SBAM_DEV_AUTH === "1" && process.env.NODE_ENV !== "production" && !keycloakEnabled()
  );
}

/**
 * The decoded Auth.js JWT, without running any callback. Rendering and the route guard only need
 * the roles; refreshing here would reuse a rotated refresh token, because these contexts can't
 * write the new cookie. The refresh happens in /api/proxy, which can (E2.5).
 */
export async function sessionToken(): Promise<JWT | null> {
  if (!keycloakEnabled()) return null;
  return getToken({
    req: { headers: await headers() },
    secret: process.env.AUTH_SECRET,
    secureCookie: process.env.AUTH_URL?.startsWith("https:") ?? false,
  });
}

/** A usable Auth.js session: no refresh error and a bounded, non-future sign-in time. */
function liveToken(token: JWT | null): token is JWT {
  if (!token || token.error) return false;
  const signedInAt = token.signedInAt;
  const now = Math.floor(Date.now() / 1000);
  return (
    typeof signedInAt === "number" &&
    Number.isFinite(signedInAt) &&
    signedInAt <= now &&
    !pastMaxLifespan(signedInAt, now)
  );
}

/**
 * True when the server manages this session (a Keycloak/Auth.js token), so the API can report its
 * expiry. A dev-cookie session has no token and no server-side expiry to poll.
 */
export async function serverManagedSession(): Promise<boolean> {
  return liveToken(await sessionToken());
}

/** Read once for the root layout: freshness polling and an opaque owner for local draft recovery. */
export async function browserSessionBoundary(tenantId: string | null): Promise<{
  managed: boolean;
  draftScope: string | null;
}> {
  const token = await sessionToken();
  const managed = liveToken(token);
  let identity: unknown[] | null = null;
  if (
    managed &&
    typeof token.sub === "string" &&
    token.sub &&
    (token.portal === "admin" || token.portal === "fde")
  ) {
    identity = [process.env.KEYCLOAK_ISSUER, token.portal, token.sub, tenantId];
  } else if (devAuthEnabled()) {
    const roles = parseRoles((await cookies()).get(DEV_ROLES_COOKIE)?.value ?? "");
    if (roles.length) identity = ["development-only", [...roles].sort(), tenantId];
  }
  return {
    managed,
    draftScope: identity
      ? createHash("sha256").update(JSON.stringify(identity)).digest("hex")
      : null,
  };
}

// Keep this signature: the (admin)/(fde) layout guards call it. The Keycloak session when Keycloak is
// configured; the dev cookie only for local work without Keycloak.
export async function getSession(): Promise<Session | null> {
  // Read the request first so guarded routes are always rendered per request, never prerendered.
  const jar = await cookies();
  const token = await sessionToken();
  if (liveToken(token)) {
    const roles = parseRoles(((token.roles as string[] | undefined) ?? []).join(","));
    const user = (token.email ?? token.name ?? undefined) as string | undefined;
    const portal = token.portal === "admin" || token.portal === "fde" ? token.portal : undefined;
    if (roles.length) return { roles, user, ...(portal ? { portal } : {}) };
  }
  if (!devAuthEnabled()) return null;
  const roles = parseRoles(jar.get(DEV_ROLES_COOKIE)?.value ?? "");
  return roles.length > 0 ? { roles } : null;
}

/** Portal and id token of the Keycloak session, for RP-initiated logout. */
export async function logoutHint(): Promise<{
  portal?: Portal;
  idToken?: string;
  accessToken?: string;
}> {
  const token = await sessionToken();
  return {
    portal: token?.portal as Portal | undefined,
    idToken: token?.idToken as string | undefined,
    accessToken: token?.error ? undefined : (token?.accessToken as string | undefined),
  };
}
