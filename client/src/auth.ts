// Auth.js with Keycloak (E2.5 #51, from spike #31). Off unless KEYCLOAK_ISSUER and AUTH_SECRET are set.
// One provider per portal, each bound to its own public Keycloak client (PKCE S256 + state + nonce).
// Tokens live only in the encrypted httpOnly JWT cookie and on the server-side session object;
// /api/auth/session strips them (app/api/auth/[...nextauth]/route.ts), so no token reaches browser JS.
import NextAuth, { customFetch } from "next-auth";
import Keycloak from "next-auth/providers/keycloak";

import { admit } from "@/lib/admit";
import { assertSecureWhenDeployed, secureCookies } from "@/lib/cookie-policy";
import { fetchAppLease } from "@/lib/app-lease";
import { landing, type Portal } from "@/lib/landing";
import { loginUrl } from "@/lib/login-routing";
import { PORTAL_SCOPE } from "@/lib/oidc-scope";
import { isAdmin, isFde, parseRoles, type Role } from "@/lib/roles";
import { pastMaxLifespan, SSO_IDLE_SECONDS } from "@/lib/session-lifetime";
import { cookieName } from "@/lib/tenant-workspace";
import { needsRefresh, refreshShared, type KeycloakTokens } from "@/lib/token-refresh";

export type { Portal };

const PORTAL_CLIENT: Record<Portal, string> = { admin: "sbam-admin", fde: "sbam-fde" };
const CAN_ENTER: Record<Portal, (roles: readonly Role[]) => boolean> = {
  admin: isAdmin,
  fde: isFde,
};

export const providerId = (portal: Portal) => `keycloak-${portal}`;
const portalOf = (provider: string | undefined): Portal | undefined =>
  provider === "keycloak-admin" ? "admin" : provider === "keycloak-fde" ? "fde" : undefined;

// The issuer is the browser-facing URL (it must match the tokens' `iss`). Inside Compose the server
// reaches Keycloak at another origin, so server-side requests to the issuer's origin are rewritten.
const ISSUER = process.env.KEYCLOAK_ISSUER ?? "";
const INTERNAL = process.env.KEYCLOAK_INTERNAL_URL;

export function internalUrl(url: string): string {
  if (!INTERNAL || !ISSUER) return url;
  const issuerOrigin = new URL(ISSUER).origin;
  return url.startsWith(issuerOrigin)
    ? INTERNAL.replace(/\/$/, "") + url.slice(issuerOrigin.length)
    : url;
}

const keycloakFetch: typeof fetch = (input, init) =>
  fetch(internalUrl(input instanceof Request ? input.url : input.toString()), init);

// Payload of a token just received from Keycloak's token endpoint; sbam-api verifies it again.
function rolesOf(accessToken: string | undefined): Role[] {
  if (!accessToken) return [];
  const payload = JSON.parse(Buffer.from(accessToken.split(".")[1] ?? "", "base64url").toString());
  return parseRoles((payload?.realm_access?.roles ?? []).join(","));
}

const API_URL = process.env.SBAM_API_URL ?? "http://localhost:8000";

const tokenEndpoint = () => internalUrl(`${ISSUER}/protocol/openid-connect/token`);

// AUTH-SEL-2 #1: the server-owned lease of THIS session, fetched server-to-server once per login (a new
// sign-in builds a fresh token without it) and kept only in the encrypted cookie. Missing = the API
// refuses joined commands for this session; it is retried on the next token pass.
async function withAppLease<T extends object>(token: T): Promise<T> {
  const t = token as { accessToken?: unknown; appLease?: unknown; error?: unknown };
  if (t.appLease || t.error || typeof t.accessToken !== "string") return token;
  let context: string | undefined;
  try {
    const { cookies } = await import("next/headers");
    const jar = await cookies();
    context = (jar.get(cookieName(true)) ?? jar.get(cookieName(false)))?.value;
  } catch {
    context = undefined; // outside a request scope
  }
  const appLease = await fetchAppLease(API_URL, t.accessToken, fetch, context);
  return appLease ? { ...token, appLease } : token;
}

// S6c: Auth.js alone would keep a cookie "live" (and keep renewing it) after the CENTRAL session was revoked
// (logout-all, epoch bump, admission revoked). Every session read asks the authority (cached a few seconds);
// "revoked" drops the Auth.js session exactly like a failed refresh. An unreachable API is not a revoke.
async function withAdmit<T extends object>(token: T): Promise<T> {
  const t = token as { accessToken?: unknown; appLease?: unknown; error?: unknown };
  if (t.error || typeof t.accessToken !== "string") return token;
  let context: string | undefined;
  try {
    const { cookies } = await import("next/headers");
    const jar = await cookies();
    context = (jar.get(cookieName(true)) ?? jar.get(cookieName(false)))?.value;
  } catch {
    context = undefined; // outside a request scope
  }
  const result = await admit(
    { accessToken: t.accessToken, appLease: t.appLease, context },
    API_URL,
  );
  return result === "revoked"
    ? { ...token, accessToken: undefined, refreshToken: undefined, error: "RefreshFailed" }
    : token;
}

