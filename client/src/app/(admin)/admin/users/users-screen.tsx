"use client";

// Layout follows the UI team's admin reference (docs/reference/ui/README.md, "Shared patterns"), like
// Admin Projects: title + description with the primary action on the right, tabs with count badges,
// search + "n of m rows", a bordered grid with small upper-case headers, and a footer line.

import { PlusOutlined, StopOutlined, UndoOutlined, UserSwitchOutlined } from "@ant-design/icons";
import { useCustom, useList } from "@refinedev/core";
import {
  App,
  Button,
  ConfigProvider,
  Flex,
  Input,
  Space,
  Table,
  Tabs,
  Tag,
  Tooltip,
  Typography,
} from "antd";
import dayjs from "dayjs";
import { useMemo, useState } from "react";

import { PageHead } from "@/components/shell/page-head";
import {
  ApiErrorState,
  CountBadge,
  EmptyState,
  GRID_STYLE,
  GRID_THEME,
  head,
  LoadingState,
  Meta,
  StatusPill,
  type Tone,
} from "@/components/ui-kit";
import type { Me, TenantUser, UserStatus } from "@/contracts";
import type { ApiError } from "@/providers/data-provider";

import { DeactivateDialog } from "./deactivate-dialog";
import { InviteDialog } from "./invite-dialog";
import { RolesDialog } from "./roles-dialog";
import {
  EMPTY_MESSAGE,
  LAST_ADMIN_MESSAGE,
  PAGE_SIZE,
  SELF_DEACTIVATE_MESSAGE,
  USERS,
  isActiveAdmin,
  roleLabel,
  userLabel,
} from "./user-api";

type Tab = "ALL" | UserStatus;
const TABS: { key: Tab; label: string }[] = [
  { key: "ALL", label: "All users" },
  { key: "ACTIVE", label: "Active" },
  { key: "INVITED", label: "Invited" },
  { key: "DEACTIVATED", label: "Deactivated" },
];
const STATUS_TONE: Record<UserStatus, Tone> = {
  ACTIVE: "ok",
  INVITED: "warn",
  DEACTIVATED: "muted",
};

type Action = { kind: "roles" | "active"; user: TenantUser };

