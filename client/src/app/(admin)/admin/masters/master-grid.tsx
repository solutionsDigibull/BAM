"use client";

// AG Grid Community (MIT) for the four approved masters (#783). Loaded with next/dynamic + ssr:false
// (TD §9.1), like the ISATVON grid. The grid never writes a value itself (readOnlyEdit): a cell edit
// is handed up, saved as a new version, and the row changes only when the server answers.

import {
  CopyOutlined,
  DeleteOutlined,
  DownloadOutlined,
  EditOutlined,
  SafetyCertificateFilled,
} from "@ant-design/icons";
import {
  AllCommunityModule,
  ModuleRegistry,
  colorSchemeDark,
  themeQuartz,
  type CellContextMenuEvent,
  type CellEditRequestEvent,
  type CellKeyDownEvent,
  type ColDef,
  type GetRowIdParams,
  type GridApi,
  type ICellRendererParams,
  type SuppressKeyboardEventParams,
} from "ag-grid-community";
import { AgGridReact, type CustomInnerHeaderProps } from "ag-grid-react";
import { App, Button, Flex, Popconfirm, Tag, Tooltip } from "antd";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { useAdminTheme } from "@/components/shell/admin-theme";
import { StatusPill } from "@/components/ui-kit";
import type { MasterEntry, MasterTypeInfo } from "@/contracts";

import { GridMenu, type MenuAt } from "./grid-menu";
import { SortFilter } from "./sort-filter";
import {
  CHIPS,
  isHidden,
  isUrl,
  LINK_ONLY,
  chips,
  splitTopLevel,
  suppressEnter,
} from "./grid-tools";
import { cellText, STATUS_COLOR } from "./masters-api";
import { downloadTemplate, templateForField, type Template } from "./templates";

ModuleRegistry.registerModules([AllCommunityModule]);

export type GridActions = {
  onEdit: (e: MasterEntry, field: string, value: string) => void;
  onOpen: (e: MasterEntry) => void;
  onRetire: (e: MasterEntry) => void;
  onDuplicate?: (e: MasterEntry) => void;
  /** Add N blank rows (the bulk route); from the row menu. */
  onAddRows?: (n: number) => void;
  /** The ticked rows, for "Retire selected". */
  onSelect?: (rows: MasterEntry[]) => void;
};

// The approved Admin_Masters grid themes (App.tsx), on the Workbench tokens.
const BASE = {
  fontFamily: "inherit",
  fontSize: 14,
  headerFontSize: 13,
  headerFontWeight: 600,
  rowVerticalPaddingScale: 1.2,
};
const light = themeQuartz.withParams({
  ...BASE,
  accentColor: "#006c99",
  backgroundColor: "#ffffff",
  headerBackgroundColor: "#f5f8fd",
  borderColor: "#dce3ee",
  selectedRowBackgroundColor: "rgba(0,108,153,.10)",
  rowHoverColor: "rgba(15,27,45,.04)",
});
const dark = themeQuartz.withPart(colorSchemeDark).withParams({
  ...BASE,
  accentColor: "#5b83f2",
  backgroundColor: "#101e32",
  foregroundColor: "#e6edf7",
  headerBackgroundColor: "#142540",
  chromeBackgroundColor: "#142540",
  borderColor: "#22395c",
  selectedRowBackgroundColor: "rgba(91,131,242,.16)",
  rowHoverColor: "rgba(91,131,242,.07)",
});

// Pinned id and actions columns leave no room on a phone: below this width nothing is pinned.
const NARROW = 640;
function useNarrow() {
  const [narrow, setNarrow] = useState(false);
  useEffect(() => {
    const on = () => setNarrow(window.innerWidth < NARROW);
    on();
    window.addEventListener("resize", on);
    return () => window.removeEventListener("resize", on);
  }, []);
  return narrow;
}

// Enter inside the open editor adds a line (B2); Ctrl/Cmd+Enter saves, which AG Grid does not do itself (B4).
function editKey(p: SuppressKeyboardEventParams<MasterEntry>): boolean {
  if (suppressEnter(p)) return true;
  if (p.editing && p.event.key === "Enter" && (p.event.ctrlKey || p.event.metaKey)) {
    setTimeout(() => p.api.stopEditing(false)); // after this key event, so the editor value is read intact
    return true;
  }
  return false;
}

const CENTER = { display: "flex", alignItems: "center" };

const rowId = (p: GetRowIdParams<MasterEntry>) => p.data.id;

const escape = (s: string) => s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");

