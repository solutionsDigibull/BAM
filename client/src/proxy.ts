// Route guard that runs before rendering (Next 16 proxy, formerly middleware). Route-group layouts are not an
// auth boundary: Next renders the layout and the page in parallel, so a page's payload would still ship
// when its layout redirects or renders Forbidden. The layouts keep their guards as defence in depth.
import { NextResponse, type NextRequest } from "next/server";

import {
  isPrivateResponse,
  isProtectedPage,
  privateResponse,
  resourceDestination,
} from "@/lib/auth-browser-policy";
import { buildCsp, newNonce } from "@/lib/csp";
import { landing } from "@/lib/landing";
import { isAdmin, isFde, isUuid } from "@/lib/roles";
import { getSession } from "@/lib/session";
import { loginUrl } from "@/lib/login-routing";
import { contextHint, cookieName } from "@/lib/tenant-workspace";

// Where the browser uploads to in local development (the API returns the same URL, compose.yaml).
const DEV_UPLOAD_URL = process.env.TUSD_PUBLIC_URL || "http://localhost:1080/files/";

export async function proxy(req: NextRequest) {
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
  // The internal super-admin channel never selects a customer workspace (it has its own, separate path).
  if (session && !session.roles.includes("super-admin") && needsWorkspace(req)) {
    return NextResponse.redirect(new URL("/workspace", req.url));
  }
  if (pathname === "/") {
    // Same landing choice as app/page.tsx, but as a real 307 before the streamed render starts.
    const home = !session
      ? loginUrl()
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
    return NextResponse.rewrite(new URL(`/forbidden/${portal}`, req.url), {
      status: 403,
      request: withNonce(req, nonce, csp),
    });
  }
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
