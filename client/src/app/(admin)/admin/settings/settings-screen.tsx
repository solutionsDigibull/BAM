"use client";

// Admin · System Settings (#1235): the UI team's wireframe table, saved for the whole tenant through the API instead
// of browser storage. Built on the shared admin sheet kit (#1237), so it looks exactly like the wireframe: field-guide
// header tooltips, the search panel, double-click to edit, right-click to add or delete rows, a save bar and an
// "Apply N changes" dialog that lists old → new. Nothing is stored until Apply; Discard drops every pending change.

import { useCustomMutation, useOne } from "@refinedev/core";
import type { CellEditRequestEvent, ColDef, ICellRendererParams } from "ag-grid-community";
import { AgGridReact } from "ag-grid-react";
import { useCallback, useMemo, useState } from "react";

import {
  ContextMenu,
  HEADER_HEIGHT,
  Notice,
  PreviewDialog,
  ROW_HEIGHT,
  SaveBar,
  SheetFooter,
  SheetSearch,
  logChanges,
  useActivityOwner,
  StatusChip,
  menuAt,
  sheetDark,
  sheetLight,
  type MenuAt,
  type SheetRow,
} from "@/components/admin-sheet";
import { useAdminTheme } from "@/components/shell/admin-theme";
import { PageHead } from "@/components/shell/page-head";
import { ApiErrorState, Banner, LoadingState } from "@/components/ui-kit";
import type { SettingRow, SystemSettingsView } from "@/contracts";
import { ifMatch, type ApiError } from "@/providers/data-provider";

import { SortFilter } from "../masters/sort-filter";

import {
  COLUMNS,
  ID,
  MAX_ROWS,
  NOUN,
  PATH,
  RESOURCE,
  SECTION,
  SUMMARY,
  changes,
  emptyText,
  matches,
  newRow,
  problems,
  type Field,
} from "./settings-api";

import { EmailDomainPolicy } from "./email-domain-policy";
import { SmtpStatus } from "./smtp-status";

const HEADERS = COLUMNS.map((c) => c.header);
const StatusCell = (p: ICellRendererParams<SettingRow, string>) => <StatusChip value={p.value} />;
type Toast = { text: string; error?: boolean };