assertSecureWhenDeployed(process.env);

export const { handlers, auth, signIn, signOut } = NextAuth({
  useSecureCookies: secureCookies(process.env.AUTH_URL), // explicit: session, csrf and callback cookies
  providers: (["admin", "fde"] as const).map((portal) =>
    Keycloak({
      id: providerId(portal),
      name: `Keycloak (${PORTAL_CLIENT[portal]})`,
      issuer: ISSUER,
      clientId: PORTAL_CLIENT[portal],
      clientSecret: "", // public client
      client: { token_endpoint_auth_method: "none" },
      checks: ["pkce", "state", "nonce"],
      // DIG-8: no `organization` scope (see lib/oidc-scope.ts): the workspace picker is the only tenant picker.
      ...(PORTAL_SCOPE[portal]
        ? { authorization: { params: { scope: PORTAL_SCOPE[portal] } } }
        : {}),
      [customFetch]: keycloakFetch,
    }),
  ),
  pages: { signIn: "/login", error: "/login" },
  // #795: idle as long as Keycloak's SSO session (lib/session-lifetime.ts), not Auth.js's 30 days.
  session: { strategy: "jwt", maxAge: SSO_IDLE_SECONDS },
  callbacks: {
    // Wrong portal and no SBAM role are refused at sign-in: no session is created.
    signIn({ account }) {
      const portal = portalOf(account?.provider);
      if (!portal) return false;
      const roles = rolesOf(account?.access_token);
      if (roles.length === 0) return loginUrl({ workspace: portal, error: "NoRole" });
      if (CAN_ENTER[portal](roles)) return true;
      // The sign-in mode is chosen on the login card and is only an authentication context, never a privilege:
      // an account the verified roles do not authorise for THIS workspace is refused here. It is not continued
      // into the other workspace (no second Keycloak page, no cross-workspace routing); the user picks the
      // other mode on the card if their account belongs there.
      // #1565: unreachable under the current role model. rolesOf()/parseRoles() filters
      // realm_access.roles down to ROLES ({super-admin, sbam-admin, sbam-fde}) before this point,
      // so a zero-role account and an account with only unrecognized/4th roles both already return
      // via the roles.length === 0 check above (NoRole), never reaching here with neither
      // CAN_ENTER[portal] nor CAN_ENTER[other] true. Keep this branch: it starts firing the moment a
      // new role is added to ROLES without being added to both CAN_ENTER predicates.
      return loginUrl({ workspace: portal, error: "WrongPortal" });
    },
    async jwt({ token, account }) {
      if (account) {
        const portal = portalOf(account.provider);
        return {
          ...token,
          portal,
          roles: rolesOf(account.access_token),
          accessToken: account.access_token,
          refreshToken: account.refresh_token,
          idToken: account.id_token,
          expiresAt: account.expires_at,
          signedInAt: Math.floor(Date.now() / 1000),
          error: undefined,
        };
      }
      const now = Math.floor(Date.now() / 1000);
      const signedInAt = token.signedInAt;
      if (
        typeof signedInAt !== "number" ||
        !Number.isFinite(signedInAt) ||
        signedInAt > now ||
        pastMaxLifespan(signedInAt, now)
      ) {
        // Keycloak's SSO max lifespan is over: end the session as a failed refresh does.
        return {
          ...token,
          accessToken: undefined,
          refreshToken: undefined,
          error: "RefreshFailed",
        };
      }
      if (!needsRefresh(token as KeycloakTokens, now)) return withAdmit(await withAppLease(token));
      const portal = (token.portal as Portal | undefined) ?? "fde";
      const next = await refreshShared(
        token as KeycloakTokens,
        PORTAL_CLIENT[portal],
        now,
        (body) => fetch(tokenEndpoint(), { method: "POST", body }),
      );
      // Roles can change in Keycloak; they take effect at the next refresh (<= 300 s).
      return next.error
        ? next
        : withAdmit(await withAppLease({ ...next, roles: rolesOf(next.accessToken) }));
    },
    session({ session, token }) {
      return {
        ...session,
        portal: token.portal as Portal,
        roles: (token.error ? [] : (token.roles ?? [])) as Role[],
        error: token.error as KeycloakTokens["error"],
        // Server-side only: stripped from /api/auth/session before it reaches the browser.
        accessToken: token.error ? undefined : (token.accessToken as string | undefined),
        idToken: token.idToken as string | undefined,
        appLease: token.error ? undefined : (token.appLease as string | undefined),
      };
    },
  },
});

/** Where this user should land after signing in through `portal`. */
export const landingFor = (portal: Portal, roles: readonly Role[]) => landing(portal, roles);

declare module "next-auth" {
  interface Session {
    portal?: Portal;
    roles?: Role[];
    error?: KeycloakTokens["error"];
    accessToken?: string;
    idToken?: string;
    appLease?: string;
  }
}