/** The search words marked in a text (<mark class="hit">); the text stays text. */
function Marked({ text, words }: { text: string; words: string[] }) {
  if (!words.length) return <>{text}</>;
  const parts = text.split(new RegExp(`(${words.map(escape).join("|")})`, "gi"));
  return (
    <>
      {parts.map((part, i) =>
        i % 2 ? (
          <mark key={i} className="hit">
            {part}
          </mark>
        ) : (
          part
        ),
      )}
    </>
  );
}

/** One item per line (splitTopLevel); an item that is a plain http(s) URL is a link, never javascript:. */
function StackedCell({
  value,
  words = [],
}: ICellRendererParams<MasterEntry> & { words?: string[] }) {
  const items = splitTopLevel(cellText(value));
  if (!items.length) return <span style={{ opacity: 0.5 }}>—</span>;
  return (
    <span className="mg-stack">
      {items.map((item, i) => (
        <span key={i}>
          {isUrl(item) ? (
            <a href={item.trim()} target="_blank" rel="noopener noreferrer">
              <Marked text={item} words={words} />
            </a>
          ) : (
            <Marked text={item} words={words} />
          )}
        </span>
      ))}
    </span>
  );
}

/** An agent's Type as a pill: Internal, External (a stored "Third-party" too) or Proposed. */
export const agentType = (text: string) =>
  /third|external/i.test(text)
    ? "External"
    : /internal/i.test(text)
      ? "Internal"
      : /proposed/i.test(text)
        ? "Proposed"
        : text.trim();
const TYPE_TONE = { Internal: "ok", External: "info", Proposed: "warn" } as const;
function TypeCell({ value }: ICellRendererParams<MasterEntry>) {
  const type = agentType(cellText(value));
  if (!type) return <span style={{ opacity: 0.5 }}>—</span>;
  return (
    <StatusPill tone={TYPE_TONE[type as keyof typeof TYPE_TONE] ?? "muted"}>{type}</StatusPill>
  );
}

function ChipsCell({ value }: ICellRendererParams<MasterEntry>) {
  const items = chips(cellText(value));
  if (!items.length) return <span style={{ opacity: 0.5 }}>—</span>;
  return (
    <Flex gap={4} align="center" style={{ height: "100%" }}>
      {items.map((c) => (
        <Tag key={c} style={{ margin: 0 }}>
          {c}
        </Tag>
      ))}
    </Flex>
  );
}

// A cell is text, never HTML: only a plain http(s) line becomes a link (E3.10-T08).
function LinkCell({ value }: ICellRendererParams<MasterEntry>) {
  const lines = cellText(value).split("\n").filter(Boolean);
  if (!lines.length) return <span style={{ opacity: 0.5 }}>—</span>;
  return (
    <span>
      {lines.map((l, i) => (
        <span key={`${i}-${l}`}>
          {i > 0 && ", "}
          {isUrl(l) ? (
            <a href={l} target="_blank" rel="noopener noreferrer">
              {l}
            </a>
          ) : (
            l
          )}
        </span>
      ))}
    </span>
  );
}

function IdCell({ data, value }: ICellRendererParams<MasterEntry>) {
  const badge = data?.payload.bullm_badge;
  return (
    <Flex gap={6} align="center" style={{ height: "100%" }}>
      <Tag style={{ margin: 0 }}>{cellText(value) || "—"}</Tag>
      {badge ? (
        <Tooltip title={`BuLLM: ${cellText(badge)}`}>
          <SafetyCertificateFilled
            aria-label={`BuLLM ${cellText(badge)}`}
            style={{ color: "#0a7d5a" }}
          />
        </Tooltip>
      ) : null}
    </Flex>
  );
}

function StatusCell({ value }: ICellRendererParams<MasterEntry>) {
  const status = cellText(value) as keyof typeof STATUS_COLOR;
  return <Tag color={STATUS_COLOR[status]}>{status}</Tag>;
}

type Ctx = GridActions;

function ActionsCell({ data, context }: ICellRendererParams<MasterEntry, unknown, Ctx>) {
  if (!data) return null;
  const label = data.stable_id || data.row_label;
  return (
    <Flex gap={2} align="center" style={{ height: "100%" }}>
      <Tooltip title="Edit in the drawer">
        <Button
          size="small"
          type="text"
          icon={<EditOutlined />}
          aria-label={`Edit ${label}`}
          onClick={() => context.onOpen(data)}
        />
      </Tooltip>
      {context.onDuplicate && (
        <Tooltip title="Duplicate">
          <Button
            size="small"
            type="text"
            icon={<CopyOutlined />}
            aria-label={`Duplicate ${label}`}
            onClick={() => context.onDuplicate?.(data)}
          />
        </Tooltip>
      )}
      <Popconfirm
        title={`Retire ${label}?`}
        description="It leaves the list; every earlier version is kept."
        okText="Retire"
        okButtonProps={{ danger: true }}
        onConfirm={() => context.onRetire(data)}
      >
        <Button
          size="small"
          type="text"
          danger
          icon={<DeleteOutlined />}
          aria-label={`Retire ${label}`}
        />
      </Popconfirm>
    </Flex>
  );
}

