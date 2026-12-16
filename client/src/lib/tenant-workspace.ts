// Tenant workspace selection (one account, several tenants). Pure helpers: no I/O.
//
// Keycloak proves WHO the account is; BAM's API decides which tenant workspaces it may enter. The
// server-signed context the API issues for a selection lives ONLY in an httpOnly cookie: browser
// JavaScript never reads it. The UI keeps just the tenant id it believes it is in and sends it as
// `x-bam-workspace-id`, so a stale page (the user switched in another tab) is refused with 409
// instead of being silently re-pointed at another tenant.

export const CONTEXT_HEADER = "x-bam-workspace";
export const EXPECTED_HEADER = "x-bam-workspace-id";

/** `__Host-` needs Secure + Path=/, which plain-http local development cannot satisfy. */
export function cookieName(secure: boolean): string {
  return secure ? "__Host-bam-ws" : "bam-ws";
}

export type WorkspaceOption = { tenant_id: string; name: string; roles: string[] };
export type WorkspaceList = { decision: "deny" | "auto" | "pick"; workspaces: WorkspaceOption[] };
export type SelectedWorkspace = { tenant_id: string; name: string; roles: string[] };

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
export const isTenantId = (value: unknown): value is string =>
  typeof value === "string" && UUID.test(value);

/**
 * The tenant a context cookie NAMES, for UI hints only (never authorization: the API verifies the
 * signature and the membership on every request). null for anything that is not a well-formed
 * context, so a mangled cookie simply means "no selection".
 */
export function contextHint(
  cookie: string | undefined,
): { tenantId: string; expires: number } | null {
  if (!cookie || cookie.length > 768 || cookie.split(".").length !== 2) return null;
  try {
    const raw = (cookie.split(".")[0] ?? "").replace(/-/g, "+").replace(/_/g, "/");
    const body: unknown = JSON.parse(atob(raw + "=".repeat((4 - (raw.length % 4)) % 4)));
    if (typeof body !== "object" || body === null) return null;
    const { tid, exp } = body as { tid?: unknown; exp?: unknown };
    if (!isTenantId(tid) || typeof exp !== "number") return null;
    return { tenantId: tid.toLowerCase(), expires: exp };
  } catch {
    return null;
  }
}

/** The tenant a LIVE (unexpired) context cookie names, else null. A UI hint only (see `contextHint`). */
export function liveContextTenant(
  cookie: string | undefined,
  nowMs: number = Date.now(),
): string | null {
  const hint = contextHint(cookie);
  return hint && hint.expires * 1000 > nowMs ? hint.tenantId : null;
}

/** Where to go after a selection: the portal landing for the roles usable in that workspace. */
export type WorkspacePortal = "admin" | "fde";

export function workspacePortal(
  roles: readonly string[],
  current?: WorkspacePortal,
): WorkspacePortal {
  if (current && roles.includes(current === "admin" ? "sbam-admin" : "sbam-fde")) return current;
  return roles.includes("sbam-admin") || roles.includes("super-admin") ? "admin" : "fde";
}

export function workspaceLanding(roles: readonly string[], current?: WorkspacePortal): string {
  return workspacePortal(roles, current) === "admin" ? "/admin/projects" : "/projects";
}

/** Browser state that holds tenant-derived data and is not already scoped to a tenant. */
export const TENANT_SCOPED_STORAGE_KEYS = ["sbam-admin-search-history-v1"] as const;

/**
 * Drop tenant-derived browser state. Called on every workspace switch and on sign-out so one
 * workspace's search history never shows in another. (The activity log is already keyed by
 * `<tenant>:<user>`; the in-memory query cache dies with the full navigation that follows.)
 */
export function clearTenantScopedBrowserState(
  storage: Pick<Storage, "removeItem"> | undefined,
): void {
  if (!storage) return;
  for (const key of TENANT_SCOPED_STORAGE_KEYS) {
    try {
      storage.removeItem(key);
    } catch {
      /* storage blocked: nothing to clear */
    }
  }
}
