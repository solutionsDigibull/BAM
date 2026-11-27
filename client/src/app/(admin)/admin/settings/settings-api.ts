// Admin System Settings (#1235): the UI team's "System Settings" table, saved per tenant through the API
// (`GET/PUT /admin/settings`). Pure helpers: the columns and their field guide, the pending changes the save
// dialog lists, the search, and new rows. Shapes are the generated contracts; the API stays authoritative.
import type { SettingRow } from "@/contracts";

// `GET /admin/settings` read as record "settings" of "admin", so the data provider keeps its ETag.
export const RESOURCE = "admin";
export const ID = "settings";
export const PATH = `${RESOURCE}/${ID}`;
export const SECTION = "System Settings";
export const NOUN = "settings";
export const SUMMARY = "Platform-wide configuration for the BuLLM web.";

export type Field = Exclude<keyof SettingRow, "id">;
export type Column = { field: Field; header: string; description: string; editable: boolean };

// The wireframe's seven fixed columns and their header tooltips (the field guide). "Updated" is set by the
// server when a row is saved, so it is not edited here.
export const COLUMNS: Column[] = [
  {
    field: "setting_id",
    header: "Setting ID",
    description: "Unique identifier for the workspace setting.",
    editable: true,
  },
  {
    field: "setting",
    header: "Setting",
    description: "Name of the configuration option.",
    editable: true,
  },
  {
    field: "value",
    header: "Value",
    description: "Current value applied across the workspace.",
    editable: true,
  },
  {
    field: "scope",
    header: "Scope",
    description: "Where the setting applies: tenant, hosting, security, compliance or UI.",
    editable: true,
  },
  {
    field: "owner",
    header: "Owner",
    description: "Role responsible for the setting.",
    editable: true,
  },
  {
    field: "updated",
    header: "Updated",
    description: "Date the setting was last changed (dd-mm-yyyy). Set when you apply a change.",
    editable: false,
  },
  {
    field: "status",
    header: "Status",
    description: "Whether the setting is active.",
    editable: true,
  },
];

export const MAX_ROWS = 200; // SystemSettings.rows in the contract
export const MAX_ADD = 100; // rows one "Add rows" can create

/** What a row is called in the save dialog and the delete prompt. */
export const label = (r: SettingRow) => r.setting_id || r.setting || "New row";

export type Change = { row: string; col: string; oldV: string; newV: string };

/** Every difference between the saved rows and the draft, in table order: added rows, edited cells,
 *  deleted rows. This is what "Apply N changes" lists. */
export function changes(saved: SettingRow[], draft: SettingRow[]): Change[] {
  const before = new Map(saved.map((r) => [r.id, r]));
  const out: Change[] = [];
  for (const row of draft) {
    const old = before.get(row.id);
    if (!old) {
      out.push({ row: label(row), col: "(row)", oldV: "", newV: "(added)" });
      continue;
    }
    for (const c of COLUMNS)
      if (c.editable && (old[c.field] ?? "") !== (row[c.field] ?? ""))
        out.push({
          row: label(row),
          col: c.header,
          oldV: old[c.field] ?? "",
          newV: row[c.field] ?? "",
        });
  }
  const kept = new Set(draft.map((r) => r.id));
  for (const row of saved)
    if (!kept.has(row.id))
      out.push({ row: label(row), col: "(row)", oldV: label(row), newV: "(deleted)" });
  return out;
}

/** Search: every word must appear in some column (case-insensitive), like the wireframe's plain match. */
export function matches(row: SettingRow, query: string): boolean {
  const words = query.toLowerCase().split(/\s+/).filter(Boolean);
  if (!words.length) return true;
  const text = COLUMNS.map((c) => row[c.field] ?? "")
    .join(" ")
    .toLowerCase();
  return words.every((w) => text.includes(w));
}

let counter = 0;
/** An empty row with its own key (`[A-Za-z0-9_-]{1,64}` in the contract). */
export function newRow(): SettingRow {
  counter += 1;
  const id = `row-${Date.now().toString(36)}-${counter}-${Math.random().toString(36).slice(2, 8)}`;
  return {
    id,
    setting_id: "",
    setting: "",
    value: "",
    scope: "",
    owner: "",
    updated: "",
    status: "",
  };
}

export const emptyText = (query: string, canAdd: boolean) =>
  query.trim()
    ? `No matching ${NOUN} - try different words, or clear the search to see everything.`
    : `No ${NOUN} yet. ${SUMMARY}${canAdd ? ' Right-click the table and choose "Add row" to create the first one.' : ""}`;
