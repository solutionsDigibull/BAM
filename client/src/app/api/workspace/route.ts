// Tenant workspace selection BFF. The access token and the API-signed workspace context never
// reach browser JS: this handler calls the API with the session's token and stores the context in
// an httpOnly cookie that the API proxy forwards. The browser learns only tenant id, name and roles.
//   GET    list the account's eligible workspaces (BAM's membership rows) + the current selection
//   POST   select one ({tenant_id}); the API validates it server-side and issues the context
//   DELETE leave the selection (also used on sign-out)
import type { NextRequest } from "next/server";

import { auth } from "@/auth";

import { privateResponse } from "@/lib/auth-browser-policy";
import { sameOrigin } from "@/lib/same-origin";
import {
  contextHint,
  cookieName,
  isTenantId,
  workspacePortal,
  type WorkspacePortal,
  type SelectedWorkspace,
  type WorkspaceList,
} from "@/lib/tenant-workspace";

const API_URL = process.env.SBAM_API_URL ?? "http://localhost:8000";
const secure = () => (process.env.AUTH_URL ?? "").startsWith("https://");

const problem = (status: number, title: string) =>
  Response.json(
    { type: "about:blank", title, status },
    { status, headers: { "content-type": "application/problem+json" } },
  );

type Authed = NextRequest & { auth?: { accessToken?: string; portal?: WorkspacePortal } | null };

function cookieHeader(value: string, maxAge: number): string {
  const parts = [
    `${cookieName(secure())}=${value}`,
    "Path=/",
    "HttpOnly",
    "SameSite=Lax",
    `Max-Age=${maxAge}`,
  ];
  if (secure()) parts.push("Secure");
  return parts.join("; ");
}

async function api(path: string, accessToken: string, init?: RequestInit): Promise<Response> {
  return fetch(`${API_URL}/api/v1${path}`, {
    ...init,
    headers: { authorization: `Bearer ${accessToken}`, "content-type": "application/json" },
    cache: "no-store",
    redirect: "manual",
    signal: AbortSignal.timeout(10_000),
  });
}

async function handler(req: Authed): Promise<Response> {
  if (req.method !== "GET" && !sameOrigin(req)) return problem(403, "Forbidden");
  if (req.method === "DELETE") {
    const out = Response.json({ ok: true });
    out.headers.append("set-cookie", cookieHeader("", 0));
    return out;
  }
  const accessToken = req.auth?.accessToken;
  const portal = req.auth?.portal;
  if (typeof accessToken !== "string" || (portal !== "admin" && portal !== "fde"))
    return problem(401, "Unauthorized");
  try {
    if (req.method === "GET") {
      const upstream = await api("/workspaces", accessToken);
      if (upstream.status === 404 && process.env.WORKSPACE_SELECTION === "on")
        return problem(503, "Workspace selection unavailable");
      if (!upstream.ok) return problem(upstream.status, "Workspaces");
      const list = (await upstream.json()) as WorkspaceList;
      const hint = contextHint(req.cookies.get(cookieName(secure()))?.value);
      const live = hint && hint.expires * 1000 > Date.now() ? hint.tenantId : null;
      const current = live && list.workspaces.some((w) => w.tenant_id === live) ? live : null;
      return Response.json({ ...list, current, portal });
    }
    if (req.method === "POST") {
      const body = (await req.json().catch(() => null)) as { tenant_id?: unknown } | null;
      if (!body || !isTenantId(body.tenant_id)) return problem(400, "Bad Request");
      const upstream = await api("/workspaces/select", accessToken, {
        method: "POST",
        body: JSON.stringify({ tenant_id: body.tenant_id }),
      });
      if (!upstream.ok) {
        const out = problem(upstream.status, "Workspace refused");
        const challenge = upstream.headers.get("www-authenticate");
        if (challenge) out.headers.set("www-authenticate", challenge); // step-up is the UI's cue
        return out;
      }
      const chosen = (await upstream.json()) as SelectedWorkspace & {
        context: string;
        expires_in: number;
      };
      const requiredPortal = workspacePortal(chosen.roles, portal);
      if (requiredPortal !== portal) {
        return Response.json(
          { code: "PORTAL_SWITCH_REQUIRED", portal: requiredPortal, tenant_id: chosen.tenant_id },
          { status: 409 },
        );
      }
      const out = Response.json({
        tenant_id: chosen.tenant_id,
        name: chosen.name,
        roles: chosen.roles,
      } satisfies SelectedWorkspace);
      out.headers.append("set-cookie", cookieHeader(chosen.context, chosen.expires_in));
      return out;
    }
  } catch {
    return problem(502, "Bad Gateway");
  }
  return problem(405, "Method Not Allowed");
}

const handle = async (req: NextRequest) =>
  privateResponse(
    await (process.env.AUTH_SECRET && process.env.KEYCLOAK_ISSUER
      ? (auth(handler as never) as unknown as (r: NextRequest) => Promise<Response>)(req)
      : handler(req)),
  );

export { handle as DELETE, handle as GET, handle as POST };
