"use client";

// Admin · User Management (#1237): the UI team's wireframe table (BuLLM Admin, User Management) on BAM's real users
// API. Role and Status are edited in the grid, listed in "Apply N changes" (old → new) and sent one PATCH per user with
// If-Match; the last-admin and self rules refuse before sending, and the API refuses too. Right-click: Add row invites
// a user (Keycloak e-mail), Delete row deactivates or reactivates one. ▸ by a User ID opens Profile and Activity.

import { useCustom, useCustomMutation, useList } from "@refinedev/core";
import type { CellEditRequestEvent, ColDef, ICellRendererParams } from "ag-grid-community";
import { AgGridReact } from "ag-grid-react";
import { useCallback, useMemo, useState } from "react";

import {
  ContextMenu,
  Drawer,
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
  rowMatches,
  searchWords,
  sheetDark,
  sheetLight,
  stamp,
  type MenuAt,
  type SheetRow,
} from "@/components/admin-sheet";
import { useAdminTheme } from "@/components/shell/admin-theme";
import { PageHead } from "@/components/shell/page-head";
import { ApiErrorState, LoadingState } from "@/components/ui-kit";
import type { AuditEntry, Me, TenantUser } from "@/contracts";
import type { ApiError } from "@/providers/data-provider";

import { SortFilter } from "../masters/sort-filter";

import { DeactivateDialog } from "./deactivate-dialog";
import { RemoveDialog } from "./remove-dialog";
import { InviteDialog } from "./invite-dialog";
import {
  PAGE_SIZE,
  USERS,
  ifMatch,
  isActiveAdmin,
  problemCode,
  userLabel,
  userPath,
} from "./user-api";
import {
  COLUMNS,
  HEADERS,
  NOUN,
  ROLE_OPTIONS,
  SECTION,
  SUMMARY,
  cells,
  changes,
  patchOf,
  refusal,
  rolesOf,
  statusOptions,
  type ColumnKey,
  type Edit,
} from "./users-sheet";

type Row = { user: TenantUser; cells: Record<ColumnKey, string> };
type Toast = { text: string; error?: boolean };
const TABS = ["Profile", "Activity"];

function IdCell(p: ICellRendererParams<Row, string> & { onOpen: (u: TenantUser) => void }) {
  if (!p.data) return null;
  const u = p.data.user;
  return (
    <span>
      <button
        type="button"
        className="row-open"
        aria-label={`Details for ${userLabel(u)}`}
        onClick={(e) => {
          e.stopPropagation();
          p.onOpen(u);
        }}
      >
        ▸
      </button>
      {p.value}
    </span>
  );
}

const StatusCell = (p: ICellRendererParams<Row, string>) => <StatusChip value={p.value} />;

