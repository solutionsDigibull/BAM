import { useEffect, useMemo, useSyncExternalStore } from "react";

import { browserDraftKey } from "@/lib/browser-drafts";
import type { Activity, Snapshot } from "../api/types";

export interface PastRun {
  key: string; runId: string; startedAt: string; endedAt?: string; status: string; activities: Activity[];
}
let activeScope = ""
let storageKey: string | null = null;
let runs: PastRun[] = [];
const subscribers = new Set<() => void>();
const emit = () => subscribers.forEach(callback => callback());

export function setRunHistoryScope(owner: string | null, project: string | null) {
  const next = owner && project ? browserDraftKey(owner, "workbench-history", project) : null;
  const scope = JSON.stringify([owner, project])
  if (scope === activeScope) return
  activeScope = scope;
  storageKey = next;
  runs = [];
  try {
    localStorage.removeItem("bam-template-runs"); // Legacy history has no reliable owner.
  } catch { /* local storage can be blocked independently */ }
  try {
    const parsed: unknown = next ? JSON.parse(sessionStorage.getItem(next) ?? "[]") : [];
    if (Array.isArray(parsed)) runs = parsed.filter(run => run && typeof run.key === "string" &&
      typeof run.runId === "string" && typeof run.startedAt === "string" && Array.isArray(run.activities)).slice(0, 10);
  } catch { /* history remains empty */ }
  emit();
}

export const useRuns = () => useSyncExternalStore(callback => {
  subscribers.add(callback); return () => { subscribers.delete(callback); };
}, () => runs);

/** Called once by the workbench; stale effects cannot append a prior project's run to a new owner. */
export function useRunHistory(snapshot?: Snapshot) {
  const workflow = snapshot?.workflow;
  const key = workflow && workflow.status !== "running" && workflow.endedAt ? `${workflow.runId}:${workflow.endedAt}` : undefined;
  const scopeForSnapshot = useMemo(() => snapshot ? activeScope : null, [snapshot]);
  useEffect(() => {
    if (scopeForSnapshot !== activeScope || !workflow || !key || runs.some(run => run.key === key)) return;
    runs = [{ key, runId: workflow.runId, startedAt: workflow.startedAt, endedAt: workflow.endedAt,
      status: workflow.status, activities: structuredClone(workflow.activities) }, ...runs].slice(0, 10);
    try { if (storageKey) sessionStorage.setItem(storageKey, JSON.stringify(runs)); } catch { /* blocked storage */ }
    emit();
  }, [key, workflow, scopeForSnapshot]);
}
