// Where a user lands, and which callbackUrl values are allowed (E2.5). Pure functions: no I/O.
import { resourceDestination } from "./auth-browser-policy";
import type { Role } from "./roles";

export type Portal = "admin" | "fde";

const PREFIX: Record<Portal, string> = { admin: "/admin", fde: "/projects" };

/** The landing page for a user signing in through `portal`. */
export function landing(portal: Portal, _roles: readonly Role[]): string {
  if (portal === "fde") return "/projects";
  return "/admin/projects"; // every admin, the platform operator too (the Tenants page is gone, #1235)
}

/**
 * `raw` if it is a same-origin relative path inside the portal, else null (the caller falls back
 * to the landing page). Drops absolute and protocol-relative URLs, backslash tricks, and the other
 * portal's paths, so the callback can never redirect off-site (open redirect).
 */
export function safeCallback(raw: string | null | undefined, portal: Portal): string | null {
  // Backslashes, whitespace and control characters (URL parsing silently drops some of them).
  if (!raw || !raw.startsWith("/") || raw.startsWith("//") || /[\\\s\p{Cc}]/u.test(raw)) {
    return null;
  }
  let url: URL;
  try {
    url = new URL(raw, "http://sbam.invalid");
  } catch {
    return null;
  }
  if (url.origin !== "http://sbam.invalid") return null;
  const prefix = PREFIX[portal];
  const inside = url.pathname === prefix || url.pathname.startsWith(`${prefix}/`);
  return inside ? resourceDestination(url.pathname, url.search) : null;
}

/** Preserve a simple workbench view after reauthorization, while discarding OAuth fragments. */
export function safePortalReturn(raw: string, portal: Portal): string | null {
  const next = safeCallback(raw, portal);
  if (!next) return null;
  const fragment = new URL(raw, "http://sbam.invalid").hash;
  return next + (/\/workbench(?:\?|$)/.test(next) && /^#\/[\w/-]+$/.test(fragment) ? fragment : "");
}
