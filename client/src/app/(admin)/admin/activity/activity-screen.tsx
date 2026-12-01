"use client";

// Admin · Activity (#1253): the wireframe's browser-only edit log. Every Apply in an admin table (System Settings,
// User Management, License & Payments) records one entry per change: Time, Section, Action, Record, Field, Old
// value, New value. Newest first, at most 200, kept in this browser only, read-only. No backend, by design.

import type { ColDef } from "ag-grid-community";
import { AgGridReact } from "ag-grid-react";
import { useEffect, useMemo, useState } from "react";

import {
  ACTIVITY_HEADERS,
  HEADER_HEIGHT,
  ROW_HEIGHT,
  SheetFooter,
  SheetSearch,
  activityKey,
  loadActivity,
  rowMatches,
  searchWords,
  sheetDark,
  sheetLight,
  useActivityOwner,
  type ActivityEntry,
} from "@/components/admin-sheet";
import { useAdminTheme } from "@/components/shell/admin-theme";
import { PageHead } from "@/components/shell/page-head";

import { SortFilter } from "../masters/sort-filter";

export const SECTION = "Activity";
const NOUN = "events";
const SUMMARY =
  "Every save, add and delete made in the admin tables in this browser, newest first. Not a server-side audit log.";

export const DESCRIPTIONS = [
  "When the change happened (dd-mm-yyyy hh:mm).",
  "Admin section the change was made in.",
  "What happened: Edit, Add or Delete.",
  "ID or name of the record that changed.",
  "Column that changed, or (row) for whole-row actions.",
  "Value before the change.",
  "Value after the change.",
];

export function ActivityScreen() {
  const isDark = useAdminTheme() === "dark";
  const [search, setSearch] = useState("");
  const [rows, setRows] = useState<ActivityEntry[]>([]);
  const owner = useActivityOwner();
  // Read after mount (storage is browser-only), and again when another tab logs a change.
  useEffect(() => {
    const read = () => setRows(loadActivity(owner));
    read();
    const onStorage = (e: StorageEvent) => owner && e.key === activityKey(owner) && read();
    window.addEventListener("storage", onStorage);
    window.addEventListener("focus", read);
    return () => {
      window.removeEventListener("storage", onStorage);
      window.removeEventListener("focus", read);
    };
  }, [owner]);
  const shown = useMemo(() => {
    const w = searchWords(search);
    return w.length ? rows.filter((r) => rowMatches(r, w)) : rows;
  }, [rows, search]);
  const columns = useMemo<ColDef<ActivityEntry>[]>(
    () =>
      ACTIVITY_HEADERS.map((header, i) => ({
        colId: String(i),
        headerName: header,
        headerTooltip: DESCRIPTIONS[i],
        valueGetter: (p) => p.data?.values[i] ?? "",
        tooltipValueGetter: (p) => p.data?.values[i] ?? "",
        filter: SortFilter,
        sortable: false,
        resizable: true,
        suppressMovable: true,
        wrapText: true,
        autoHeight: true,
        minWidth: i === 0 ? 150 : 110,
        flex: i >= 5 ? 2 : 1,
        pinned: i === 0 ? ("left" as const) : undefined,
      })),
    [],
  );

  return (
    <PageHead kicker="Admin" title={SECTION} hint={SUMMARY}>
      <div className="adm-sheet">
        <div className="toolbar">
          <SheetSearch
            section={SECTION}
            headers={ACTIVITY_HEADERS}
            rows={rows}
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
          <span>Read-only log · Updates automatically as you work</span>
          <span>{ACTIVITY_HEADERS.length} fixed columns</span>
        </div>
        <div className="grid">
          <AgGridReact<ActivityEntry>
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
                : `No ${NOUN} yet. ${SUMMARY} Make a change in any other section and it appears here.`
            }
          />
        </div>
        <SheetFooter right="Saved in this browser only · No backend connected" />
      </div>
    </PageHead>
  );
}
