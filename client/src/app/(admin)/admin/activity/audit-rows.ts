// Admin · Activity (DIG-41): the tenant's server-side audit log (GET /admin/audit, newest first, tenant-scoped by the
// API) as sheet rows. One audit entry becomes one row per changed field (Field, Old value, New value); an entry with
// no field change (or only a whole-record change) is one row with Field "(row)". Nothing is worked out beyond the
// labels: every value comes from the entry as the API returned it.
import type { AuditEntry, TenantUser } from "@/contracts";
import { stamp } from "@/components/admin-sheet";

export const AUDIT_HEADERS = [
  "Time",
  "By",
  "Section",
  "Action",
  "Record",
  "Field",
  "Old value",
  "New value",
];

export type AuditRow = { id: string; values: string[] };

/** The admin sections, by the audit's entity type; anything else is shown in words. */
const SECTIONS: Record<string, string> = {
  project: "Projects",
  user: "Users",
  tenant_user: "Users",
  invitation: "Users",
  system_settings: "System Settings",
  settings: "System Settings",
  licenses: "License & Payments",
  tenant_license: "License & Payments",
};

const words = (code: string) => {
  const text = code.replace(/[_.]+/g, " ").trim().toLowerCase();
  return text ? text[0]!.toUpperCase() + text.slice(1) : "";
};

export const sectionOf = (entityType: string) => SECTIONS[entityType] ?? words(entityType);

/** `PROJECT_CREATED` -> "Project created". */
export const actionOf = (action: string) => words(action);

/** A cell value as text: lists joined, objects as JSON, nothing as "". */
export function text(value: unknown): string {
  if (value === null || value === undefined) return "";
  if (Array.isArray(value)) return value.map(text).join(", ");
  if (typeof value === "object") return JSON.stringify(value);
  return String(value);
}

/** The record a person recognises: its name (or email), else its id. */
export function recordOf(entry: AuditEntry): string {
  for (const side of [entry.after, entry.before]) {
    for (const key of ["name", "display_name", "email", "title"]) {
      const v = side?.[key];
      if (typeof v === "string" && v.trim()) return v;
    }
  }
  return entry.entity_id ?? "";
}

/** Who did it: the tenant user's name or email, "System" for the platform, else the id. */
export function actorOf(actorId: string, users: Map<string, TenantUser>): string {
  if (actorId === "SYSTEM") return "System";
  const u = users.get(actorId);
  return u?.display_name || u?.email || actorId;
}

/** The fields that differ between before and after, in the order they appear. */
export function changedFields(entry: AuditEntry): string[] {
  const before = entry.before ?? {};
  const after = entry.after ?? {};
  const keys = [...new Set([...Object.keys(before), ...Object.keys(after)])];
  return keys.filter((k) => text(before[k]) !== text(after[k]));
}

export function auditRows(entries: AuditEntry[], users: Map<string, TenantUser>): AuditRow[] {
  return entries.flatMap((e) => {
    const head = [
      stamp(e.created_at),
      actorOf(e.actor_id, users),
      sectionOf(e.entity_type),
      actionOf(e.action),
      recordOf(e),
    ];
    const fields = changedFields(e);
    if (!fields.length) return [{ id: e.id, values: [...head, "(row)", "", ""] }];
    return fields.map((f) => ({
      id: `${e.id}:${f}`,
      values: [...head, f, text(e.before?.[f]), text(e.after?.[f])],
    }));
  });
}