/**
 * An Organisation column filled by a template list (#784 part 3): its name plus a download of that list as CSV,
 * with the current rows. It is the inner header, so sort, resize and the keyboard stay AG Grid's own.
 */
function TemplateHeader(p: CustomInnerHeaderProps & { list: Template }) {
  const { message } = App.useApp();
  const label = `Download the ${p.list.label} template (CSV) with its current rows`;
  return (
    <span className="tpl-header">
      <span className="tpl-header-name">{p.displayName}</span>
      <button
        type="button"
        className="tpl-download"
        title={label}
        aria-label={label}
        onMouseDown={(e) => e.stopPropagation()}
        onClick={(e) => {
          e.stopPropagation(); // not a sort click
          downloadTemplate(p.list).catch((err: { message?: string }) =>
            message.error(err.message ?? "The template could not be downloaded"),
          );
        }}
      >
        <DownloadOutlined />
      </button>
    </span>
  );
}

export function columnDefs(
  info: MasterTypeInfo,
  narrow: boolean,
  words: string[] = [],
): ColDef<MasterEntry>[] {
  const cols = info.columns.map((c, i): ColDef<MasterEntry> => {
    const isId = i === 0;
    const linkOnly = LINK_ONLY.has(c.field);
    const chipCell = CHIPS.has(c.field);
    const template = info.master_type === "ORGANIZATION" ? templateForField(c.field) : undefined;
    return {
      ...(template && {
        // not "template": that key is AG Grid's own HTML header template
        headerComponentParams: {
          innerHeaderComponent: TemplateHeader,
          innerHeaderComponentParams: { list: template },
        },
      }),
      colId: c.field,
      hide: isHidden(info.master_type, c.field), // not shown in the BuLLM Masters grid (#1354)
      headerName: c.header,
      headerTooltip: c.description || undefined,
      width: isId ? 220 : i === 1 ? 260 : 230,
      minWidth: isId ? 160 : 190,
      pinned: isId && !narrow ? "left" : undefined,
      wrapText: true,
      autoHeight: true,
      sortable: true, // B3
      resizable: true,
      editable: info.editable && !isId && !linkOnly, // the id is the stable key
      cellEditor: "agLargeTextCellEditor",
      cellEditorPopup: true,
      cellEditorParams: { maxLength: 100_000, rows: 8, cols: 50 },
      suppressKeyboardEvent: editKey, // B2, B4
      cellStyle: isId || chipCell ? CENTER : undefined,
      cellRenderer: isId
        ? IdCell
        : info.master_type === "AGENTS" && c.field === "type"
          ? TypeCell
          : linkOnly
            ? LinkCell
            : chipCell
              ? ChipsCell
              : StackedCell,
      cellRendererParams: { words },
      filter: SortFilter,
      valueGetter: (p) => cellText(p.data?.payload[c.field]),
      tooltipValueGetter: (p) => cellText(p.value) || undefined,
    };
  });
  const tail: ColDef<MasterEntry>[] = [
    {
      colId: "status",
      headerName: "Status",
      field: "status",
      width: 150,
      sortable: true,
      filter: true,
      cellStyle: CENTER,
      cellRenderer: StatusCell,
    },
    ...(info.editable
      ? [
          {
            colId: "actions",
            headerName: "Actions",
            width: 130,
            pinned: narrow ? undefined : ("right" as const),
            sortable: false,
            filter: false,
            cellStyle: CENTER,
            cellRenderer: ActionsCell,
          },
        ]
      : []),
  ];
  return [...cols, ...tail];
}

