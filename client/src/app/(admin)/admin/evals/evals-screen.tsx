"use client";

// Admin · Evals (#1245): the UI team's wireframe table, filled from `GET /admin/evals`: one suite per project, its
// Sub-Skills' latest test runs (Promptfoo verdicts on sandbox runs). Read-only. The header shows how many pass.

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
import type { EvalSuite, EvalsView } from "@/contracts";
import type { ApiError } from "@/providers/data-provider";

import { SortFilter } from "../masters/sort-filter";

export const SECTION = "Evals";
const NOUN = "suites";
const SUMMARY = "Evaluation suites and quality gates for BuLLM models and agents.";

type Key = keyof EvalSuite;
export const COLUMNS: { key: Key; header: string; description: string }[] = [
  { key: "id", header: "ID", description: "Unique identifier for the eval suite." },
  {
    key: "suite",
    header: "Suite",
    description: "Name of the evaluation suite: a project's Sub-Skill tests.",
  },
  {
    key: "dataset",
    header: "Model / Dataset",
    description: "What the suite runs against: Sub-Skills and test cases.",
  },
  {
    key: "trigger",
    header: "Trigger",
    description: "When the suite runs: on every build's sandbox run.",
  },
  {
    key: "score",
    header: "Score / Last Result",
    description: "Cases passed over cases run, each Sub-Skill's latest run.",
  },
  { key: "owner", header: "Owner", description: "Who runs the suite." },
  { key: "updated", header: "Updated", description: "Date of the latest run (dd-mm-yyyy)." },
  {
    key: "status",
    header: "Status",
    description: "Passing, Failing, Blocked (no verdict) or Non-certifying (local sandbox).",
  },
];
const HEADERS = COLUMNS.map((c) => c.header);

/** The header status: how many suites pass. */
export const headerStatus = (rows: EvalSuite[]) => {
  const passing = rows.filter((r) => r.status === "Passing").length;
  return `${passing} passing · ${rows.length - passing} not`;
};

const StatusCell = (p: ICellRendererParams<EvalSuite, string>) => <StatusChip value={p.value} />;

export function EvalsScreen() {
  const isDark = useAdminTheme() === "dark";
  const [search, setSearch] = useState("");
  const { result, query } = useCustom<EvalsView, ApiError>({ url: "admin/evals", method: "get" });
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
  const columns = useMemo<ColDef<EvalSuite>[]>(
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
        minWidth: c.key === "suite" ? 240 : 120,
        flex: c.key === "suite" || c.key === "score" ? 2 : 1,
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
          {rows.length > 0 && <span className="status-chip on">Suites · {headerStatus(rows)}</span>}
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
          <span>Read-only · each Sub-Skill counts once, with its latest test run</span>
          <span>{COLUMNS.length} fixed columns</span>
        </div>
        <div className="grid">
          <AgGridReact<EvalSuite>
            theme={isDark ? sheetDark : sheetLight}
            rowData={shown}
            columnDefs={columns}
            getRowId={(p) => p.data.id}
            rowHeight={ROW_HEIGHT}
            headerHeight={HEADER_HEIGHT}
            tooltipShowDelay={300}
            animateRows={false}
            defaultColDef={{ suppressMovable: true }}
            overlayNoRowsTemplate={
              search.trim()
                ? `No matching ${NOUN} - try different words, or clear the search to see everything.`
                : `No ${NOUN} yet. A project's Sub-Skill tests appear here after its first build is tested.`
            }
          />
        </div>
        <SheetFooter right="From test_runs: Promptfoo verdicts on sandbox runs" />
      </div>
    </PageHead>
  );
}
