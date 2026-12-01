export type NavItem = { href: string; label: string };

export const ADMIN_NAV: NavItem[] = [
  { href: "/admin/projects", label: "Projects" },
  { href: "/admin/settings", label: "Settings" }, // System Settings (#1235)
  { href: "/admin/users", label: "Users & Roles" },
  { href: "/admin/activity", label: "Activity" }, // #1253, browser-only
  { href: "/admin/filetypes", label: "File Type" }, // File Type & Standardization (#1252)
  { href: "/admin/observability", label: "Observability" }, // #1244
  { href: "/admin/evals", label: "Evals" }, // #1245
  { href: "/admin/models", label: "Models" }, // Model Switching (#1243)
  { href: "/admin/registry", label: "Registry" },
  { href: "/admin/integrations", label: "Tool Setup" }, // Tool Setup & Integrations (#1242)
  { href: "/admin/srim-defaults", label: "SRIM defaults" },
  { href: "/admin/token-caps", label: "Token caps" },
  { href: "/admin/licenses", label: "Licenses" }, // License & Payments (#1246)
];

// Admin Masters mode (#869): its own sidebar. Projects is the project list, Tenant masters the tenant-level masters.
export const MASTERS_NAV: NavItem[] = [
  { href: "/admin/masters", label: "Projects" },
  { href: "/admin/masters/tenant", label: "Tenant masters" },
];

export const MASTERS_PREFIX = "/admin/masters";

/** The admin portal has two modes, told apart by the path alone. */
export type AdminMode = "admin" | "masters";
export const adminMode = (pathname: string): AdminMode =>
  pathname === MASTERS_PREFIX || pathname.startsWith(`${MASTERS_PREFIX}/`) ? "masters" : "admin";

export const FDE_NAV: NavItem[] = [
  { href: "/projects", label: "My projects" },
  { href: "/registry", label: "Runtime registry" }, // read-only (E3.12)
];

// No "create Workflow" entry anywhere: SBAM generates the Workflow from the approved SOW.
// Documents, SOW, ISATVON and the overview are the workbench's screens (#716); only the knowledge Explorer is its own page.
export const projectNav = (base: string): NavItem[] => [
  { href: `${base}/workbench`, label: "Workbench" },
  { href: `${base}/knowledge`, label: "Knowledge" },
];

/** Longest nav href that prefixes the path, so nested pages keep their parent highlighted. */
export function activeHref(items: NavItem[], pathname: string): string | undefined {
  return items
    .filter((i) => pathname === i.href || pathname.startsWith(`${i.href}/`))
    .sort((a, b) => b.href.length - a.href.length)[0]?.href;
}
