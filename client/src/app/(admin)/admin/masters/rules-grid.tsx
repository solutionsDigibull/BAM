"use client";

// Rules › Rules (#1354), built to the BuLLM Masters RulesMaster.tsx grid: Draft / Active / Retired / All chips,
// rows grouped Family › Category (both collapsible), the ten template columns, search over every value, and a
// right-click menu to add or open a rule. Rows come from `GET /admin/rules` (lifecycle, family, category, used-by,
// review state) joined with the rule entries for their template fields. Edits go through the rule editor, which
// saves a new version.

import { useList } from "@refinedev/core";
import { useQuery } from "@tanstack/react-query";
import { Checkbox, Dropdown, Input, Tag } from "antd";
import Link from "next/link";
import { useMemo, useState } from "react";

import { ApiErrorState, LoadingState } from "@/components/ui-kit";
import type { ConditionRow, MasterEntry, RuleFamily, RuleSummary } from "@/contracts";
import type { ApiError } from "@/providers/data-provider";

import { cellText, entriesResource, scopeQuery } from "./masters-api";
import { FamilyChip } from "./rules-review";
import { reviewText, rulesQuery } from "./rules-review-api";
import { ruleOfOrg } from "./rules-tools";

const FAMILIES: RuleFamily[] = [
  "Business",
  "Policy and access",
  "Validation",
  "Optimization",
  "Runtime",
];
const CHIPS = ["Draft", "Active", "Retired", "All"] as const;
type Chip = (typeof CHIPS)[number];
const COLUMNS = [
  "Rule ID",
  "Name",
  "Status",
  "Intent",
  "Condition",
  "Action",
  "Source",
  "Owner / version",
  "Review date",
  "Used by",
];

export type RuleRow = { rule: RuleSummary; entry?: MasterEntry };

const dateText = (iso: string) => {
  const d = new Date(`${iso}T00:00:00Z`);
  return Number.isNaN(d.getTime())
    ? iso
    : d.toLocaleDateString("en-GB", {
        day: "2-digit",
        month: "short",
        year: "numeric",
        timeZone: "UTC",
      });
};

/** The rows the chips, the org filter and the search leave, in Family › Category groups. */
export function groupRules(
  rows: RuleRow[],
): { family: RuleFamily; categories: [string, RuleRow[]][] }[] {
  return FAMILIES.map((family) => {
    const byCat = new Map<string, RuleRow[]>();
    for (const r of rows.filter((x) => x.rule.family === family)) {
      const cat = r.rule.category || "Other";
      byCat.set(cat, [...(byCat.get(cat) ?? []), r]);
    }
    return { family, categories: [...byCat.entries()].sort(([a], [b]) => a.localeCompare(b)) };
  }).filter((g) => g.categories.length);
}

function Source({ p }: { p: Record<string, unknown> }) {
  const link = cellText(p.source_link).trim();
  const evidence = cellText(p.source_evidence).trim();
  if (link)
    return (
      <a href={link} target="_blank" rel="noreferrer noopener">
        ⎘ {link.split("/").filter(Boolean).pop()}
      </a>
    );
  if (evidence)
    return (
      <span title={evidence}>{evidence.length > 42 ? `${evidence.slice(0, 42)}…` : evidence}</span>
    );
  return <span className="rm-orphan">⚠ No source</span>;
}