export function UsersScreen() {
  const { message } = App.useApp();
  const [tab, setTab] = useState<Tab>("ALL");
  const [search, setSearch] = useState("");
  const [inviting, setInviting] = useState(false);
  const [action, setAction] = useState<Action | null>(null);
  // Cursor pages of 100, oldest first. ponytail: Previous/Next over a cursor stack; tabs and search
  // work on the page shown, which is the whole tenant until it has more than 100 users.
  const [cursors, setCursors] = useState<string[]>([]);

  const { result, query } = useList<TenantUser, ApiError>({
    resource: USERS,
    pagination: { mode: "server", pageSize: PAGE_SIZE },
    meta: { cursor: cursors.at(-1) },
  });
  // The last-admin guard needs the tenant-wide count, not just this page's.
  const admins = useCustom<{ items: TenantUser[] }, ApiError>({
    url: USERS,
    method: "get",
    config: { query: { role: "sbam-admin", active: "true", limit: "2" } },
  });
  // Who is signed in (#1135): their own row can't be deactivated. The API refuses it too (409).
  const me = useCustom<Me, ApiError>({ url: "me", method: "get", errorNotification: false });
  const myId = me.result.data?.user?.id;
  const users = useMemo(() => result.data ?? [], [result.data]);
  const nextCursor = query.data?.cursor?.next as string | undefined;
  // Filtered again here, so the guard holds even if the API ignored the query.
  const soleAdmin = (admins.result.data?.items ?? []).filter(isActiveAdmin).length <= 1;
  const isLastAdmin = (u: TenantUser) => isActiveAdmin(u) && soleAdmin;

  const refresh = () => {
    void query.refetch();
    void admins.query.refetch();
  };

  const counts = useMemo(() => {
    const by = (s: UserStatus) => users.filter((u) => u.status === s).length;
    return {
      ALL: users.length,
      ACTIVE: by("ACTIVE"),
      INVITED: by("INVITED"),
      DEACTIVATED: by("DEACTIVATED"),
    };
  }, [users]);
  const rows = useMemo(() => {
    const needle = search.trim().toLowerCase();
    return users
      .filter((u) => tab === "ALL" || u.status === tab)
      .filter(
        (u) =>
          !needle ||
          (u.email ?? "").toLowerCase().includes(needle) ||
          (u.display_name ?? "").toLowerCase().includes(needle),
      );
  }, [users, tab, search]);

  const inviteButton = (
    <Button type="primary" icon={<PlusOutlined />} onClick={() => setInviting(true)}>
      Invite user
    </Button>
  );

  const actions = (u: TenantUser) => {
    const last = isLastAdmin(u);
    const deactivated = u.status === "DEACTIVATED";
    const self = u.id === myId;
    const blocked = !deactivated && (self || last);
    return (
      <Flex gap={2} justify="flex-end">
        <Button
          size="small"
          type="text"
          icon={<UserSwitchOutlined />}
          aria-label={`Change roles of ${userLabel(u)}`}
          onClick={() => setAction({ kind: "roles", user: u })}
        >
          Roles
        </Button>
        <Tooltip
          title={blocked ? (self ? SELF_DEACTIVATE_MESSAGE : `${LAST_ADMIN_MESSAGE}.`) : undefined}
        >
          {/* A disabled button gets no mouse events in browsers: the span carries the hover for the tooltip. */}
          <span style={{ display: "inline-block" }}>
            <Button
              size="small"
              type="text"
              danger={!deactivated}
              disabled={blocked}
              icon={deactivated ? <UndoOutlined /> : <StopOutlined />}
              aria-label={`${deactivated ? "Reactivate" : "Deactivate"} ${userLabel(u)}`}
              onClick={() => setAction({ kind: "active", user: u })}
            >
              {deactivated ? "Reactivate" : "Deactivate"}
            </Button>
          </span>
        </Tooltip>
      </Flex>
    );
  };

  const grid = (
    <>
      <Flex justify="space-between" align="center" wrap gap={12} style={{ margin: "16px 0" }}>
        <Input
          allowClear
          placeholder="Search by name or email..."
          aria-label="Search users"
          value={search}
          onChange={(e) => setSearch(e.target.value)}
          style={{ width: 340, maxWidth: "100%" }}
        />
        <Meta>
          {rows.length} of {counts[tab]} rows
        </Meta>
      </Flex>
      <ConfigProvider theme={GRID_THEME}>
        <Table<TenantUser>
          rowKey="id"
          bordered={false}
          dataSource={rows}
          pagination={rows.length > 25 ? { pageSize: 25, showSizeChanger: false } : false}
          scroll={{ x: 900 }}
          style={GRID_STYLE}
          locale={{
            emptyText: (
              <EmptyState message={search ? "No users match your search." : "No users here."} />
            ),
          }}
          columns={[
            {
              title: head("User"),
              key: "user",
              render: (_, u) => (
                // Plain text nodes only: names and emails can't inject markup (E2.6-T07).
                <Flex vertical style={{ maxWidth: 340 }}>
                  <Typography.Text strong ellipsis={{ tooltip: u.display_name ?? undefined }}>
                    {u.display_name || "—"}
                  </Typography.Text>
                  <Typography.Text
                    type="secondary"
                    style={{ fontSize: 12 }}
                    ellipsis={{ tooltip: u.email ?? undefined }}
                  >
                    {u.email ?? "—"}
                  </Typography.Text>
                </Flex>
              ),
            },
            {
              title: head("Roles"),
              key: "roles",
              width: 200,
              render: (_, u) => (
                <Space size={4} wrap data-testid={`roles-${u.id}`}>
                  {u.portal_roles.map((r) => (
                    <Tag key={r} color={r === "sbam-admin" ? "blue" : "cyan"}>
                      {roleLabel(r)}
                    </Tag>
                  ))}
                </Space>
              ),
            },
            {
              title: head("Status"),
              key: "status",
              width: 140,
              render: (_, u) => (
                <StatusPill tone={STATUS_TONE[u.status]} status={u.status}>
                  {u.status.charAt(0) + u.status.slice(1).toLowerCase()}
                </StatusPill>
              ),
            },
            {
              title: head("Last login"),
              key: "last_login",
              width: 170,
              render: (_, u) =>
                u.last_login_at ? (
                  <Tooltip title={dayjs(u.last_login_at).format("YYYY-MM-DD HH:mm:ss")}>
                    <Meta>{dayjs(u.last_login_at).format("D MMM YYYY, HH:mm")}</Meta>
                  </Tooltip>
                ) : (
                  <Meta>Never</Meta>
                ),
            },
            {
              title: head("Actions"),
              key: "actions",
              width: 230,
              align: "right",
              render: (_, u) => actions(u),
            },
          ]}
        />
      </ConfigProvider>
      <Flex justify="space-between" wrap gap={8} style={{ marginTop: 12 }}>
        <Meta>Oldest first · invited users become active at their first sign-in</Meta>
        {(cursors.length > 0 || nextCursor) && (
          <Space>
            <Button
              size="small"
              disabled={!cursors.length}
              onClick={() => setCursors((c) => c.slice(0, -1))}
            >
              Previous {PAGE_SIZE}
            </Button>
            <Button
              size="small"
              disabled={!nextCursor}
              onClick={() => nextCursor && setCursors((c) => [...c, nextCursor])}
            >
              Next {PAGE_SIZE}
            </Button>
          </Space>
        )}
      </Flex>
    </>
  );

  let body;
  if (query.isLoading) body = <LoadingState />;
  else if (query.isError) body = <ApiErrorState error={query.error} onRetry={refresh} />;
  else
    body = (
      <>
        {/* Only the signed-in admin so far: the table still shows, with the next step called out. */}
        {users.length <= 1 && cursors.length === 0 && (
          <EmptyState message={EMPTY_MESSAGE} action={inviteButton} />
        )}
        <Tabs
          activeKey={tab}
          destroyOnHidden
          onChange={(key) => setTab(key as Tab)}
          items={TABS.map(({ key, label }) => ({
            key,
            label: (
              <span>
                {label}
                <CountBadge n={counts[key]} active={tab === key} />
              </span>
            ),
            children: grid,
          }))}
        />
      </>
    );

  return (
    <PageHead
      kicker="Admin"
      title="Users & Roles"
      hint="Invite admins and FDEs to your tenant, change their roles, or deactivate them"
      footer={{ status: `${users.length} users`, action: inviteButton }}
    >
      {body}

      {inviting && (
        <InviteDialog
          onClose={() => setInviting(false)}
          onInvited={(u) => {
            setInviting(false);
            refresh();
            message.success(`Invite sent to ${u.email}`);
          }}
        />
      )}
      {action?.kind === "roles" && (
        <RolesDialog
          user={action.user}
          lastAdmin={isLastAdmin(action.user)}
          onClose={() => setAction(null)}
          onReload={() => {
            setAction(null);
            refresh();
          }}
          onSaved={(u) => {
            setAction(null);
            refresh();
            message.success(`Saved roles of ${userLabel(u)}`);
          }}
        />
      )}
      {action?.kind === "active" && (
        <DeactivateDialog
          user={action.user}
          onClose={() => setAction(null)}
          onReload={() => {
            setAction(null);
            refresh();
          }}
          onSaved={(u) => {
            setAction(null);
            refresh();
            message.success(
              `${u.status === "DEACTIVATED" ? "Deactivated" : "Reactivated"} ${userLabel(u)}`,
            );
          }}
        />
      )}
    </PageHead>
  );
}
