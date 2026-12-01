"use client";

// Admin · System Settings (#1235): the UI team's wireframe table, saved for the whole tenant through the API
// instead of browser storage. Seven fixed columns with a field-guide tooltip on each header, search, double-click
// to edit, right-click to add or delete rows, a save bar and an "Apply N changes" dialog that lists old → new.
// Nothing is stored until Apply; Discard drops every pending change. Values are stored and shown, never acted on.

import { useCustomMutation, useOne } from "@refinedev/core";
import {
  AllCommunityModule,
  ModuleRegistry,
  colorSchemeDark,
  themeQuartz,
  type CellEditRequestEvent,
  type ColDef,
} from "ag-grid-community";
import { AgGridReact } from "ag-grid-react";
import { Button, Flex, Input, InputNumber, Modal, Typography, message } from "antd";
import { useMemo, useRef, useState, type MouseEvent as ReactMouseEvent } from "react";

import { useAdminTheme } from "@/components/shell/admin-theme";
import { PageHead } from "@/components/shell/page-head";
import { ApiErrorState, Banner, LoadingState } from "@/components/ui-kit";
import type { SettingRow, SystemSettingsView } from "@/contracts";
import { ifMatch, type ApiError } from "@/providers/data-provider";

import {
  COLUMNS,
  ID,
  MAX_ADD,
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
  type Field,
} from "./settings-api";
import "./settings.css";

ModuleRegistry.registerModules([AllCommunityModule]);

const BASE = {
  fontSize: 13,
  headerFontSize: 12,
  headerFontWeight: 600,
  rowVerticalPaddingScale: 1.2,
};
const light = themeQuartz.withParams({
  ...BASE,
  accentColor: "#006c99",
  backgroundColor: "#ffffff",
  headerBackgroundColor: "#f5f8fd",
  borderColor: "#dce3ee",
});
const dark = themeQuartz.withPart(colorSchemeDark).withParams({
  ...BASE,
  accentColor: "#5b83f2",
  backgroundColor: "#101e32",
  foregroundColor: "#e6edf7",
  headerBackgroundColor: "#142540",
  chromeBackgroundColor: "#142540",
  borderColor: "#22395c",
});

type Menu = { x: number; y: number; row?: SettingRow; header?: boolean };

