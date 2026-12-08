"use client";

import { IconChevronRight } from "@tabler/icons-react";
import { useList } from "@refinedev/core";
import { useMemo, useRef, useState } from "react";

import type { MasterEntry, MasterTypeInfo } from "@/contracts";
import type { ApiError } from "@/providers/data-provider";

import { chips } from "./grid-tools";
import { ImportButton } from "./import-rows";
import { MasterGridPanel } from "./master-grid-panel";
import { cellText, entriesResource, scopeQuery } from "./masters-api";

const KINDS = { Agents: "Agent", Assistants: "Assistant" } as const;
type KindToggle = keyof typeof KINDS;
const isKind = (t: string): t is KindToggle => t in KINDS;
const kindOf = (e: MasterEntry) => cellText(e.payload.kind) || "Agent";
/** The chip of the tools with no category (#1470, DIG-32), so every tool is in at least one chip. */
export const UNCATEGORISED = "Uncategorised";
const categoriesOf = (e: MasterEntry) => {
  const c = chips(cellText(e.payload.category));
  return c.length ? c : [UNCATEGORISED];
};
/** How the Tool Factory total splits: the menu badge's title and the line above the grid say the same. */
export const toolFactorySplit = (tools: number, agents: number) =>
  `${tools} ${tools === 1 ? "tool" : "tools"} · ${agents} ${agents === 1 ? "agent or assistant" : "agents and assistants"}`;

/**
 * Tool Factory (#783, #972 PR 3 after the approved toggle row): one A-Z row of toggles with counts. Agents and
 * Assistants show the Agents master by its `kind`; every other toggle is a Tooling category. The two groups
 * don't mix: picking one clears the other. Import (#784) is pinned right of the row.
 */
export function ToolFactory({
  tools,
  agents,
  projectId,
}: {
  tools?: MasterTypeInfo;
  agents?: MasterTypeInfo;
  projectId?: string;
}) {
  const [picked, setPicked] = useState<string[]>([]);
  const row = useRef<HTMLDivElement>(null);
  const query = { pagination: { mode: "off" as const }, meta: { query: scopeQuery(projectId) } };
  const tooling = useList<MasterEntry, ApiError>({
    resource: entriesResource("TOOLING"),
    ...query,
  });
  const agentRows = useList<MasterEntry, ApiError>({
    resource: entriesResource("AGENTS"),
    ...query,
    queryOptions: { enabled: !!agents },
  });

  const toggles = useMemo(() => {
    const counts = new Map<string, number>();
    if (tools)
      for (const e of tooling.result.data ?? [])
        for (const c of categoriesOf(e)) counts.set(c, (counts.get(c) ?? 0) + 1);
    if (agents)
      for (const [toggle, kind] of Object.entries(KINDS))
        counts.set(toggle, (agentRows.result.data ?? []).filter((e) => kindOf(e) === kind).length);
    return [...counts].sort((a, b) => a[0].localeCompare(b[0]));
  }, [tools, agents, tooling.result.data, agentRows.result.data]);

  const kinds = picked.filter(isKind);
  const showAgents = !!agents && (kinds.length > 0 || !tools);
  const toggle = (t: string) =>
    setPicked(
      (p) =>
        p.includes(t) ? p.filter((x) => x !== t) : [...p.filter((x) => isKind(x) === isKind(t)), t], // a kind clears categories, and back
    );
  const toolFilter = useMemo(
    () => (e: MasterEntry) => !picked.length || categoriesOf(e).some((c) => picked.includes(c)),
    [picked],
  );
  const kindFilter = useMemo(
    () => (e: MasterEntry) => !kinds.length || kinds.some((k) => KINDS[k] === kindOf(e)),
    [kinds],
  );
  const single = kinds.length === 1 ? kinds[0] : undefined;
  const nTools = tooling.result.data?.length;
  const nAgents = agentRows.result.data?.length;
  // The menu badge counts both masters; this line says how, so 181 vs "173 of 173 rows" is not a mystery.
  const summary =
    tools && agents && nTools !== undefined && nAgents !== undefined
      ? `${nTools + nAgents} entries: ${toolFactorySplit(nTools, nAgents)}`
      : undefined;

  return (
    <>
      <div className="kind-row">
        <div ref={row} className="kind-seg" role="group" aria-label="Tool Factory">
          {toggles.map(([t, n]) => (
            <button
              key={t}
              type="button"
              aria-pressed={picked.includes(t)}
              className={picked.includes(t) ? "on" : ""}
              onClick={() => toggle(t)}
            >
              <span>{t}</span>
              <small>{n}</small>
            </button>
          ))}
        </div>
        <button
          type="button"
          className="kind-more"
          aria-label="Scroll the toggles"
          onClick={() => row.current?.scrollBy({ left: 240, behavior: "smooth" })}
        >
          <IconChevronRight size={16} aria-hidden />
        </button>
        {agents && (
          <ImportButton
            master="AGENTS"
            kind={single === "Assistants" ? "Assistant" : "Agent"}
            projectId={projectId}
          />
        )}
      </div>
      {summary && (
        <p className="tf-summary" role="status">
          {summary}
        </p>
      )}
      {showAgents && agents ? (
        <MasterGridPanel
          key={`agents-${kinds.join("+")}`}
          info={agents}
          projectId={projectId}
          rowFilter={kindFilter}
          defaults={{ kind: single ? KINDS[single] : "Agent" }}
          label={single ?? "Agents and Assistants"}
        />
      ) : tools ? (
        <MasterGridPanel
          key="tools"
          info={tools}
          projectId={projectId}
          rowFilter={toolFilter}
          label="Tools"
        />
      ) : null}
    </>
  );
}
