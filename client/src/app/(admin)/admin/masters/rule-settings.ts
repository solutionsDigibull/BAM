// Rules workspace settings (#1354 on #1353's `GET/PUT /admin/rule-settings/{key}`): the RBAC matrix, the
// guardrails, the guardrail lists and the costing tables. Each is one tenant document, replaced as a whole with
// If-Match; a key never saved answers the BuLLM defaults with ETag "0". Labels follow the BuLLM Masters prototype
// (rulesExtraData.ts) and the server contract (sbam_contracts.rules_workspace).

import type {
  CostingTables,
  GuardrailAction,
  GuardrailLists,
  Guardrails,
  GuardrailType,
  RbacCell,
  RbacMatrix,
} from "@/contracts";
import { API_BASE, toApiError } from "@/providers/data-provider";

/** sbam_contracts.rules_workspace.RuleSettingKey (a path string on the route, so it is not generated). */
export type RuleSettingKey = "rbac_matrix" | "guardrails" | "guardrail_lists" | "costing_tables";
export type RuleSettingDocs = {
  rbac_matrix: RbacMatrix;
  guardrails: Guardrails;
  guardrail_lists: GuardrailLists;
  costing_tables: CostingTables;
};
export type SavedSetting<K extends RuleSettingKey> = { doc: RuleSettingDocs[K]; etag: string };

// --- labels (the server contract's RBAC_ROLES / RBAC_GROUPS / COST_AREAS, in the same order) ----------------

export const RBAC_GROUPS = [
  { name: "Prompts", caps: ["Unchecked AI", "Submit prompts", "Own history", "Team prompts"] },
  { name: "Approval", caps: ["Req. approval", "Approve / reject", "Appr. queue", "Override"] },
  {
    name: "Reports & policy",
    caps: ["Audit export", "Org analytics", "Detail logs", "Policy data"],
  },
] as const;
export const RBAC_CAPS: readonly string[] = RBAC_GROUPS.flatMap((g) => g.caps);
export const RBAC_ROLES = [
  "End User / Subordinate",
  "Power User / Senior Engineer",
  "Manager / Line Lead",
  "Security / Compliance Officer",
  "System Admin / IT Ops",
  "CISO / Chief Compliance",
  "CEO / Business Head",
  "External Auditor (time-bound)",
] as const;
export const RBAC_CHIPS = [
  "RBAC matrix",
  "Dashboard Features",
  "Report List",
  "Report Features",
  "Skills matrix (draft)",
] as const;
export const DASHBOARD_FEATURES = [
  "Prompt volume",
  "Decision breakdown",
  "Violation heatmap",
  "User / department risk",
  "Approval workflow",
  "PII / secrets trends",
  "Rule trigger analytics",
  "LLM usage",
  "Cost estimation",
];
/** The draft Skills matrix: View / Run / Edit / Approve, read from these prompt capabilities. */
export const SKILL_COLS = [
  ["View", "Own history"],
  ["Run", "Submit prompts"],
  ["Edit", "Policy data"],
  ["Approve", "Approve / reject"],
] as const;
/** A double-click cycles a cell: yes → limited → no → yes. */
export const NEXT_CELL: Record<RbacCell, RbacCell> = { yes: "limited", limited: "no", no: "yes" };

export const GR_TYPES: GuardrailType[] = ["Mask Specific Words", "Abusive Words"];
export const GR_ACTIONS: GuardrailAction[] = [
  "Block Prompt",
  "Redact",
  "Warn User",
  "Send Notification",
];
export const GR_ACTION_CLASS: Record<GuardrailAction, string> = {
  "Block Prompt": "blk",
  Redact: "red",
  "Warn User": "wrn",
  "Send Notification": "ntf",
};
/** The list chips. "Templates" is the guardrail table; an upload there fills the "Company lists" chip. */
export const GR_CHIPS = [
  "Templates",
  "Negative Words",
  "Financial Keywords",
  "Fortune 500",
  "Customer list",
  "Supplier list",
  "PII/Secrets",
  "HR Policy",
  "IT Policy",
] as const;
export const COMPANY_LISTS = "Company lists";
/** The lists key that holds the "Company lists" words (the contract's list names have no such key). */
export const COMPANY_LISTS_KEY = "Templates";

export const COST_AREAS = [
  "Box Build",
  "PCB",
  "Components",
  "DFM",
  "QA",
  "NRE",
  "FAI",
  "Packaging",
];
export const COSTING_NOTE =
  "Premium: costing rules are enabled per customer, at the sales decision.";

export const FOOT = "Double-click a cell to edit · Ctrl+Enter to save · Esc to cancel";

/** Words from an uploaded .csv or .txt: one word or phrase per line, comma or semicolon. */
export const listWords = (text: string): string[] =>
  text
    .split(/[\r\n,;]+/)
    .map((s) => s.trim())
    .filter(Boolean);

// --- API --------------------------------------------------------------------------------------------------

const url = (key: RuleSettingKey) => `${API_BASE}/admin/rule-settings/${key}`;

/** One react-query key per document, shared by the tab and its saves. */
export const settingQuery = <K extends RuleSettingKey>(key: K) => ({
  queryKey: ["rule-setting", key],
  queryFn: () => getSetting(key),
});

export async function getSetting<K extends RuleSettingKey>(key: K): Promise<SavedSetting<K>> {
  const res = await fetch(url(key), { headers: { accept: "application/json" } });
  if (!res.ok) throw await toApiError(res);
  return { doc: (await res.json()) as RuleSettingDocs[K], etag: res.headers.get("etag") ?? '"0"' };
}

/** PUT the whole document with If-Match: a 409 means someone saved first, and nothing is overwritten. */
export async function putSetting<K extends RuleSettingKey>(
  key: K,
  doc: RuleSettingDocs[K],
  etag: string,
): Promise<SavedSetting<K>> {
  const res = await fetch(url(key), {
    method: "PUT",
    body: JSON.stringify(doc),
    headers: { accept: "application/json", "content-type": "application/json", "if-match": etag },
  });
  if (!res.ok) throw await toApiError(res);
  return { doc: (await res.json()) as RuleSettingDocs[K], etag: res.headers.get("etag") ?? etag };
}
