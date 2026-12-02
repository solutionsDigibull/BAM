"use client";

// The Rules workspace (#1354), after the BuLLM Masters RulesMaster.tsx tab strip: Rules · RBAC · Guardrails ·
// Costing (PREMIUM badge; always on, decision on #1356) · Review · Hygiene. The counts come from
// `GET /admin/rules/counts`, the same query as the Rules draft badge in the masters tree.

import { useCustom } from "@refinedev/core";
import { useState, type ReactNode } from "react";

import type { RuleCounts } from "@/contracts";
import type { ApiError } from "@/providers/data-provider";

import { RULE_COUNTS, scopeQuery } from "./masters-api";
import { CostingTab, GuardrailsTab, RbacTab } from "./rules-settings-tabs";

export type RulesTab = "rules" | "rbac" | "guardrails" | "costing" | "review" | "hygiene";

export function RulesWorkspace({
  rules,
  review,
  hygiene,
  projectId,
}: {
  /** The Rules tab: the rules grid. */
  rules: ReactNode;
  review?: ReactNode;
  hygiene?: ReactNode;
  projectId?: string;
}) {
  const [tab, setTab] = useState<RulesTab>("rules");
  const loaded = useCustom<RuleCounts, ApiError>({
    url: RULE_COUNTS,
    method: "get",
    config: { query: scopeQuery(projectId) },
  }).result.data;
  // Refine answers {} until the first response, so wait for the numbers.
  const counts = typeof loaded?.draft === "number" ? loaded : undefined;
  const all = counts ? counts.draft + counts.active + counts.retired : undefined;
  const drafts = counts?.draft;

  const tabs: { id: RulesTab; label: string; badge?: ReactNode }[] = [
    { id: "rules", label: "Rules", badge: all !== undefined && <i>{all}</i> },
    { id: "rbac", label: "RBAC" },
    { id: "guardrails", label: "Guardrails" },
    { id: "costing", label: "Costing", badge: <span className="rx-prem">PREMIUM</span> },
  ];
  if (review)
    tabs.push({
      id: "review",
      label: "Review",
      badge: drafts ? <span className="rm-cnt2">{drafts}</span> : <i>{drafts ?? ""}</i>,
    });
  if (hygiene)
    tabs.push({
      id: "hygiene",
      label: "Hygiene",
      badge: counts && <i>{counts.hygiene_issues}</i>,
    });

  let right = "";
  if (tab === "review")
    right = drafts
      ? `${drafts} draft${drafts === 1 ? "" : "s"} waiting · nothing is active until you approve it`
      : "No drafts waiting";
  else if (tab === "hygiene")
    right = "Updated just now · counts only, no rules are changed automatically";

  return (
    <div className="rm">
      <div className="rm-top">
        <div className="rm-seg" role="tablist" aria-label="Rules workspace">
          {tabs.map((t) => (
            <button
              key={t.id}
              type="button"
              role="tab"
              id={`rm-tab-${t.id}`}
              aria-selected={tab === t.id}
              aria-controls="rm-panel"
              className={tab === t.id ? "on" : ""}
              onClick={() => setTab(t.id)}
            >
              {t.label}
              {t.badge}
            </button>
          ))}
        </div>
        <span className="rm-right">{right}</span>
      </div>
      <div id="rm-panel" role="tabpanel" aria-labelledby={`rm-tab-${tab}`}>
        {tab === "rules" && rules}
        {tab === "rbac" && <RbacTab />}
        {tab === "guardrails" && <GuardrailsTab />}
        {tab === "costing" && <CostingTab />}
        {tab === "review" && review}
        {tab === "hygiene" && hygiene}
      </div>
    </div>
  );
}