export default function MasterGrid({
  info,
  rows,
  actions,
  singleClick = false,
  reveal = [],
  highlight = "",
  extraColumn,
}: {
  info: MasterTypeInfo;
  rows: MasterEntry[];
  actions: GridActions;
  singleClick?: boolean;
  /** Stable ids just added: the first one is scrolled into view and flashed once it is in the rows. */
  reveal?: string[];
  /** The search, marked in the cells. */
  highlight?: string;
  /** One screen-only column after `after` (or last), e.g. the Organisations rules button. */
  extraColumn?: { after: string; def: ColDef<MasterEntry> };
}) {
  const api = useRef<GridApi<MasterEntry> | null>(null);
  useEffect(() => {
    const node = api.current?.getRowNode(rows.find((r) => r.stable_id === reveal[0])?.id ?? "");
    if (!node) return;
    api.current?.ensureNodeVisible(node, "bottom");
    api.current?.flashCells({ rowNodes: [node] });
  }, [rows, reveal]);
  // Handlers keep their identity across renders, or AG Grid redraws every row on each edit.
  const handlers = useRef(actions);
  useEffect(() => {
    handlers.current = actions;
  }, [actions]);
  const context = useMemo<Ctx>(
    () => ({
      onEdit: (e, f, v) => handlers.current.onEdit(e, f, v),
      onOpen: (e) => handlers.current.onOpen(e),
      onRetire: (e) => handlers.current.onRetire(e),
      onDuplicate: actions.onDuplicate ? (e) => handlers.current.onDuplicate?.(e) : undefined,
    }),
    [actions.onDuplicate],
  );
  const narrow = useNarrow();
  const words = useMemo(() => highlight.toLowerCase().split(/\s+/).filter(Boolean), [highlight]);
  const columns = useMemo(() => {
    const cols = columnDefs(info, narrow, words);
    if (!extraColumn) return cols;
    const at = cols.findIndex((c) => c.colId === extraColumn.after);
    // Pinned like the actions column on a desktop, so it never hides behind a horizontal scroll; never on a phone.
    const def = { ...extraColumn.def, pinned: narrow ? undefined : extraColumn.def.pinned };
    cols.splice(at < 0 ? cols.length : at + 1, 0, def);
    return cols;
  }, [info, narrow, words, extraColumn]);
  const [menu, setMenu] = useState<MenuAt | null>(null);
  const closeMenu = useCallback(() => setMenu(null), []);
  const openRowMenu = (e: CellContextMenuEvent<MasterEntry>) => {
    const ev = e.event as MouseEvent | null;
    if (e.data && ev) setMenu({ x: ev.clientX, y: ev.clientY, entry: e.data });
  };
  // Shift+F10 or the ContextMenu key opens the focused row's menu at its cell (keyboard parity).
  const keyMenu = (e: CellKeyDownEvent<MasterEntry>) => {
    const ev = e.event as KeyboardEvent | null;
    if (!e.data || !ev || !(ev.key === "ContextMenu" || (ev.shiftKey && ev.key === "F10"))) return;
    ev.preventDefault();
    const box = (ev.target as HTMLElement).getBoundingClientRect();
    setMenu({ x: box.left + 8, y: box.bottom, entry: e.data });
  };
  const onEditRequest = (e: CellEditRequestEvent<MasterEntry>) => {
    const field = e.column.getColId();
    if (e.data && cellText(e.oldValue) !== cellText(e.newValue))
      handlers.current.onEdit(e.data, field, cellText(e.newValue));
  };
  const dark_ = useAdminTheme() === "dark";
  return (
    <div
      className="mg-grid"
      data-testid={`master-grid-${info.master_type}`}
      // A header has no menu event with a position in AG Grid Community: catch the native one.
      onContextMenu={(e) => {
        if (!(e.target as HTMLElement).closest(".ag-header-cell")) return;
        e.preventDefault();
        setMenu({ x: e.clientX, y: e.clientY });
      }}
    >
      <AgGridReact<MasterEntry>
        theme={dark_ ? dark : light}
        rowData={rows}
        columnDefs={columns}
        context={context}
        getRowId={rowId}
        readOnlyEdit
        onCellEditRequest={onEditRequest}
        singleClickEdit={singleClick}
        stopEditingWhenCellsLoseFocus
        tooltipShowDelay={400}
        enableCellTextSelection
        ensureDomOrder
        // #784 mui5_t18: on phones the unpinned actions column must stay in the DOM.
        suppressColumnVirtualisation={narrow}
        onGridReady={(e) => (api.current = e.api)}
        rowHeight={64}
        headerHeight={46}
        rowSelection={
          info.editable
            ? { mode: "multiRow", enableClickSelection: false, selectAll: "filtered" }
            : undefined
        }
        selectionColumnDef={{
          width: 48,
          minWidth: 48,
          maxWidth: 48,
          resizable: false,
          pinned: narrow ? undefined : "left",
        }}
        onSelectionChanged={(e) => handlers.current.onSelect?.(e.api.getSelectedRows())}
        preventDefaultOnContextMenu
        onCellContextMenu={openRowMenu}
        onCellKeyDown={keyMenu}
      />
      {menu && (
        <GridMenu
          at={menu}
          master={info.tab}
          editable={info.editable}
          actions={{
            onAddRows: actions.onAddRows && ((n) => handlers.current.onAddRows?.(n)),
            onDuplicate: context.onDuplicate,
            onRetire: context.onRetire,
            onOpen: context.onOpen,
          }}
          onClose={closeMenu}
        />
      )}
    </div>
  );
}
