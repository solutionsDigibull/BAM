// Admin License & Payments (#1246): the UI team's "License & Payments" table, saved per tenant through the API
// (`GET/PUT /admin/licenses`). Pure helpers: the columns and their field guide, the pending changes the save
// dialog lists, the search, and new rows. Shapes are the generated contracts; the API stays authoritative.
import type { LicenseRow } from "@/contracts";

// `GET /admin/licenses` read as record "licenses" of "admin", so the data provider keeps its ETag.
export const RESOURCE = "admin";
export const ID = "licenses";
export const PATH = `${RESOURCE}/${ID}`;
export const SECTION = "License & Payments";
export const NOUN = "records";
export const SUMMARY = "Plans, seats and renewals in one place.";

export type Field = Exclude<keyof LicenseRow, "id">;
export type Column = { field: Field; header: string; description: string; editable: boolean };

// The wireframe's seven fixed columns and their header tooltips (the field guide). A record only.
export const COLUMNS: Column[] = [
  {
    field: "license_id",
    header: "License ID",
    description: "Unique identifier for the license.",
    editable: true,
  },
  { field: "plan", header: "Plan", description: "Subscription plan name.", editable: true },
  { field: "seats", header: "Seats", description: "Number of seats on the plan.", editable: true },
  {
    field: "renewal",
    header: "Renewal",
    description: "Next renewal date (dd-mm-yyyy).",
    editable: true,
  },
  { field: "amount", header: "Amount", description: "Amount billed each cycle.", editable: true },
  {
    field: "billing_contact",
    header: "Billing contact",
    description: "Who receives billing emails.",
    editable: true,
  },
  {
    field: "status",
    header: "Status",
    description: "Whether the license is current.",
    editable: true,
  },
];

export const MAX_ROWS = 200; // Licenses.rows in the contract
export const MAX_ADD = 100; // rows one "Add rows" can create

/** What a row is called in the save dialog and the delete prompt. */
export const label = (r: LicenseRow) => r.license_id || r.plan || "New row";

export type Change = { row: string; col: string; oldV: string; newV: string };

/** Every difference between the saved rows and the draft, in table order: added rows, edited cells,
 *  deleted rows. This is what "Apply N changes" lists. */
export function changes(saved: LicenseRow[], draft: LicenseRow[]): Change[] {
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
export function matches(row: LicenseRow, query: string): boolean {
  const words = query.toLowerCase().split(/\s+/).filter(Boolean);
  if (!words.length) return true;
  const text = COLUMNS.map((c) => row[c.field] ?? "")
    .join(" ")
    .toLowerCase();
  return words.every((w) => text.includes(w));
}

let counter = 0;
/** An empty row with its own key (`[A-Za-z0-9_-]{1,64}` in the contract). */
export function newRow(): LicenseRow {
  counter += 1;
  const id = `row-${Date.now().toString(36)}-${counter}-${Math.random().toString(36).slice(2, 8)}`;
  return {
    id,
    license_id: "",
    plan: "",
    seats: "",
    renewal: "",
    amount: "",
    billing_contact: "",
    status: "",
  };
}

export const emptyText = (query: string, canAdd: boolean) =>
  query.trim()
    ? `No matching ${NOUN} - try different words, or clear the search to see everything.`
    : `No ${NOUN} yet. ${SUMMARY}${canAdd ? ' Right-click the table and choose "Add row" to create the first one.' : ""}`;