export function SettingsScreen({
  showSmtp = false,
  callerEmail,
}: {
  showSmtp?: boolean;
  callerEmail?: string;
}) {
  const isDark = useAdminTheme() === "dark";
  const { result: view, query } = useOne<SystemSettingsView, ApiError>({
    resource: RESOURCE,
    id: ID,
  });
  const { mutateAsync, mutation } = useCustomMutation<SystemSettingsView, ApiError>();
  const activityOwner = useActivityOwner();
  const saved = useMemo(() => view?.rows ?? [], [view]);
  // Pending edits; null = none, so the table shows the server rows (and every reload of them).
  const [edits, setEdits] = useState<SettingRow[] | null>(null);
  const draft = edits ?? saved;
  const [search, setSearch] = useState("");
  const [menu, setMenu] = useState<MenuAt | null>(null);
  const [selected, setSelected] = useState<string[]>([]);
  const [preview, setPreview] = useState(false);
  const [saveError, setSaveError] = useState<ApiError | null>(null);
  const [invalid, setInvalid] = useState<{ row: string; message: string }[]>([]);
  const [toast, setToast] = useState<Toast | null>(null);
  const closeToast = useCallback(() => setToast(null), []);

  const pending = useMemo(() => changes(saved, draft), [saved, draft]);
  const shown = useMemo(() => draft.filter((r) => matches(r, search)), [draft, search]);
  const sheetRows = useMemo<SheetRow[]>(
    () => draft.map((r) => ({ id: r.id, values: COLUMNS.map((c) => r[c.field] ?? "") })),
    [draft],
  );

  const columns = useMemo<ColDef<SettingRow>[]>(
    () =>
      COLUMNS.map((c, i) => ({
        colId: c.field,
        field: c.field,
        headerName: c.header,
        headerTooltip: c.description,
        editable: c.editable,
        cellEditor: "agLargeTextCellEditor",
        cellEditorPopup: true,
        cellEditorParams: { maxLength: c.field === "value" ? 2000 : 200, rows: 8, cols: 45 },
        cellRenderer: c.field === "status" ? StatusCell : undefined,
        tooltipField: c.field,
        filter: SortFilter,
        wrapText: true,
        autoHeight: true,
        sortable: false,
        resizable: true,
        suppressMovable: true,
        minWidth: i === 0 ? 130 : 120,
        flex: c.field === "value" || c.field === "setting" ? 2 : 1,
        pinned: i === 0 ? ("left" as const) : undefined,
      })),
    [],
  );

  const unavailable = query.isLoading ? (
    <LoadingState />
  ) : query.error && !view ? (
    <ApiErrorState error={query.error} onRetry={() => query.refetch()} />
  ) : !view ? (
    <LoadingState />
  ) : null;

  const edit = (e: CellEditRequestEvent<SettingRow>) => {
    const field = e.colDef.field as Field;
    const value = String(e.newValue ?? "").trim();
    setEdits((current) =>
      (current ?? saved).map((r) => (r.id === e.data.id ? { ...r, [field]: value } : r)),
    );
  };
  const add = (n: number) => {
    setMenu(null);
    if (draft.length >= MAX_ROWS)
      return setToast({ text: `At most ${MAX_ROWS} ${NOUN}`, error: true });
    const count = Math.min(n, MAX_ROWS - draft.length);
    setSearch("");
    setEdits((current) => [...(current ?? saved), ...Array.from({ length: count }, newRow)]);
    setToast({
      text: `${count} row${count > 1 ? "s" : ""} added. Double-click a cell to fill it.`,
    });
  };
  const remove = (ids: string[]) => {
    setMenu(null);
    setEdits((current) => (current ?? saved).filter((r) => !ids.includes(r.id)));
    setSelected([]);
  };
  const apply = async () => {
    setSaveError(null);
    try {
      await mutateAsync({
        url: PATH,
        method: "put",
        values: { rows: draft },
        config: { headers: ifMatch(RESOURCE, ID) },
        successNotification: false,
        errorNotification: false,
      });
      setPreview(false);
      logChanges(activityOwner, SECTION, pending); // the wireframe's browser-only Activity log (#1253)
      await query.refetch(); // renews the ETag and the server's Updated dates
      setEdits(null); // the table shows the saved rows again
      setToast({ text: `${pending.length} change${pending.length > 1 ? "s" : ""} applied.` });
    } catch (e) {
      setPreview(false);
      setSaveError(e as ApiError);
    }
  };
  const contextMenu = (e: React.MouseEvent) => {
    const at = menuAt(e);
    if (!at) return;
    e.preventDefault();
    setMenu(at);
  };
  const menuRow = menu?.rowId ? draft.find((r) => r.id === menu.rowId) : undefined;

  return (
    <PageHead kicker="Admin" title={SECTION} hint={SUMMARY}>
      {showSmtp && <SmtpStatus />}
      <EmailDomainPolicy callerEmail={callerEmail} />
      {unavailable ?? (
        <div className="adm-sheet" onClick={() => setMenu(null)}>
          {saveError?.statusCode === 412 && (
            <Banner
              type="info"
              showIcon
              message="These settings were changed by someone else"
              description="Reload to see the current settings, then make your change again."
              action={
                <button
                  type="button"
                  className="adm-btn primary"
                  onClick={() => {
                    setSaveError(null);
                    setEdits(null); // drop the stale edits; the current rows load
                    void query.refetch();
                  }}
                >
                  Reload
                </button>
              }
            />
          )}
          {saveError && saveError.statusCode !== 412 && <ApiErrorState error={saveError} />}
          {invalid.length > 0 && (
            <div role="alert" className="field-error">
              {invalid.map((p) => (
                <p key={p.row}>
                  {p.row}: {p.message}
                </p>
              ))}
            </div>
          )}
          <div className="toolbar">
            <SheetSearch
              section={SECTION}
              headers={HEADERS}
              rows={sheetRows}
              query={search}
              onQuery={setSearch}
            />
          </div>
          <SaveBar
            count={pending.length}
            section={SECTION}
            onSave={() => {
              const found = problems(draft);
              setInvalid(found);
              if (!found.length) setPreview(true);
            }}
            onDiscard={() => {
              setInvalid([]);
              setEdits(null);
            }}
          />
          <div className="tools">
            <span>
              {shown.length} of {draft.length} {NOUN}
            </span>
            {selected.length > 0 && (
              <button type="button" className="adm-btn danger" onClick={() => remove(selected)}>
                Delete selected ({selected.length})
              </button>
            )}
          </div>
          <div className="table-note">
            <span>✎ Double-click to edit · Changes apply to the whole workspace</span>
            <span>{COLUMNS.length} fixed columns</span>
          </div>
          <div className="grid" onContextMenu={contextMenu}>
            <AgGridReact<SettingRow>
              theme={isDark ? sheetDark : sheetLight}
              rowData={shown}
              columnDefs={columns}
              getRowId={(p) => p.data.id}
              readOnlyEdit
              onCellEditRequest={edit}
              stopEditingWhenCellsLoseFocus
              rowSelection={{
                mode: "multiRow",
                enableClickSelection: false,
                selectAll: "filtered",
              }}
              selectionColumnDef={{
                pinned: "left",
                width: 48,
                minWidth: 48,
                maxWidth: 48,
                resizable: false,
              }}
              onSelectionChanged={(e) => setSelected(e.api.getSelectedRows().map((r) => r.id))}
              rowHeight={ROW_HEIGHT}
              headerHeight={HEADER_HEIGHT}
              tooltipShowDelay={300}
              animateRows={false}
              defaultColDef={{ suppressMovable: true }}
              overlayNoRowsTemplate={emptyText(search, true)}
            />
          </div>
          {menu && (
            <ContextMenu
              at={menu}
              addLabel={(n) => `Add ${n > 1 ? `${n} rows` : "row"}`}
              onAdd={add}
              rowItems={
                menuRow && (
                  <button
                    type="button"
                    role="menuitem"
                    className="adm-btn danger"
                    onClick={() => remove([menuRow.id])}
                  >
                    Delete row
                  </button>
                )
              }
              onClose={() => setMenu(null)}
            />
          )}
          <SheetFooter right="Saved for the whole tenant · Apply to store" />
          {preview && (
            <PreviewDialog
              changes={pending}
              section={SECTION}
              busy={mutation.isPending}
              onApply={() => void apply()}
              onCancel={() => setPreview(false)}
            />
          )}
          {toast && <Notice text={toast.text} error={toast.error} onClose={closeToast} />}
        </div>
      )}
    </PageHead>
  );
}