export function UsersScreen() {
  const isDark = useAdminTheme() === "dark";
  const [search, setSearch] = useState("");
  const [cursors, setCursors] = useState<string[]>([]);
  const [edits, setEdits] = useState<Map<string, Edit>>(new Map());
  const [menu, setMenu] = useState<MenuAt | null>(null);
  const [preview, setPreview] = useState(false);
  const [applying, setApplying] = useState(false);
  const [toast, setToast] = useState<Toast | null>(null);
  const [inviting, setInviting] = useState(false);
  const [toggling, setToggling] = useState<TenantUser | null>(null);
  const [removing, setRemoving] = useState<TenantUser | null>(null);
  const [detail, setDetail] = useState<{ user: TenantUser; tab: string } | null>(null);
  const { mutateAsync } = useCustomMutation<TenantUser, ApiError>();

  // Cursor pages of 100, oldest first; search works on the page shown (the whole tenant up to 100 users).
  const { result, query } = useList<TenantUser, ApiError>({
    resource: USERS,
    pagination: { mode: "server", pageSize: PAGE_SIZE },
    meta: { cursor: cursors.at(-1) },
  });
  const admins = useCustom<{ items: TenantUser[] }, ApiError>({
    url: USERS,
    method: "get",
    config: { query: { role: "sbam-admin", active: "true", limit: "2" } },
  });
  const me = useCustom<Me, ApiError>({ url: "me", method: "get", errorNotification: false });
  const activityOwner = useActivityOwner();
  const myId = me.result.data?.user?.id;
  const workspace = me.result.data?.tenant?.name ?? "";
  const users = useMemo(() => result.data ?? [], [result.data]);
  const nextCursor = query.data?.cursor?.next as string | undefined;
  const soleAdmin = (admins.result.data?.items ?? []).filter(isActiveAdmin).length <= 1;

  const rows = useMemo<Row[]>(
    () => users.map((u) => ({ user: u, cells: cells(u, workspace, edits.get(u.id)) })),
    [users, workspace, edits],
  );
  const sheetRows = useMemo<SheetRow[]>(
    () => rows.map((r) => ({ id: r.user.id, values: COLUMNS.map((c) => r.cells[c.key]) })),
    [rows],
  );
  const words = searchWords(search);
  const filtered = useMemo(() => {
    const w = searchWords(search);
    return w.length ? rows.filter((_, i) => rowMatches(sheetRows[i]!, w)) : rows;
  }, [rows, sheetRows, search]);
  const pending = useMemo(() => changes(users, edits, workspace), [users, edits, workspace]);
  const notify = useCallback((text: string, error?: boolean) => setToast({ text, error }), []);
  const closeToast = useCallback(() => setToast(null), []);
  const refresh = () => {
    void query.refetch();
    void admins.query.refetch();
  };

  const openDetail = useCallback((u: TenantUser) => setDetail({ user: u, tab: "Profile" }), []);
  const columns = useMemo<ColDef<Row>[]>(
    () =>
      COLUMNS.map((c, i) => ({
        colId: c.key,
        headerName: c.header,
        headerTooltip: c.description,
        valueGetter: (p) => p.data?.cells[c.key] ?? "",
        editable: c.key === "role" || c.key === "status",
        cellEditor: "agSelectCellEditor",
        cellEditorParams:
          c.key === "role"
            ? { values: [...ROLE_OPTIONS] }
            : (p: { data?: Row }) => ({ values: p.data ? statusOptions(p.data.user) : [] }),
        cellRenderer: c.key === "id" ? IdCell : c.key === "status" ? StatusCell : undefined,
        cellRendererParams: c.key === "id" ? { onOpen: openDetail } : undefined,
        tooltipValueGetter: (p) => p.data?.cells[c.key] ?? "",
        filter: SortFilter,
        sortable: false,
        resizable: true,
        suppressMovable: true,
        wrapText: true,
        autoHeight: true,
        minWidth: c.key === "email" ? 220 : 130,
        flex: c.key === "email" || c.key === "name" ? 2 : 1,
        pinned: i === 0 ? ("left" as const) : undefined,
      })),
    [openDetail],
  );

  if (query.isLoading) return <LoadingState />;
  if (query.error && !users.length)
    return <ApiErrorState error={query.error} onRetry={() => query.refetch()} />;

  const edit = (e: CellEditRequestEvent<Row>) => {
    if (!e.data) return;
    const u = e.data.user;
    const text = String(e.newValue ?? "");
    const next: Edit = { ...edits.get(u.id) };
    if (e.colDef.colId === "role") next.roles = rolesOf(text);
    else next.active = text !== "Deactivated";
    const why = refusal(u, next, { myId, soleAdmin });
    if (why) return notify(`${userLabel(u)}: ${why}`, true);
    setEdits((m) => {
      const out = new Map(m);
      if (patchOf(u, next)) out.set(u.id, next);
      else out.delete(u.id);
      return out;
    });
  };
  const apply = async () => {
    setApplying(true);
    const failed = new Map<string, Edit>();
    const reasons: string[] = [];
    for (const u of users) {
      const ed = edits.get(u.id);
      const body = ed && patchOf(u, ed);
      if (!ed || !body) continue;
      try {
        await mutateAsync({
          url: userPath(u.id),
          method: "patch",
          values: body,
          config: { headers: ifMatch(u) },
          successNotification: false,
          errorNotification: false,
        });
      } catch (err) {
        failed.set(u.id, ed);
        const code = problemCode(err as ApiError);
        reasons.push(
          `${userLabel(u)}: ${
            code === "LAST_ADMIN"
              ? "at least one active admin is required"
              : (err as ApiError).statusCode === 412
                ? "changed by someone else, reload and try again"
                : ((err as ApiError).message ?? "not saved")
          }`,
        );
      }
    }
    setApplying(false);
    setPreview(false);
    // The wireframe's browser-only Activity log (#1253): only what was saved.
    const savedEdits = new Map([...edits].filter(([id]) => !failed.has(id)));
    logChanges(activityOwner, SECTION, changes(users, savedEdits, workspace));
    setEdits(failed);
    refresh();
    if (reasons.length) notify(`Not saved - ${reasons.join("; ")}`, true);
    else notify(`${pending.length} change${pending.length > 1 ? "s" : ""} applied.`);
  };
  const contextMenu = (e: React.MouseEvent) => {
    const at = menuAt(e);
    if (!at) return;
    e.preventDefault();
    setMenu(at);
  };
  const menuUser = menu?.rowId ? users.find((u) => u.id === menu.rowId) : undefined;
  const menuBlocked =
    menuUser && menuUser.status !== "DEACTIVATED"
      ? refusal(menuUser, { active: false }, { myId, soleAdmin })
      : null;

  return (
    <PageHead kicker="Admin" title={SECTION} hint={SUMMARY}>
      <div className="adm-sheet" onClick={() => setMenu(null)}>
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
          onSave={() => setPreview(true)}
          onDiscard={() => setEdits(new Map())}
        />
        <div className="tools">
          <span>
            {filtered.length} of {rows.length} {NOUN}
          </span>
          <button type="button" className="adm-btn primary" onClick={() => setInviting(true)}>
            Invite user
          </button>
          {(cursors.length > 0 || nextCursor) && (
            <>
              <button
                type="button"
                className="adm-btn"
                disabled={!cursors.length}
                onClick={() => setCursors((c) => c.slice(0, -1))}
              >
                Previous
              </button>
              <button
                type="button"
                className="adm-btn"
                disabled={!nextCursor}
                onClick={() => nextCursor && setCursors((c) => [...c, nextCursor])}
              >
                Next
              </button>
            </>
          )}
        </div>
        <div className="table-note">
          <span>
            ✎ Double-click Role or Status to edit · Click ▸ by a User ID for the detail panel ·
            Invite user adds an FDE or an Admin
          </span>
          <span>{COLUMNS.length} fixed columns</span>
        </div>
        <div className="grid" onContextMenu={contextMenu}>
          <AgGridReact<Row>
            theme={isDark ? sheetDark : sheetLight}
            rowData={filtered}
            columnDefs={columns}
            getRowId={(p) => p.data.user.id}
            readOnlyEdit
            onCellEditRequest={edit}
            stopEditingWhenCellsLoseFocus
            rowHeight={ROW_HEIGHT}
            headerHeight={HEADER_HEIGHT}
            tooltipShowDelay={300}
            animateRows={false}
            defaultColDef={{ suppressMovable: true }}
            overlayNoRowsTemplate={
              words.length
                ? `No matching ${NOUN} - try different words, or clear the search to see everything.`
                : `No ${NOUN} yet. ${SUMMARY} Use "Invite user" above to invite the first one.`
            }
          />
        </div>
        {menu && (
          <ContextMenu
            at={menu}
            onAdd={() => {
              setMenu(null);
              setInviting(true);
            }}
            rowItems={
              menuUser &&
              (menuBlocked ? (
                <p>{menuBlocked}</p>
              ) : (
                <>
                  <button
                    type="button"
                    role="menuitem"
                    className={`adm-btn${menuUser.status === "DEACTIVATED" ? "" : " danger"}`}
                    onClick={() => {
                      setMenu(null);
                      setToggling(menuUser);
                    }}
                  >
                    {menuUser.status === "DEACTIVATED"
                      ? "Reactivate user"
                      : "Delete row (deactivate)"}
                  </button>
                  {menuUser.status === "DEACTIVATED" && (
                    <button
                      type="button"
                      role="menuitem"
                      className="adm-btn danger"
                      onClick={() => {
                        setMenu(null);
                        setRemoving(menuUser);
                      }}
                    >
                      Remove permanently
                    </button>
                  )}
                </>
              ))
            }
            onClose={() => setMenu(null)}
          />
        )}
        <SheetFooter right="Saved for the whole tenant · Invites and sign-in through Keycloak" />
        {preview && (
          <PreviewDialog
            changes={pending}
            section={SECTION}
            busy={applying}
            onApply={() => void apply()}
            onCancel={() => setPreview(false)}
          />
        )}
        {detail && (
          <UserDrawer
            user={detail.user}
            workspace={workspace}
            tab={detail.tab}
            onTab={(t) => setDetail({ ...detail, tab: t })}
            onClose={() => setDetail(null)}
          />
        )}
        {toast && <Notice text={toast.text} error={toast.error} onClose={closeToast} />}
      </div>
      {inviting && (
        <InviteDialog
          onClose={() => setInviting(false)}
          onQueued={refresh}
          onInvited={(u) => {
            setInviting(false);
            refresh();
            notify(`Invite sent to ${u.email}`);
          }}
        />
      )}
      {toggling && (
        <DeactivateDialog
          user={toggling}
          onClose={() => setToggling(null)}
          onReload={() => {
            setToggling(null);
            refresh();
          }}
          onSaved={(u) => {
            setToggling(null);
            refresh();
            notify(`${u.status === "DEACTIVATED" ? "Deactivated" : "Reactivated"} ${userLabel(u)}`);
          }}
        />
      )}
      {removing && (
        <RemoveDialog
          user={removing}
          onClose={() => setRemoving(null)}
          onReload={() => {
            setRemoving(null);
            refresh();
          }}
          onRemoved={(u) => {
            setRemoving(null);
            refresh();
            notify(`Removed ${userLabel(u)} permanently`);
          }}
        />
      )}
    </PageHead>
  );
}

