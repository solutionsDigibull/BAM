"use client";

// The Rules workspace (#1354), after the BuLLM Masters RulesMaster.tsx tab strip: Rules · RBAC · Guardrails ·
// Costing (PREMIUM badge; always on, decision on #1356) · Review · Hygiene. The counts come from
// `GET /admin/rules/counts`, the same query as the Rules draft badge in the masters tree.

import { useInvalidate } from "@refinedev/core";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { App } from "antd";
import { useState, type ReactNode } from "react";

import type { MasterTypeInfo, RuleCounts } from "@/contracts";
import type { ApiError } from "@/providers/data-provider";

import { entriesResource } from "./masters-api";
import { RuleDrawer } from "./rule-drawer";
import { RulesGrid } from "./rules-grid";
import { countsQuery, RULES_WS } from "./rules-review-api";
import { RulesHygiene, RulesReview } from "./rules-review";
import { CostingTab, GuardrailsTab, RbacTab } from "./rules-settings-tabs";

export type RulesTab = "rules" | "rbac" | "guardrails" | "costing" | "review" | "hygiene";

export function RulesWorkspace({
  info,
  base,
  projectId,
  org,
}: {
  info: MasterTypeInfo;
  /** The masters base path (tenant or project), for the Used by links to Skills. */
  base: string;
  projectId?: string;
  /** From the Organisations "N rules" button (?org=): the Rules tab shows only that org's rules. */
  org?: string;
}) {
  const [tab, setTab] = useState<RulesTab>("rules");
  const [draft, setDraft] = useState<string>(); // the draft selected in Review
  const [editing, setEditing] = useState<{ id?: string } | null>(null); // the rule in the drawer
  const client = useQueryClient();
  const { message } = App.useApp();
  const invalidate = useInvalidate();
  const counts = useQuery<RuleCounts, ApiError>(countsQuery(projectId)).data;
  const all = counts ? counts.draft + counts.active + counts.retired : undefined;
  const drafts = counts?.draft;

  const tabs: { id: RulesTab; label: string; badge?: ReactNode }[] = [
    { id: "rules", label: "Rules", badge: all !== undefined && <i>{all}</i> },
    { id: "rbac", label: "RBAC" },
    { id: "guardrails", label: "Guardrails" },
    { id: "costing", label: "Costing", badge: <span className="rx-prem">PREMIUM</span> },
    {
      id: "review",
      label: "Review",
      badge: drafts ? <span className="rm-cnt2">{drafts}</span> : <i>{drafts ?? ""}</i>,
    },
    { id: "hygiene", label: "Hygiene", badge: counts && <i>{counts.hygiene_issues}</i> },
  ];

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
        {tab === "rules" && (
          <RulesGrid
            projectId={projectId}
            base={base}
            org={org}
            onOpen={(id) => setEditing({ id })}
            onAdd={() => setEditing({})}
          />
        )}
        {tab === "rbac" && <RbacTab />}
        {tab === "guardrails" && <GuardrailsTab />}
        {tab === "costing" && <CostingTab />}
        {tab === "review" && (
          <RulesReview
            projectId={projectId}
            selected={draft}
            onSelect={setDraft}
            onEdit={(id) => setEditing({ id })}
          />
        )}
        {tab === "hygiene" && (
          <RulesHygiene
            projectId={projectId}
            onOpen={(id) => setEditing({ id })}
            onCompare={(id) => {
              setDraft(id);
              setTab("review");
            }}
          />
        )}
      </div>
      {editing && (
        <RuleDrawer
          info={info}
          projectId={projectId}
          entryId={editing.id}
          onClose={() => setEditing(null)}
          onSaved={(e) => {
            void message.success(
              editing.id ? `Saved ${e.row_label} (version ${e.version})` : `Created ${e.row_label}`,
            );
            setEditing(null);
            void client.invalidateQueries({ queryKey: [RULES_WS] });
            void invalidate({
              resource: entriesResource("RULES"),
              invalidates: ["list", "detail"],
            });
          }}
        />
      )}
    </div>
  );
}
