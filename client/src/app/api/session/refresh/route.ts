import type { NextRequest } from "next/server";

import { auth } from "@/auth";
import { privateResponse, redirectTo } from "@/lib/auth-browser-policy";

/**
 * Refresh the Keycloak tokens (the jwt callback does it and Auth.js writes the new cookie, which a page
 * guard cannot), then return to the page that asked. Only a same-origin path under the protected app is
 * accepted as the return target; anything else goes home. Carries no authority of its own.
 */
const SAFE_TARGET = /^\/(?:admin|projects|registry)(?:[/?][^\\\s]*)?$|^\/$/;

const handler = auth((req) => {
  const to = req.nextUrl.searchParams.get("to") ?? "/";
  const target = SAFE_TARGET.test(to) && !to.startsWith("//") ? to : "/";
  return privateResponse(redirectTo(new URL(target, req.url)));
});

export const GET = (req: NextRequest, ctx: unknown) =>
  (handler as unknown as (r: NextRequest, c: unknown) => Promise<Response>)(req, ctx);
