"use client";

// Admin · Tool Setup & Integrations (#1242): the UI team's wireframe table, filled from BAM's live health checks
// (`GET /preflight`, cached for a minute by the API). Read-only: nothing here changes a connection. A service that
// is down shows what an admin does about it, on hover and under the table.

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
  stamp,
  type SheetRow,
} from "@/components/admin-sheet";
import { useAdminTheme } from "@/components/shell/admin-theme";
import { PageHead } from "@/components/shell/page-head";
import { ApiErrorState, LoadingState } from "@/components/ui-kit";
import type { Preflight } from "@/contracts";
import type { ApiError } from "@/providers/data-provider";

import { SortFilter } from "../masters/sort-filter";

import { COLUMNS, HEADERS, NOUN, SECTION, SUMMARY, rowsOf, type Row } from "./integrations-api";

const StatusCell = (p: ICellRendererParams<Row, string>) => <StatusChip value={p.value} />;

export function IntegrationsScreen() {
  const isDark = useAdminTheme() === "dark";
  const [search, setSearch] = useState("");
  const { result, query } = useCustom<Preflight, ApiError>({ url: "preflight", method: "get" });
  const report = Array.isArray(result.data?.checks) ? result.data : undefined; // {} while loading
  const rows = useMemo(() => (report ? rowsOf(report) : []), [report]);
  const sheetRows = useMemo<SheetRow[]>(
    () => rows.map((r) => ({ id: r.key, values: COLUMNS.map((c) => r[c.key]) })),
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
        tooltipValueGetter: (p) =>
          c.key === "status" && p.data?.fix ? p.data.fix : (p.value as string),
        filter: SortFilter,
        sortable: false,
        resizable: true,
        suppressMovable: true,
        wrapText: true,
        autoHeight: true,
        minWidth: 130,
        flex: c.key === "connection" || c.key === "tool" ? 2 : 1,
        pinned: i === 0 ? ("left" as const) : undefined,
      })),
    [],
  );

  if (query.isLoading) return <LoadingState />;
  if (query.error && !report)
    return <ApiErrorState error={query.error} onRetry={() => query.refetch()} />;
  const problems = rows.filter((r) => r.fix);

  return (
    <PageHead kicker="Admin" title={SECTION} hint={SUMMARY}>
      <div className="adm-sheet">
        <div className="toolbar">
          <button
            type="button"
            className="adm-btn"
            onClick={() => void query.refetch()}
            disabled={query.isFetching}
          >
            {query.isFetching ? "Checking…" : "Check now"}
          </button>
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
          {report && <span>Last checked {stamp(report.checked_at)}</span>}
        </div>
        <div className="table-note">
          <span>
            Read-only · live checks of BAM&apos;s platform services · a project&apos;s own keys are
            set on its Connections screen
          </span>
          <span>{COLUMNS.length} fixed columns</span>
        </div>
        <div className="grid">
          <AgGridReact<Row>
            theme={isDark ? sheetDark : sheetLight}
            rowData={shown}
            columnDefs={columns}
            getRowId={(p) => p.data.key}
            rowHeight={ROW_HEIGHT}
            headerHeight={HEADER_HEIGHT}
            tooltipShowDelay={300}
            animateRows={false}
            defaultColDef={{ suppressMovable: true }}
            overlayNoRowsTemplate={`No matching ${NOUN} - try different words, or clear the search to see everything.`}
          />
        </div>
        {problems.length > 0 && (
          <div className="table-note" role="note" aria-label="What to fix">
            <span>
              {problems.map((p) => (
                <span key={p.key} style={{ display: "block" }}>
                  <b>{p.tool}:</b> {p.fix}
                </span>
              ))}
            </span>
          </div>
        )}
        <SheetFooter right="Checked live by the API every minute · No backend change needed to read" />
      </div>
    </PageHead>
  );
}
