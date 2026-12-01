// User Management in the UI team's grid (#1237): the wireframe's columns and field guide, how a BAM user is shown in
// them, and the pending role/status edits the save dialog lists and applies. Pure: no I/O.
import type { TenantUser, UserPatch } from "@/contracts";

import { day, stamp, type Change } from "@/components/admin-sheet";

import { LAST_ADMIN_MESSAGE, SELF_DEACTIVATE_MESSAGE, isActiveAdmin, userLabel } from "./user-api";

export const SECTION = "User Management";
export const NOUN = "users";
export const SUMMARY = "Who can sign in and what they can touch.";

export type ColumnKey = "id" | "name" | "email" | "role" | "workspace" | "last" | "status";
export type Column = { key: ColumnKey; header: string; description: string };

// The wireframe's columns (Model access and Token usage are not in BAM: models are chosen per task, tokens counted per
// project, #1237). Role and Status are edited in the grid; the rest come from Keycloak and the invite.
export const COLUMNS: Column[] = [
  { key: "id", header: "User ID", description: "Unique identifier for the user." },
  { key: "name", header: "Name", description: "Full name of the user." },
  { key: "email", header: "Email", description: "Work email used to sign in." },
  { key: "role", header: "Role", description: "Workspace role, such as Admin or FDE." },
  { key: "workspace", header: "Workspace", description: "Workspace or team the user belongs to." },
  { key: "last", header: "Last active", description: "When the user last signed in." },
  { key: "status", header: "Status", description: "Whether the user can sign in." },
];
export const HEADERS = COLUMNS.map((c) => c.header);

export const ROLE_OPTIONS = ["Admin", "FDE", "Admin, FDE"] as const;
const ROLE_OF: Record<string, string> = { "sbam-admin": "Admin", "sbam-fde": "FDE" };

export const roleText = (roles: string[]) =>
  ["sbam-admin", "sbam-fde"]
    .filter((r) => roles.includes(r))
    .map((r) => ROLE_OF[r])
    .join(", ") || "-";

export type Role = NonNullable<UserPatch["roles"]>[number];

export function rolesOf(text: string): Role[] {
  const parts = text.split(",").map((p) => p.trim().toLowerCase());
  const roles: Role[] = [];
  if (parts.includes("admin")) roles.push("sbam-admin");
  if (parts.includes("fde")) roles.push("sbam-fde");
  return roles;
}

export const STATUS_TEXT = {
  ACTIVE: "Active",
  INVITED: "Invited",
  DEACTIVATED: "Deactivated",
} as const;

/** The Status values a user can be given in the grid: deactivate, or bring a deactivated user back. */
export function statusOptions(u: TenantUser): string[] {
  if (u.status === "DEACTIVATED") return ["Deactivated", "Active"];
  return [STATUS_TEXT[u.status], "Deactivated"];
}

export const shortId = (id: string) => `USR-${id.replace(/-/g, "").slice(-6).toUpperCase()}`;
export const lastActive = (u: TenantUser) => (u.last_login_at ? day(u.last_login_at) : "Never");

/** A pending edit: the roles and/or the active flag to send. */
export type Edit = { roles?: Role[]; active?: boolean };

/** The user as shown, with its pending edit applied. */
export function shown(u: TenantUser, edit?: Edit): { role: string; status: string } {
  const role = roleText(edit?.roles ?? u.portal_roles);
  const status =
    edit?.active === undefined
      ? STATUS_TEXT[u.status]
      : edit.active
        ? u.status === "DEACTIVATED"
          ? "Active"
          : STATUS_TEXT[u.status]
        : "Deactivated";
  return { role, status };
}

/** One grid row: the cell text per column (also what the search reads). */
export function cells(u: TenantUser, workspace: string, edit?: Edit): Record<ColumnKey, string> {
  const s = shown(u, edit);
  return {
    id: shortId(u.id),
    name: u.display_name ?? "",
    email: u.email ?? "",
    role: s.role,
    workspace,
    last: lastActive(u),
    status: s.status,
  };
}

/** Why this edit is refused before it is sent (null: allowed). Mirrors the API's own checks. */
export function refusal(
  u: TenantUser,
  edit: Edit,
  ctx: { myId?: string; soleAdmin: boolean },
): string | null {
  const dropsAdmin =
    (edit.active === false && isActiveAdmin(u)) ||
    (edit.roles !== undefined && isActiveAdmin(u) && !edit.roles.includes("sbam-admin"));
  if (edit.roles !== undefined && edit.roles.length === 0) return "Pick at least one role.";
  if (edit.active === false && u.id === ctx.myId) return SELF_DEACTIVATE_MESSAGE;
  if (dropsAdmin && u.id === ctx.myId && edit.roles !== undefined)
    return "You can't remove your own admin role.";
  if (dropsAdmin && ctx.soleAdmin) return `${LAST_ADMIN_MESSAGE}.`;
  return null;
}

/** The PATCH body for an edit: only what changed against the stored user. */
export function patchOf(u: TenantUser, edit: Edit): UserPatch | null {
  const body: UserPatch = {};
  if (edit.roles !== undefined && roleText(edit.roles) !== roleText(u.portal_roles))
    body.roles = edit.roles;
  if (edit.active !== undefined && edit.active !== (u.status !== "DEACTIVATED"))
    body.active = edit.active;
  return body.roles === undefined && body.active === undefined ? null : body;
}

/** What "Apply N changes" lists: each changed cell, old → new. */
export function changes(
  users: TenantUser[],
  edits: Map<string, Edit>,
  workspace: string,
): Change[] {
  const out: Change[] = [];
  for (const u of users) {
    const edit = edits.get(u.id);
    if (!edit || !patchOf(u, edit)) continue;
    const before = cells(u, workspace);
    const after = cells(u, workspace, edit);
    const row = userLabel(u);
    if (before.role !== after.role)
      out.push({ row, col: "Role", oldV: before.role, newV: after.role });
    if (before.status !== after.status)
      out.push({ row, col: "Status", oldV: before.status, newV: after.status });
  }
  return out;
}

export { stamp };
