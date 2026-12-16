// Route guard that runs before rendering (Next 16 proxy, formerly middleware). Route-group layouts are not an
// auth boundary: Next renders the layout and the page in parallel, so a page's payload would still ship
// when its layout redirects or renders Forbidden. The layouts keep their guards as defence in depth.
import { NextResponse, type NextRequest } from "next/server";

import { canonicalRedirect } from "@/lib/canonical-origin";

import {
  isPrivateResponse,
  isProtectedPage,
  privateResponse,
  resourceDestination,
} from "@/lib/auth-browser-policy";
import { buildCsp, newNonce } from "@/lib/csp";
import { landing } from "@/lib/landing";
import { isAdmin, isFde, isUuid } from "@/lib/roles";
import { admit } from "@/lib/admit";
import { getSession, sessionToken } from "@/lib/session";
import { needsRefresh, type KeycloakTokens } from "@/lib/token-refresh";
import { loginUrl } from "@/lib/login-routing";
import { contextHint, cookieName } from "@/lib/tenant-workspace";

// Where the browser uploads to in local development (the API returns the same URL, compose.yaml).
const DEV_UPLOAD_URL = process.env.TUSD_PUBLIC_URL || "http://localhost:1080/files/";

export async function proxy(req: NextRequest) {
  const canonical = canonicalRedirect(
    process.env.AUTH_URL,
    `${req.nextUrl.protocol}//${req.headers.get("host") ?? req.nextUrl.host}${req.nextUrl.pathname}${req.nextUrl.search}`,
    req.method,
  );
  if (canonical) return NextResponse.redirect(canonical, 307);
  const nonce = newNonce();
  const csp = buildCsp(nonce, process.env.NODE_ENV === "development", DEV_UPLOAD_URL);
  const res = await route(req, nonce, csp);
  res.headers.set("Content-Security-Policy", csp);
  return isPrivateResponse(req.nextUrl.pathname) ? privateResponse(res) : res;
}

/**
 * Workspace selection is on when the deployment sets WORKSPACE_SELECTION=on (together with the API's
 * context key). Then a signed-in user without a live, server-issued workspace context is sent to the
 * picker; the cookie is only a UI hint here, the API verifies it on every request.
 */
function needsWorkspace(req: NextRequest): boolean {
  if (process.env.WORKSPACE_SELECTION !== "on") return false;
  const secure = (process.env.AUTH_URL ?? "").startsWith("https://");
  const hint = contextHint(req.cookies.get(cookieName(secure))?.value);
  return !hint || hint.expires * 1000 <= Date.now();
}

async function route(req: NextRequest, nonce: string, csp: string) {
  const { pathname } = req.nextUrl;
  if (!isProtectedPage(pathname)) return passThrough(req, nonce, csp);
  const portal = pathname.startsWith("/admin") ? "admin" : "fde";
  const session = await getSession();
  if (session && process.env.KEYCLOAK_ISSUER && process.env.AUTH_SECRET) {
    if (!session.portal) return endSessionRedirect(req);
    if (pathname !== "/" && session.portal !== portal) {
      if (!(portal === "admin" ? isAdmin : isFde)(session.roles))
        return forbiddenResponse(portal, nonce);
      return forbiddenResponse(
        portal,
        nonce,
        loginUrl({
          workspace: portal,
          callbackUrl: resourceDestination(pathname, req.nextUrl.search),
        }),
      );
    }
  }
  // The internal super-admin channel never selects a customer workspace (it has its own, separate path).
  if (session && !session.roles.includes("super-admin") && needsWorkspace(req)) {
    const target = new URL("/workspace", req.url);
    if (pathname !== "/")
      target.searchParams.set("next", resourceDestination(pathname, req.nextUrl.search));
    return NextResponse.redirect(target);
  }
  if (pathname === "/") {
    // Same landing choice as app/page.tsx, but as a real 307 before the streamed render starts.
    const home = !session
      ? loginUrl()
      : session.portal
        ? landing(session.portal, session.roles)
        : isAdmin(session.roles)
          ? landing("admin", session.roles)
          : landing("fde", session.roles);
    return NextResponse.redirect(new URL(home, req.url));
  }
  if (!session) {
    // Back to where the user was going after sign-in; actions.ts re-checks it (safeCallback).
    // Neutral login (M8); the workspace is only the first Keycloak client to try.
    return NextResponse.redirect(
      new URL(
        loginUrl({
          workspace: portal,
          callbackUrl: resourceDestination(pathname, req.nextUrl.search),
        }),
        req.url,
      ),
    );
  }
  if (!(portal === "admin" ? isAdmin : isFde)(session.roles)) {
    return forbiddenResponse(portal, nonce);
  }
  const refused = await serverAdmit(req);
  if (refused) return refused;
  // /projects/<projectId>/workflows/<workflowId>/...: ids are checked before any data fetch.
  const [, root, projectId, , workflowId] = pathname.split("/");
  if (
    root === "projects" &&
    [projectId, workflowId].some((id) => id !== undefined && !isUuid(id))
  ) {
    return NextResponse.rewrite(new URL("/not-found", req.url), {
      status: 404,
      request: withNonce(req, nonce, csp),
    });
  }
  return passThrough(req, nonce, csp);
}