export function RulesGrid({
  projectId,
  base,
  org: orgParam,
  onOpen,
  onAdd,
}: {
  projectId?: string;
  base: string;
  /** From the Organisations "N rules" button (?org=): only that org's rules. */
  org?: string;
  onOpen: (entryId: string) => void;
  onAdd: () => void;
}) {
  const list = useQuery<{ items: RuleSummary[] }, ApiError>(rulesQuery(projectId));
  const entries = useList<MasterEntry, ApiError>({
    resource: entriesResource("RULES"),
    pagination: { mode: "off" },
    meta: { query: scopeQuery(projectId) },
  });
  const [chip, setChip] = useState<Chip | null>(null);
  const [showRetired, setShowRetired] = useState(true);
  const [search, setSearch] = useState("");
  const [org, setOrg] = useState(orgParam ?? "");
  const [closed, setClosed] = useState<Set<string>>(new Set());
  const [menuRow, setMenuRow] = useState<string | null>(null);

  const rows = useMemo<RuleRow[]>(() => {
    const byId = new Map((entries.result.data ?? []).map((e) => [e.id, e]));
    return (list.data?.items ?? []).map((rule) => ({ rule, entry: byId.get(rule.entry_id) }));
  }, [list.data, entries.result.data]);
  const count = (c: Chip) =>
    c === "All" ? rows.length : rows.filter((r) => r.rule.lifecycle === c).length;
  const active = chip ?? (count("Active") ? "Active" : "All");

  const shown = useMemo(() => {
    const needle = search.trim().toLowerCase();
    return rows.filter(
      ({ rule, entry }) =>
        (active === "All" || rule.lifecycle === active) &&
        (showRetired || rule.lifecycle !== "Retired") &&
        (!org || (entry !== undefined && ruleOfOrg(entry, org))) &&
        (!needle ||
          JSON.stringify([rule, entry?.payload ?? {}])
            .toLowerCase()
            .includes(needle)),
    );
  }, [rows, active, showRetired, org, search]);
  const groups = useMemo(() => groupRules(shown), [shown]);
  const toggle = (key: string) =>
    setClosed((s) => {
      const next = new Set(s);
      if (next.has(key)) next.delete(key);
      else next.add(key);
      return next;
    });

  if (list.isLoading || entries.query.isLoading) return <LoadingState />;
  if (list.isError) return <ApiErrorState error={list.error} onRetry={() => list.refetch()} />;

  let empty = "";
  if (!rows.length) empty = "No rules yet. Right-click to add one.";
  else if (!shown.length && active === "Active" && !count("Active"))
    empty = `No active rules - ${count("Draft")} drafts wait in Review.`;
  else if (!shown.length) empty = "No matching rules.";

  const ruleRow = ({ rule, entry }: RuleRow) => {
    const p = entry?.payload ?? {};
    const cond = (p.condition as ConditionRow[] | undefined) ?? [];
    const review = cellText(p.review_date).trim();
    const status = rule.lifecycle.toLowerCase();
    const open = () => onOpen(rule.entry_id);
    const retiredReason = cellText(p.retired_reason).trim();
    return (
      <tr
        key={rule.entry_id}
        className={rule.lifecycle === "Retired" ? "rm-ret" : undefined}
        onContextMenu={() => setMenuRow(rule.entry_id)}
      >
        <td>
          <button type="button" className="rm-id" title="Open rule editor" onClick={open}>
            {rule.stable_id}
          </button>
        </td>
        <td className="rm-name" onDoubleClick={open}>
          <b>{rule.name}</b>
        </td>
        <td>
          <span
            className={`rm-pill rm-pill-${status}`}
            title={
              rule.lifecycle === "Retired" && retiredReason
                ? `Retired: ${retiredReason}`
                : undefined
            }
          >
            {rule.lifecycle}
          </span>
        </td>
        <td className="rx-mut" onDoubleClick={open}>
          {cellText(p.intent) || "—"}
        </td>
        <td onDoubleClick={open}>
          {cond.length ? (
            <div className="rm-cond">
              {cond.map((c, i) => (
                <div key={i}>
                  <b>{i === 0 ? "IF" : c.join}</b> {c.field} <b>{c.op}</b> {c.value}
                </div>
              ))}
              {cond.length > 2 && (
                <span className="rm-warn">⚠ Long condition: split this rule</span>
              )}
            </div>
          ) : (
            "—"
          )}
        </td>
        <td onDoubleClick={open}>
          {cellText(p.action) ? <span className="rm-act">{cellText(p.action)}</span> : "—"}
        </td>
        <td onDoubleClick={open}>
          <Source p={p} />
        </td>
        <td onDoubleClick={open}>
          {rule.owner || <span className="rm-orphan">⚠ No owner</span>}
          <small
            className="rm-ver"
            title={
              rule.version > 1 ? `Previous versions: ${rule.version - 1}` : "No previous versions"
            }
          >
            {rule.version_label || "v1"} ⟲ {rule.version}
          </small>
        </td>
        <td onDoubleClick={open}>
          {review ? dateText(review) : "—"}
          {reviewText(rule.review_state, rule.review_days) && (
            <small className={rule.review_state === "overdue" ? "rm-over" : "rm-soon"}>
              {reviewText(rule.review_state, rule.review_days)}
            </small>
          )}
        </td>
        <td>
          {(rule.used_by ?? []).map((s) => (
            <Link key={s} className="rm-sk" href={`${base}/skills`}>
              {s}
            </Link>
          ))}
        </td>
      </tr>
    );
  };

  const menu = {
    items: [
      { key: "add", label: "Add rule" },
      ...(menuRow ? [{ key: "open", label: "Open rule" }] : []),
    ],
    onClick: ({ key }: { key: string }) => {
      if (key === "add") onAdd();
      else if (menuRow) onOpen(menuRow);
    },
  };

  return (
    <>
      <div className="rm-opts">
        <div className="rm-seg" role="group" aria-label="Rule status">
          {CHIPS.map((c) => (
            <button
              key={c}
              type="button"
              className={active === c ? "on" : ""}
              aria-pressed={active === c}
              onClick={() => setChip(c)}
            >
              {c}
              <i>{count(c)}</i>
            </button>
          ))}
        </div>
        <Checkbox checked={showRetired} onChange={(e) => setShowRetired(e.target.checked)}>
          Show retired (greyed)
        </Checkbox>
        <span className="rm-group">
          Group by: <b>Family</b> › <b>Category</b>
        </span>
        <button type="button" className="rx-link" onClick={() => setClosed(new Set())}>
          Expand all
        </button>
        <button
          type="button"
          className="rx-link"
          onClick={() =>
            setClosed(
              new Set(
                groups.flatMap((g) => [g.family, ...g.categories.map(([c]) => `${g.family}/${c}`)]),
              ),
            )
          }
        >
          Collapse all
        </button>
        {org && (
          <Tag
            closable
            onClose={() => setOrg("")}
            closeIcon={<span aria-label="Show every org">×</span>}
          >
            Organisation {org}
          </Tag>
        )}
        <Input
          allowClear
          className="rm-search"
          placeholder="Search rules"
          aria-label="Search rules"
          value={search}
          onChange={(e) => setSearch(e.target.value)}
          style={{ width: 220 }}
        />
      </div>
      <p className="ms-note rm-note">
        <span>✎ Double-click to edit · Edits save as a new version · Right-click to add rows</span>
        <span>10 fixed columns · Family and Category are the groups</span>
      </p>
      <Dropdown menu={menu} trigger={["contextMenu"]} onOpenChange={(o) => !o && setMenuRow(null)}>
        <div className="rm-gridcard">
          {empty ? (
            <p className="rx-pad rx-mut">{empty}</p>
          ) : (
            <div className="rm-scroll">
              <table className="rm-t" aria-label="Rules">
                <thead>
                  <tr>
                    {COLUMNS.map((c) => (
                      <th key={c}>{c}</th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {groups.map((g) => {
                    const n = g.categories.reduce((k, [, r]) => k + r.length, 0);
                    return [
                      <tr key={g.family} className="rm-g1">
                        <td colSpan={COLUMNS.length}>
                          <button
                            type="button"
                            aria-expanded={!closed.has(g.family)}
                            onClick={() => toggle(g.family)}
                          >
                            {closed.has(g.family) ? "▸" : "▾"} <FamilyChip family={g.family} /> {n}{" "}
                            rule{n === 1 ? "" : "s"}
                          </button>
                        </td>
                      </tr>,
                      ...(closed.has(g.family)
                        ? []
                        : g.categories.flatMap(([cat, catRows]) => {
                            const key = `${g.family}/${cat}`;
                            return [
                              <tr key={key} className="rm-g2">
                                <td colSpan={COLUMNS.length}>
                                  <button
                                    type="button"
                                    aria-expanded={!closed.has(key)}
                                    onClick={() => toggle(key)}
                                  >
                                    {closed.has(key) ? "▸" : "▾"} {cat} <i>{catRows.length}</i>
                                  </button>
                                </td>
                              </tr>,
                              ...(closed.has(key) ? [] : catRows.map(ruleRow)),
                            ];
                          })),
                    ];
                  })}
                </tbody>
              </table>
            </div>
          )}
        </div>
      </Dropdown>
    </>
  );
}
