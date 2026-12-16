import type { BudgetCaps, ProjectTokenCaps } from "@/contracts";
import { API_BASE, toApiError } from "@/providers/data-provider";

export const CAP_FIELDS = [
  "sub_skill_tokens",
  "workflow_tokens",
  "knowledge_tokens",
  "first_alert_pct",
  "second_alert_pct",
] as const;
export type CapField = (typeof CAP_FIELDS)[number];
export type CapValues = Record<CapField, number | string>;
export const CAP_LABELS: Record<CapField, string> = {
  sub_skill_tokens: "Sub-Skill token limit",
  workflow_tokens: "Workflow token limit",
  knowledge_tokens: "Knowledge token limit",
  first_alert_pct: "First alert (%)",
  second_alert_pct: "Second alert (%)",
};
export const capBounds = (field: CapField) =>
  field === "first_alert_pct"
    ? [1, 98]
    : field === "second_alert_pct"
      ? [2, 99]
      : [1, 1_000_000_000];

/** Mirrors the existing BudgetCaps contract for actionable feedback; the API remains authoritative. */
export function capErrors(values: Partial<CapValues>): Partial<Record<CapField, string>> {
  const errors: Partial<Record<CapField, string>> = {};
  for (const field of CAP_FIELDS) {
    const value = Number(values[field]);
    const [min, max] = capBounds(field) as [number, number];
    if (!Number.isInteger(value) || value < min || value > max)
      errors[field] =
        `Enter a whole number from ${min.toLocaleString("en-US")} to ${max.toLocaleString("en-US")}.`;
  }
  if (
    !errors.sub_skill_tokens &&
    !errors.workflow_tokens &&
    Number(values.sub_skill_tokens) > Number(values.workflow_tokens)
  )
    errors.sub_skill_tokens = "The Sub-Skill limit must not exceed the Workflow limit.";
  if (
    !errors.first_alert_pct &&
    !errors.second_alert_pct &&
    Number(values.first_alert_pct) >= Number(values.second_alert_pct)
  )
    errors.second_alert_pct = "The second alert must be higher than the first alert.";
  return errors;
}

const path = (id: string) => `${API_BASE}/admin/projects/${encodeURIComponent(id)}/token-caps`;
export type CapsResponse = ProjectTokenCaps & { etag: string };

export async function readTokenCaps(id: string, signal?: AbortSignal): Promise<CapsResponse> {
  const response = await fetch(path(id), {
    signal,
    credentials: "same-origin",
    headers: { accept: "application/json" },
  });
  if (!response.ok) throw await toApiError(response);
  const body = (await response.json()) as ProjectTokenCaps;
  return { ...body, etag: response.headers.get("etag") ?? `"${body.row_version}"` };
}

export async function writeTokenCaps(
  id: string,
  body: BudgetCaps,
  etag: string,
  key: string,
): Promise<ProjectTokenCaps> {
  const response = await fetch(path(id), {
    method: "PUT",
    credentials: "same-origin",
    headers: {
      "content-type": "application/json",
      accept: "application/json",
      "if-match": etag,
      "idempotency-key": key,
    },
    body: JSON.stringify(body),
  });
  if (!response.ok) throw await toApiError(response);
  return response.json() as Promise<ProjectTokenCaps>;
}
