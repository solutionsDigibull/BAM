// The wireframe's Activity log (BuLLM Admin provider.ts): every Apply in an admin table adds one entry per change,
// newest first, at most 200, kept in this browser only (no backend, by design: #1253). Storage can be missing or
// throw (private mode, blocked site data): then nothing is kept and nothing breaks.
import type { Change } from "./parts";
import { stamp } from "./theme";

export const ACTIVITY_KEY = "sbam-admin-activity-v1";
export const ACTIVITY_MAX = 200;
export const ACTIVITY_HEADERS = [
  "Time",
  "Section",
  "Action",
  "Record",
  "Field",
  "Old value",
  "New value",
];

export type ActivityEntry = { id: string; values: string[] };

const valid = (e: unknown): e is ActivityEntry =>
  !!e &&
  typeof (e as ActivityEntry).id === "string" &&
  Array.isArray((e as ActivityEntry).values) &&
  (e as ActivityEntry).values.length === ACTIVITY_HEADERS.length &&
  (e as ActivityEntry).values.every((v) => typeof v === "string");

export function loadActivity(): ActivityEntry[] {
  try {
    const all: unknown = JSON.parse(window.localStorage.getItem(ACTIVITY_KEY) || "[]");
    return Array.isArray(all) && all.every(valid) ? all : [];
  } catch {
    return [];
  }
}

let seq = 0;
const newId = () => `act-${Date.now().toString(36)}-${(seq += 1)}`;

/** The wireframe's verbs: a whole-row change is Add or Delete, a cell change is Edit. */
export const actionOf = (c: Change) =>
  c.col === "(row)"
    ? c.newV === "(added)"
      ? "Add"
      : c.newV === "(deleted)"
        ? "Delete"
        : "Edit"
    : "Edit";

/** Record the changes an Apply just saved, newest first. */
export function logChanges(section: string, changes: Change[], at: Date = new Date()): void {
  if (!changes.length) return;
  const time = stamp(at);
  const entries = changes.map((c) => ({
    id: newId(),
    values: [time, section, actionOf(c), c.row, c.col, c.oldV, c.newV],
  }));
  try {
    window.localStorage.setItem(
      ACTIVITY_KEY,
      JSON.stringify([...entries, ...loadActivity()].slice(0, ACTIVITY_MAX)),
    );
  } catch {
    // storage unavailable: the log is not kept, the save itself already succeeded
  }
}
