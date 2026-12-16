import { cookies } from "next/headers";
import type { NextRequest } from "next/server";

import { providerId, signIn } from "@/auth";
import { privateResponse, redirectTo } from "@/lib/auth-browser-policy";
import { landing, safePortalReturn } from "@/lib/landing";
import { getSession } from "@/lib/session";
import { cookieName } from "@/lib/tenant-workspace";

/** Explicit fresh verification uses the session's issuing client; URL hints never select a portal. */
export async function GET(request: NextRequest): Promise<Response> {
  const site = request.headers.get("sec-fetch-site");
  if (site && site !== "same-origin" && site !== "none")
    return privateResponse(new Response(null, { status: 403 }));
  const session = await getSession();
  const portal = session?.portal;
  if (!session || (portal !== "admin" && portal !== "fde"))
    return privateResponse(redirectTo(new URL("/api/session/end", request.url)));
  const target =
    safePortalReturn(request.nextUrl.searchParams.get("next") ?? "", portal) ??
    landing(portal, session.roles);
  const jar = await cookies();
  jar.delete(cookieName(true));
  jar.delete(cookieName(false));
  const destination = await signIn(
    providerId(portal),
    { redirect: false, redirectTo: target },
    {
      acr_values: request.nextUrl.searchParams.get("acr") === "1" ? "1" : "2",
      max_age: "0",
      prompt: "login",
    },
  );
  return privateResponse(redirectTo(destination));
}
