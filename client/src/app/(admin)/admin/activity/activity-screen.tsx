"use client";

// Admin · Activity (#1253, DIG-41): the tenant's server-side audit log, newest first. Every admin action the API
// records (projects created, renamed, archived; users invited and their roles changed; settings and licences
// saved...) shows who did it, what changed and when: Time, By, Section, Action, Record, Field, Old value, New value.
// The API returns only this tenant's entries (GET /admin/audit). Read-only. Pages of 100; "Load older" fetches the
// next page. It replaces the earlier browser-only log, which showed nothing done in another browser or by
// another admin.

import { useCustom } from "@refinedev/core";
import type { ColDef } from "ag-grid-community";
import { AgGridReact } from "ag-grid-react";
import { useMemo, useState } from "react";

import type { AuditEntry, TenantUser } from "@/contracts";
import type { ApiError } from "@/providers/data-provider";
import {
  HEADER_HEIGHT,
  ROW_HEIGHT,
  SheetFooter,
  SheetSearch,
  rowMatches,
  searchWords,
  sheetDark,
  sheetLight,
} from "@/components/admin-sheet";
import { useAdminTheme } from "@/components/shell/admin-theme";
import { PageHead } from "@/components/shell/page-head";

import { SortFilter } from "../masters/sort-filter";
import { USERS } from "../users/user-api";
import { AUDIT_HEADERS, auditRows, type AuditRow } from "./audit-rows";

export const SECTION = "Activity";
const NOUN = "events";
const PAGE = "100";
const SUMMARY =
  "Every change an admin or the system made in this organisation, newest first: who did it, what changed and when.";

export const DESCRIPTIONS = [
  "When the change happened (dd-mm-yyyy hh:mm).",
  "Who made the change, or System.",
  "Admin section the change was made in.",
  "What happened.",
  "Name or ID of the record that changed.",
  "Field that changed, or (row) for a whole-record action.",
  "Value before the change.",
  "Value after the change.",
];

type AuditPage = { items: AuditEntry[]; next_cursor: string | null };

export function ActivityScreen() {
  const isDark = useAdminTheme() === "dark";
  const [search, setSearch] = useState("");
  // The pages already read (older ones), and the cursor of the page being read now.
  const [older, setOlder] = useState<AuditEntry[]>([]);
  const [cursor, setCursor] = useState<string | undefined>();
  const audit = useCustom<AuditPage, ApiError>({
    url: "admin/audit",
    method: "get",
    config: { query: cursor ? { limit: PAGE, cursor } : { limit: PAGE } },
    errorNotification: false,
  });
  const people = useCustom<{ items: TenantUser[] }, ApiError>({
    url: USERS,
    method: "get",
    config: { query: { limit: PAGE } },
    errorNotification: false,
  });
  const page = audit.result.data;
  const entries = useMemo(() => {
    const seen = new Set<string>();
    return [...older, ...(page?.items ?? [])].filter((e) => !seen.has(e.id) && !!seen.add(e.id));
  }, [older, page]);
  const users = useMemo(() => {
    const list: TenantUser[] = people.result.data?.items ?? [];
    return new Map(list.map((u): [string, TenantUser] => [u.id, u]));
  }, [people.result.data]);
  const rows = useMemo(() => auditRows(entries, users), [entries, users]);
  const shown = useMemo(() => {
    const w = searchWords(search);
    return w.length ? rows.filter((r) => rowMatches(r, w)) : rows;
  }, [rows, search]);
  const columns = useMemo<ColDef<AuditRow>[]>(
    () =>
      AUDIT_HEADERS.map((header, i) => ({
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
        flex: i >= 6 ? 2 : 1,
        pinned: i === 0 ? ("left" as const) : undefined,
      })),
    [],
  );
  const loadOlder = () => {
    if (!page?.next_cursor) return;
    setOlder(entries);
    setCursor(page.next_cursor);
  };
  const failure = audit.query.error;
  const loading = audit.query.isLoading && !entries.length;

  return (
    <PageHead kicker="Admin" title={SECTION} hint={SUMMARY}>
      <div className="adm-sheet">
        <div className="toolbar">
          <SheetSearch
            section={SECTION}
            headers={AUDIT_HEADERS}
            rows={rows}
            query={search}
            onQuery={setSearch}
          />
        </div>
        <div className="tools">
          <span>
            {shown.length} of {rows.length} {NOUN}
          </span>
          {page?.next_cursor && (
            <button
              type="button"
              className="btn"
              disabled={audit.query.isFetching}
              onClick={loadOlder}
            >
              {audit.query.isFetching ? "Loading…" : "Load older"}
            </button>
          )}
        </div>
        <div className="table-note">
          <span>Read-only · From the server&apos;s audit log</span>
          <span>{AUDIT_HEADERS.length} fixed columns</span>
        </div>
        {failure ? (
          <div className="table-note" role="alert">
            <span>
              {failure.statusCode === 403
                ? "You can't see this organisation's activity."
                : `Could not load the activity: ${failure.problem?.detail ?? failure.message ?? "the request failed."}`}
            </span>
            <button type="button" className="btn" onClick={() => void audit.query.refetch()}>
              Retry
            </button>
          </div>
        ) : (
          <div className="grid">
            <AgGridReact<AuditRow>
              theme={isDark ? sheetDark : sheetLight}
              rowData={shown}
              columnDefs={columns}
              getRowId={(p) => p.data.id}
              rowHeight={ROW_HEIGHT}
              headerHeight={HEADER_HEIGHT}
              tooltipShowDelay={300}
              animateRows={false}
              loading={loading}
              defaultColDef={{ suppressMovable: true }}
              overlayNoRowsTemplate={
                search.trim()
                  ? `No matching ${NOUN} - try different words, or clear the search to see everything.`
                  : `No ${NOUN} yet. Create, edit or archive a project, or change a user, and it appears here.`
              }
            />
          </div>
        )}
        <SheetFooter right="From the server's audit log · This organisation only" />
      </div>
    </PageHead>
  );
}
