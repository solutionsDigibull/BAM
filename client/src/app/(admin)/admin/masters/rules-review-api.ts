// Rules lifecycle, review and hygiene calls (#1354 on #1351/#1352). The counts (nav badge, tab counts), the review
// queue and the hygiene report share one react-query key family, so a single invalidate after approve / reject /
// merge / dismiss refreshes all of them.

import type {
  MasterEntry,
  RuleCounts,
  RuleFamily,
  RuleHygiene,
  RuleReview,
  RuleSummary,
} from "@/contracts";
import { API_BASE, toApiError } from "@/providers/data-provider";

import { entriesResource } from "./masters-api";

export const RULES_WS = "rules-ws";
const scope = (projectId?: string) => projectId ?? "tenant";
const query = (projectId?: string) => (projectId ? `?project_id=${projectId}` : "");

async function getJson<T>(path: string, projectId?: string): Promise<T> {
  const res = await fetch(`${API_BASE}/${path}${query(projectId)}`, {
    headers: { accept: "application/json" },
  });
  if (!res.ok) throw await toApiError(res);
  return (await res.json()) as T;
}

export const countsQuery = (projectId?: string) => ({
  queryKey: [RULES_WS, "counts", scope(projectId)],
  queryFn: () => getJson<RuleCounts>("admin/rules/counts", projectId),
});
export const rulesQuery = (projectId?: string) => ({
  queryKey: [RULES_WS, "list", scope(projectId)],
  queryFn: () => getJson<{ items: RuleSummary[] }>("admin/rules", projectId),
});
export const reviewQuery = (projectId?: string) => ({
  queryKey: [RULES_WS, "review", scope(projectId)],
  queryFn: () => getJson<RuleReview>("admin/rules/review", projectId),
});
export const hygieneQuery = (projectId?: string) => ({
  queryKey: [RULES_WS, "hygiene", scope(projectId)],
  queryFn: () => getJson<RuleHygiene>("admin/rules/hygiene", projectId),
});

/** The rule's current ETag (its row_version): lifecycle writes need If-Match. */
async function entryEtag(entryId: string): Promise<string> {
  const res = await fetch(`${API_BASE}/${entriesResource("RULES")}/${entryId}`, {
    headers: { accept: "application/json" },
  });
  if (!res.ok) throw await toApiError(res);
  return res.headers.get("etag") ?? "";
}

async function post<T>(path: string, body?: unknown, etag?: string): Promise<T> {
  const res = await fetch(`${API_BASE}/${path}`, {
    method: "POST",
    body: body === undefined ? undefined : JSON.stringify(body),
    headers: {
      accept: "application/json",
      ...(body !== undefined && { "content-type": "application/json" }),
      ...(etag && { "if-match": etag }),
    },
  });
  if (!res.ok) throw await toApiError(res);
  return (res.status === 204 ? undefined : await res.json()) as T;
}

/** Draft → Active. */
export const approveRule = async (entryId: string) =>
  post<MasterEntry>(`admin/rules/${entryId}/approve`, undefined, await entryEtag(entryId));

/** → Retired, the reason kept with the rule. */
export const rejectRule = async (entryId: string, reason: string) =>
  post<MasterEntry>(`admin/rules/${entryId}/reject`, { reason }, await entryEtag(entryId));

/** Retires the draft with "Merged into {into}"; the canonical rule keeps its ID. */
export const mergeRule = async (entryId: string, into: string) =>
  post<MasterEntry>(`admin/rules/${entryId}/merge`, { into }, await entryEtag(entryId));

/** "Keep both": the pair is no longer offered as a duplicate. */
export const dismissPair = (a: string, b: string) =>
  post<void>("admin/rules/duplicates/dismiss", { a, b });

/** The family chip colours of the BuLLM Masters rulesTemplate.ts (background, text, border). */
export const FAMILY_COLORS: Record<RuleFamily, [string, string, string]> = {
  Business: ["#e8f0fd", "#2f6fdc", "#8fb2f0"],
  "Policy and access": ["#f0eafb", "#7a4fd0", "#b7a0e8"],
  Validation: ["#e4f6ee", "#0f8a5f", "#7fcfb0"],
  Optimization: ["#fdf1df", "#c9780a", "#eab96a"],
  Runtime: ["#fbe9e7", "#c0392b", "#e59a92"],
};

/** "overdue", "due today" or "due in N day(s)" for a review date within 30 days, else "". */
export function reviewText(state?: string, days?: number | null): string {
  if (state === "overdue") return "overdue";
  if (state !== "due_soon" || days == null) return "";
  if (days === 0) return "due today";
  return `due in ${days} day${days === 1 ? "" : "s"}`;
}

/** The words of `text` that `other` lacks, for the near-duplicate compare (case-insensitive). */
export function diffWords(text: string, other: string): { word: string; differs: boolean }[] {
  const theirs = new Set(other.toLowerCase().match(/[a-z0-9]+/g) ?? []);
  return text
    .split(/(\s+)/)
    .filter(Boolean)
    .map((word) => {
      const bare = word.toLowerCase().replace(/[^a-z0-9]/g, "");
      return { word, differs: !!bare && !theirs.has(bare) };
    });
}