function UserDrawer({
  user,
  workspace,
  tab,
  onTab,
  onClose,
}: {
  user: TenantUser;
  workspace: string;
  tab: string;
  onTab: (t: string) => void;
  onClose: () => void;
}) {
  const c = cells(user, workspace);
  const audit = useCustom<{ items: AuditEntry[] }, ApiError>({
    url: "admin/audit",
    method: "get",
    config: { query: { entity_id: user.id, limit: "20" } },
    queryOptions: { enabled: tab === "Activity" },
    errorNotification: false,
  });
  const acts = audit.result.data?.items ?? [];
  return (
    <Drawer
      title={userLabel(user)}
      subtitle={`${c.id} · ${c.role}`}
      tabs={TABS}
      tab={tab}
      onTab={onTab}
      foot="From the users API and the audit log"
      onClose={onClose}
    >
      {tab === "Profile" && (
        <dl className="profile-list">
          {COLUMNS.map((col) => (
            <div key={col.key}>
              <dt>{col.header}</dt>
              <dd>{c[col.key] || "(empty)"}</dd>
            </div>
          ))}
          <div>
            <dt>Invited</dt>
            <dd>{stamp(user.created_at)}</dd>
          </div>
        </dl>
      )}
      {tab === "Activity" &&
        (audit.query.isLoading ? (
          <p className="drawer-note">Loading…</p>
        ) : acts.length ? (
          acts.map((a) => (
            <div className="drawer-card" key={a.id}>
              <b>{a.action}</b>
              <span>
                {stamp(a.created_at)} · {summary(a.before)} → {summary(a.after)}
              </span>
            </div>
          ))
        ) : (
          <p className="drawer-note">
            No changes recorded for this user yet. Role and status changes appear here.
          </p>
        ))}
    </Drawer>
  );
}

const summary = (v: AuditEntry["before"]) =>
  v
    ? Object.entries(v)
        .map(([k, x]) => `${k}: ${Array.isArray(x) ? x.join(", ") : String(x)}`)
        .join(" · ") || "-"
    : "-";
