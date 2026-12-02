"use client";

// Admin · File Type & Standardization (#1252): the UI team's wireframe table, filled from `GET /admin/filetypes`:
// BAM's 43 file types (the client's masters workbook rows, O-23) with SBAM's loader configuration. Read-only: file
// types are frozen platform data, changed only by a super-admin's workbook import (ADR 0020).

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
import type { FiletypeInfo } from "@/contracts";
import type { ApiError } from "@/providers/data-provider";

import { SortFilter } from "../masters/sort-filter";

export const SECTION = "File Type & Standardization";
const NOUN = "file types";
const SUMMARY = "Accepted file types and the standards they must meet.";

type Key = "id" | "type" | "extension" | "standard" | "ingestion" | "owner" | "status";
export const COLUMNS: { key: Key; header: string; description: string }[] = [
  { key: "id", header: "Type ID", description: "Unique identifier for the file type." },
  { key: "type", header: "File type", description: "Name of the file type." },
  { key: "extension", header: "Extension", description: "File extension, such as .pdf." },
  {
    key: "standard",
    header: "Standard",
    description:
      "Standardization rule applied on upload: the loader that turns it into doc.md and doc.json.",
  },
  { key: "ingestion", header: "Ingestion", description: "How the file type is ingested for RAG." },
  {
    key: "owner",
    header: "Owner",
    description: "Who may change the file type: platform data, a super-admin's workbook.",
  },
  {
    key: "status",
    header: "Status",
    description: "Whether the file type is accepted (enabled for the MVP).",
  },
];
const HEADERS = COLUMNS.map((c) => c.header);

export type Row = Record<Key, string>;

/** "Filetype #7" -> "FT-07". */
const typeId = (label: string) => {
  const n = /(\d+)\s*$/.exec(label)?.[1];
  return n ? `FT-${n.padStart(2, "0")}` : label;
};

export const toRow = (f: FiletypeInfo): Row => ({
  id: typeId(f.row_label),
  type: f.file_format,
  extension: f.extensions.map((e) => (e.startsWith(".") ? e : `.${e}`)).join(", ") || "-",
  standard: f.loader ? `${f.loader} loader → doc.md + doc.json` : "No loader yet",
  ingestion: f.rag_ingestion,
  owner: "Platform",
  status: f.mvp_enabled ? "Active" : "Off",
});

const StatusCell = (p: ICellRendererParams<Row, string>) => <StatusChip value={p.value} />;

export function FiletypesScreen() {
  const isDark = useAdminTheme() === "dark";
  const [search, setSearch] = useState("");
  const { result, query } = useCustom<FiletypeInfo[], ApiError>({
    url: "admin/filetypes",
    method: "get",
  });
  const list = Array.isArray(result.data) ? result.data : undefined; // {} while loading
  const rows = useMemo(() => (list ?? []).map(toRow), [list]);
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
        minWidth: c.key === "ingestion" || c.key === "standard" ? 220 : 110,
        flex: c.key === "ingestion" || c.key === "type" ? 2 : 1,
        pinned: i === 0 ? ("left" as const) : undefined,
      })),
    [],
  );

  if (query.isLoading) return <LoadingState />;
  if (query.error && !rows.length)
    return <ApiErrorState error={query.error} onRetry={() => query.refetch()} />;

  return (
    <PageHead kicker="Admin" title={SECTION} hint={SUMMARY}>
      <div className="adm-sheet">
        <div className="toolbar">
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
            Read-only · frozen platform data · changed by a super-admin&apos;s workbook import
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
        <SheetFooter right="Preview only · owner sign-off required to publish" />
      </div>
    </PageHead>
  );
}
