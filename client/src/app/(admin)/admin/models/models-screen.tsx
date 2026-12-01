"use client";

// Admin · Model Switching (#1243): the UI team's wireframe table, filled from `GET /admin/models`: each of BAM's LLM
// task slots (Bifrost aliases) with its primary (the default) and its fallback model under the current provider mode
// (LLM_PROVIDER). Read-only: switching a model means regenerating Bifrost's config (compose/bifrost/README.md).

import { useCustom } from "@refinedev/core";
import type { ColDef, ICellRendererParams } from "ag-grid-community";
import { AgGridReact } from "ag-grid-react";
import { useMemo, useState } from "react";

import {
  HEADER_HEIGHT,
  ROW_HEIGHT,
  SheetFooter,
  SheetSearch,
  StatusChip,
  rowMatches,
  searchWords,
  sheetDark,
  sheetLight,
  type SheetRow,
} from "@/components/admin-sheet";
import { useAdminTheme } from "@/components/shell/admin-theme";
import { PageHead } from "@/components/shell/page-head";
import { ApiErrorState, LoadingState } from "@/components/ui-kit";
import type { LlmSlotModel, LlmSlotsView } from "@/contracts";
import type { ApiError } from "@/providers/data-provider";

import { SortFilter } from "../masters/sort-filter";

export const SECTION = "Model Switching";
const NOUN = "models";
const SUMMARY = "Which model serves which slot, routed through the Bifrost gateway.";
const MODE_TEXT = { mock: "Mock (synthetic answers)", bifrost: "OpenRouter", openai: "OpenAI" };

type Key = "id" | "model" | "provider" | "tier" | "use" | "default" | "status";
export const COLUMNS: { key: Key; header: string; description: string }[] = [
  { key: "id", header: "Model ID", description: "Unique identifier for the model entry." },
  { key: "model", header: "Model", description: "Model name shown when switching." },
  { key: "provider", header: "Provider", description: "Provider serving the model." },
  { key: "tier", header: "Tier", description: "Cost or capability tier." },
  {
    key: "use",
    header: "Use case",
    description: "Workflow the model is used for: the task slot and what it does.",
  },
  {
    key: "default",
    header: "Default",
    description: "Yes for the slot's primary model; No for its fallback.",
  },
  { key: "status", header: "Status", description: "Whether the model is available." },
];
const HEADERS = COLUMNS.map((c) => c.header);

export type Row = Record<Key, string>;
export const toRow = (m: LlmSlotModel): Row => ({
  id: m.id,
  model: m.model,
  provider: m.provider,
  tier: m.tier,
  use: `${m.slot} · ${m.use}`,
  default: m.role === "primary" ? "Yes" : "No (fallback)",
  status: m.status,
});

const StatusCell = (p: ICellRendererParams<Row, string>) => <StatusChip value={p.value} />;

export function ModelsScreen() {
  const isDark = useAdminTheme() === "dark";
  const [search, setSearch] = useState("");
  const { result, query } = useCustom<LlmSlotsView, ApiError>({
    url: "admin/models",
    method: "get",
  });
  const view = Array.isArray(result.data?.rows) ? result.data : undefined; // {} while loading
  const rows = useMemo(() => (view ? view.rows.map(toRow) : []), [view]);
  const sheetRows = useMemo<SheetRow[]>(
    () => rows.map((r) => ({ id: r.id, values: COLUMNS.map((c) => r[c.key]) })),
    [rows],
  );
  const shown = useMemo(() => {
    const w = searchWords(search);
    return w.length ? rows.filter((_, i) => rowMatches(sheetRows[i]!, w)) : rows;
  }, [rows, sheetRows, search]);
  const columns = useMemo<ColDef<Row>[]>(
    () =>
      COLUMNS.map((c, i) => ({
        colId: c.key,
        field: c.key,
        headerName: c.header,
        headerTooltip: c.description,
        cellRenderer: c.key === "status" ? StatusCell : undefined,
        tooltipField: c.key,
        filter: SortFilter,
        sortable: false,
        resizable: true,
        suppressMovable: true,
        wrapText: true,
        autoHeight: true,
        minWidth: c.key === "use" ? 260 : 120,
        flex: c.key === "use" ? 3 : c.key === "model" ? 2 : 1,
        pinned: i === 0 ? ("left" as const) : undefined,
      })),
    [],
  );

  if (query.isLoading) return <LoadingState />;
  if (query.error && !view)
    return <ApiErrorState error={query.error} onRetry={() => query.refetch()} />;

  return (
    <PageHead kicker="Admin" title={SECTION} hint={SUMMARY}>
      <div className="adm-sheet">
        <div className="toolbar">
          {view && (
            <span
              className={`status-chip ${view.mode === "mock" ? "warn" : "on"}`}
              title="LLM_PROVIDER"
            >
              Provider mode: {MODE_TEXT[view.mode]}
            </span>
          )}
          <SheetSearch
            section={SECTION}
            headers={HEADERS}
            rows={sheetRows}
            query={search}
            onQuery={setSearch}
          />
        </div>
        <div className="tools">
          <span>
            {shown.length} of {rows.length} {NOUN}
          </span>
        </div>
        <div className="table-note">
          <span>
            Read-only · each task slot has a primary (default) and a fallback model, routed by
            Bifrost
          </span>
          <span>{COLUMNS.length} fixed columns</span>
        </div>
        <div className="grid">
          <AgGridReact<Row>
            theme={isDark ? sheetDark : sheetLight}
            rowData={shown}
            columnDefs={columns}
            getRowId={(p) => p.data.id}
            rowHeight={ROW_HEIGHT}
            headerHeight={HEADER_HEIGHT}
            tooltipShowDelay={300}
            animateRows={false}
            defaultColDef={{ suppressMovable: true }}
            overlayNoRowsTemplate={`No matching ${NOUN} - try different words, or clear the search to see everything.`}
          />
        </div>
        <SheetFooter right="Switching a model: regenerate Bifrost's config (compose/bifrost/README.md)" />
      </div>
    </PageHead>
  );
}