export function SettingsScreen() {
  const isDark = useAdminTheme() === "dark";
  const [messages, holder] = message.useMessage();
  const { result: view, query } = useOne<SystemSettingsView, ApiError>({
    resource: RESOURCE,
    id: ID,
  });
  const { mutateAsync, mutation } = useCustomMutation<SystemSettingsView, ApiError>();
  const saved = useMemo(() => view?.rows ?? [], [view]);
  // Pending edits; null = none, so the table shows the server rows (and every reload of them).
  const [edits, setEdits] = useState<SettingRow[] | null>(null);
  const draft = edits ?? saved;
  const [search, setSearch] = useState("");
  const [menu, setMenu] = useState<Menu | null>(null);
  const [addCount, setAddCount] = useState(1);
  const [selected, setSelected] = useState<string[]>([]);
  const [preview, setPreview] = useState(false);
  const [saveError, setSaveError] = useState<ApiError | null>(null);
  const grid = useRef<AgGridReact<SettingRow>>(null);

  const pending = useMemo(() => changes(saved, draft), [saved, draft]);
  const shown = useMemo(() => draft.filter((r) => matches(r, search)), [draft, search]);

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
        cellEditorParams: { maxLength: c.field === "value" ? 2000 : 200, rows: 6, cols: 40 },
        tooltipField: c.field,
        wrapText: true,
        autoHeight: true,
        sortable: false,
        resizable: true,
        suppressMovable: true,
        minWidth: i === 0 ? 120 : 110,
        flex: c.field === "value" || c.field === "setting" ? 2 : 1,
        pinned: i === 0 ? ("left" as const) : undefined,
      })),
    [],
  );

  if (query.isLoading) return <LoadingState />;
  if (query.error && !view)
    return <ApiErrorState error={query.error} onRetry={() => query.refetch()} />;
  if (!view) return <LoadingState />;

  const edit = (e: CellEditRequestEvent<SettingRow>) => {
    const field = e.colDef.field as Field;
    const value = String(e.newValue ?? "").trim();
    setEdits((current) =>
      (current ?? saved).map((r) => (r.id === e.data.id ? { ...r, [field]: value } : r)),
    );
  };
  const add = (n: number) => {
    setMenu(null);
    const count = Math.max(1, Math.min(MAX_ADD, Math.floor(n) || 1, MAX_ROWS - draft.length));
    if (draft.length >= MAX_ROWS) return void messages.error(`At most ${MAX_ROWS} ${NOUN}`);
    setSearch("");
    setEdits((current) => [...(current ?? saved), ...Array.from({ length: count }, newRow)]);
    messages.info(`${count} row${count > 1 ? "s" : ""} added. Double-click a cell to fill it.`);
  };
  const remove = (ids: string[]) => {
    setMenu(null);
    setEdits((current) => (current ?? saved).filter((r) => !ids.includes(r.id)));
    setSelected([]);
  };
  const discard = () => {
    setEdits(null);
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
      await query.refetch(); // renews the ETag and the server's Updated dates
      setEdits(null); // the table shows the saved rows again
      messages.success(`${pending.length} change${pending.length > 1 ? "s" : ""} applied.`);
    } catch (e) {
      setPreview(false);
      setSaveError(e as ApiError);
    }
  };
  const contextMenu = (e: ReactMouseEvent) => {
    const target = e.target as HTMLElement;
    const rowId = target.closest(".ag-row")?.getAttribute("row-id");
    const onHeader = !!target.closest(".ag-header-cell");
    if (!rowId && !onHeader && !target.closest(".ag-root")) return;
    e.preventDefault();
    setAddCount(1);
    setMenu({
      x: Math.min(e.clientX, window.innerWidth - 230),
      y: Math.min(e.clientY, window.innerHeight - 140),
      row: rowId ? draft.find((r) => r.id === rowId) : undefined,
      header: onHeader && !rowId,
    });
  };

  return (
    <PageHead
      kicker="Admin"
      title={SECTION}
      hint={SUMMARY}
      footer={{
        status: view.is_default ? "Default settings · not saved yet" : "Saved for this tenant",
        action: null,
      }}
    >
      <Flex vertical gap={12} className="set-screen" onClick={() => setMenu(null)}>
        {holder}
        {saveError?.statusCode === 412 && (
          <Banner
            type="info"
            showIcon
            message="These settings were changed by someone else"
            description="Reload to see the current settings, then make your change again."
            action={
              <Button
                size="small"
                type="primary"
                onClick={() => {
                  setSaveError(null);
                  setEdits(null); // drop the stale edits; the current rows load
                  void query.refetch();
                }}
              >
                Reload
              </Button>
            }
          />
        )}
        {saveError && saveError.statusCode !== 412 && <ApiErrorState error={saveError} />}
        <Input.Search
          allowClear
          placeholder={`Search ${NOUN}…`}
          aria-label={`Search ${NOUN}`}
          value={search}
          onChange={(e) => setSearch(e.target.value)}
          style={{ maxWidth: 420 }}
        />
        {pending.length > 0 && (
          <div className="set-savebar" role="status">
            <span>
              {pending.length} unsaved change{pending.length > 1 ? "s" : ""} in {SECTION}
            </span>
            <Button type="primary" size="small" onClick={() => setPreview(true)}>
              Save
            </Button>
            <Button size="small" onClick={discard}>
              Discard
            </Button>
          </div>
        )}
        <div className="set-tools">
          <span>
            {shown.length} of {draft.length} {NOUN}
          </span>
          {selected.length > 0 && (
            <Button danger size="small" onClick={() => remove(selected)}>
              Delete selected ({selected.length})
            </Button>
          )}
        </div>
        <div className="set-note">
          <span>✎ Double-click to edit · Changes apply to the whole workspace</span>
          <span>{COLUMNS.length} fixed columns</span>
        </div>
        <div className="set-grid" onContextMenu={contextMenu}>
          <AgGridReact<SettingRow>
            ref={grid}
            theme={isDark ? dark : light}
            rowData={shown}
            columnDefs={columns}
            getRowId={(p) => p.data.id}
            readOnlyEdit
            onCellEditRequest={edit}
            stopEditingWhenCellsLoseFocus
            rowSelection={{ mode: "multiRow", enableClickSelection: false, selectAll: "filtered" }}
            selectionColumnDef={{
              pinned: "left",
              width: 48,
              minWidth: 48,
              maxWidth: 48,
              resizable: false,
            }}
            onSelectionChanged={(e) => setSelected(e.api.getSelectedRows().map((r) => r.id))}
            tooltipShowDelay={300}
            domLayout="autoHeight"
            overlayNoRowsTemplate={emptyText(search, true)}
          />
        </div>
        {menu && (
          <div
            className="set-menu"
            role="menu"
            style={{ left: menu.x, top: menu.y }}
            onClick={(e) => e.stopPropagation()}
          >
            {!menu.header && (
              <div className="set-menu-add">
                <InputNumber
                  min={1}
                  max={MAX_ADD}
                  size="small"
                  aria-label="Rows to add"
                  value={addCount}
                  onChange={(v) => setAddCount(Number(v) || 1)}
                  onPressEnter={() => add(addCount)}
                />
                <Button type="primary" size="small" role="menuitem" onClick={() => add(addCount)}>
                  Add {addCount > 1 ? `${addCount} rows` : "row"}
                </Button>
              </div>
            )}
            {menu.row && (
              <Button danger size="small" role="menuitem" onClick={() => remove([menu.row!.id])}>
                Delete row
              </Button>
            )}
            {menu.header && (
              <Typography.Text type="secondary">
                Fixed column. Can&apos;t be deleted.
              </Typography.Text>
            )}
          </div>
        )}
        <div className="set-footer">
          <span>Hover a header for its description.</span>
          <span>Saved for the whole tenant · Apply to store</span>
        </div>
      </Flex>
      <Modal
        open={preview}
        title={`Apply ${pending.length} change${pending.length > 1 ? "s" : ""} to ${SECTION}?`}
        okText="Apply changes"
        onOk={() => void apply()}
        onCancel={() => setPreview(false)}
        confirmLoading={mutation.isPending}
      >
        <div className="set-preview" aria-label="Changes to apply">
          {pending.map((d, i) => (
            <div className="set-preview-row" key={i}>
              <b>{d.row}</b>
              <span className="set-preview-col">{d.col}</span>
              <span className="set-preview-old">{d.oldV || "(empty)"}</span>
              <span aria-hidden>→</span>
              <span className="set-preview-new">{d.newV || "(empty)"}</span>
            </div>
          ))}
        </div>
      </Modal>
    </PageHead>
  );
}