/**
 * #3/#4: the shell renders only after the CENTRAL AUTHORITY admits this session (sbam-api re-admits on every
 * request); the local cookie alone is a token carrier, never proof. A stale access token is refreshed first
 * (a route handler can write the cookie; this guard cannot). 401 = session over: end it server-side (cookie +
 * authority + Keycloak SSO) before login. An unreachable API fails closed with a fixed 503, never the shell.
 */
async function serverAdmit(req: NextRequest): Promise<NextResponse | null> {
  if (!(process.env.KEYCLOAK_ISSUER && process.env.AUTH_SECRET)) return null; // no Keycloak: dev cookie only
  const token = await sessionToken();
  const accessToken = token?.accessToken;
  if (typeof accessToken !== "string") return null; // the dev cookie path has no token to admit
  const now = Math.floor(Date.now() / 1000);
  if (needsRefresh(token as unknown as KeycloakTokens, now)) {
    if (req.nextUrl.searchParams.get("_r") === "1") return endSessionRedirect(req); // refresh did not help
    const back = new URL(req.nextUrl.pathname + req.nextUrl.search, req.url);
    back.searchParams.set("_r", "1");
    const refresh = new URL("/api/session/refresh", req.url);
    refresh.searchParams.set("to", back.pathname + back.search);
    return NextResponse.redirect(refresh);
  }
  const secure = (process.env.AUTH_URL ?? "").startsWith("https://");
  const result = await admit(
    {
      accessToken,
      appLease: token?.appLease,
      context: req.cookies.get(cookieName(secure))?.value,
    },
    process.env.SBAM_API_URL ?? "http://localhost:8000",
  );
  if (result === "ok") return null;
  if (result === "revoked") return endSessionRedirect(req);
  return new NextResponse("Service temporarily unavailable.", {
    status: 503,
    headers: { "content-type": "text/plain; charset=utf-8", "retry-after": "5" },
  });
}

function endSessionRedirect(req: NextRequest): NextResponse {
  return NextResponse.redirect(new URL("/api/session/end", req.url));
}

/**
 * The wrong-portal answer: a REAL HTTP 403 with fixed text and no data. A rewrite to a page cannot
 * carry its status (the app streams its pages inside a Suspense, so the 200 is already sent), and
 * `forbidden()` has the same problem, so the proxy answers itself. Nothing of the requested page is
 * rendered or fetched; only these constant strings are sent.
 */
function forbiddenResponse(
  portal: "admin" | "fde",
  nonce: string,
  signInUrl?: string,
): NextResponse {
  const admin = portal === "admin";
  const need = admin ? "sbam-admin" : "sbam-fde";
  const home = (signInUrl ?? (admin ? "/projects" : "/admin/projects")).replace(/&/g, "&amp;");
  const heading = signInUrl ? `Sign in to the ${admin ? "Admin" : "FDE"} portal` : "Forbidden";
  const explanation = signInUrl
    ? "This page needs a sign-in through its own portal. Continue with that portal to use its APIs."
    : `The ${admin ? "Admin" : "FDE"} portal needs the ${need} role.`;
  const link = signInUrl ? "Continue to sign-in" : `Go to the ${admin ? "FDE" : "Admin"} portal`;
  const body = `<!doctype html><html lang="en"><head><meta charset="utf-8"><title>Forbidden · SBAM</title>
<meta name="viewport" content="width=device-width,initial-scale=1"><style nonce="${nonce}">
body{font:16px system-ui,sans-serif;margin:0;display:grid;place-items:center;min-height:100vh;color:#1f2937}
main{max-width:28rem;padding:2rem;text-align:center}h1{font-size:1.4rem;margin:0 0 .5rem}
a{display:inline-block;margin-top:1rem;padding:.5rem 1rem;background:#4f46e5;color:#fff;border-radius:8px;text-decoration:none}
</style></head><body><main><h1>${heading}</h1>
<p>${explanation}</p>
<a href="${home}">${link}</a></main></body></html>`;
  return new NextResponse(body, {
    status: 403,
    headers: { "content-type": "text/html; charset=utf-8" },
  });
}

/** Next reads the nonce from the request's CSP header while rendering and stamps its own scripts. */
function withNonce(req: NextRequest, nonce: string, csp: string) {
  const headers = new Headers(req.headers);
  headers.set("x-nonce", nonce);
  headers.set("Content-Security-Policy", csp);
  return { headers };
}

function passThrough(req: NextRequest, nonce: string, csp: string) {
  return NextResponse.next({ request: withNonce(req, nonce, csp) });
}

// Every page (the CSP header goes on all of them); the auth checks above only act on the portal paths.
export const config = {
  matcher: [
    {
      source: "/((?!api|_next/static|_next/image|favicon.ico).*)",
    },
  ],
};
