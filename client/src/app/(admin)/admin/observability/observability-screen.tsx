"use client";

// Admin · Observability (#1244): the UI team's wireframe table, filled from `GET /admin/observability`: BAM's real
// signals (tracing, LLM call metering, the audit log, health checks, structured logs, product analytics) with their
// live configuration, then this workspace's LLM usage per task slot. Read-only: alert rules and retention live in
// the deploy config. The header shows how many signals are on, like the wireframe.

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
import type { ObservabilitySignal, ObservabilityView } from "@/contracts";
import type { ApiError } from "@/providers/data-provider";

import { SortFilter } from "../masters/sort-filter";

export const SECTION = "Observability";
const NOUN = "signals";
const SUMMARY = "Signals, alerts and retention for the BuLLM web platform.";

type Key = Exclude<keyof ObservabilitySignal, never>;
export const COLUMNS: { key: Key; header: string; description: string }[] = [
  { key: "id", header: "ID", description: "Unique identifier for the observability signal." },
  { key: "signal", header: "Signal", description: "Name of the signal or alert rule." },
  {
    key: "configuration",
    header: "Configuration",
    description: "How the signal is collected, or when the alert fires.",
  },
  {
    key: "scope",
    header: "Scope",
    description:
      "Where the signal applies: platform-wide, all workspaces, the BuLLM web or this workspace.",
  },
  { key: "owner", header: "Owner", description: "Who is responsible for the signal." },
  {
    key: "updated",
    header: "Updated",
    description: "When the configuration was read (dd-mm-yyyy).",
  },
  { key: "status", header: "Status", description: "Whether the signal is enabled or off." },
];
const HEADERS = COLUMNS.map((c) => c.header);

/** The wireframe's header status: "5 on · 1 paused". */
export const headerStatus = (rows: ObservabilitySignal[]) => {
  const on = rows.filter((r) => r.status === "Enabled").length;
  return `${on} on · ${rows.length - on} off`;
};

const StatusCell = (p: ICellRendererParams<ObservabilitySignal, string>) => (
  <StatusChip value={p.value} />
);

export function ObservabilityScreen() {
  const isDark = useAdminTheme() === "dark";
  const [search, setSearch] = useState("");
  const { result, query } = useCustom<ObservabilityView, ApiError>({
    url: "admin/observability",
    method: "get",
  });
  const view = Array.isArray(result.data?.rows) ? result.data : undefined; // {} while loading
  const rows = useMemo(() => view?.rows ?? [], [view]);
  const sheetRows = useMemo<SheetRow[]>(
    () => rows.map((r) => ({ id: r.id, values: COLUMNS.map((c) => r[c.key]) })),
    [rows],
  );
  const shown = useMemo(() => {
    const w = searchWords(search);
    return w.length ? rows.filter((_, i) => rowMatches(sheetRows[i]!, w)) : rows;
  }, [rows, sheetRows, search]);
  const columns = useMemo<ColDef<ObservabilitySignal>[]>(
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
        minWidth: c.key === "configuration" ? 280 : 110,
        flex: c.key === "configuration" ? 3 : c.key === "signal" ? 2 : 1,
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
          {rows.length > 0 && (
            <span className="status-chip on">Signals · {headerStatus(rows)}</span>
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
            Read-only · live configuration and this workspace&apos;s LLM usage · alert rules live in
            the deploy config
          </span>
          <span>{COLUMNS.length} fixed columns</span>
        </div>
        <div className="grid">
          <AgGridReact<ObservabilitySignal>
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
        <SheetFooter right="Usage from llm_calls (failed attempts count: they were billed)" />
      </div>
    </PageHead>
  );
}
