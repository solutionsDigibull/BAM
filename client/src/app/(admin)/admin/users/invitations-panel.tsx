"use client";

// Admin · Users & Roles · Invitations (DIG-40): every invitation of this tenant (GET /admin/invitations) with its
// email, roles, when it was sent, when it expires and its status: Pending, Accepted, Expired or Revoked. A pending
// one can be sent again or revoked; both carry If-Match (the row version) and a fresh Idempotency-Key, and the API
// refuses anything else (409, the reason is shown as it came).

import { useCustom, useCustomMutation } from "@refinedev/core";
import { Button, Popconfirm, Table, Tag } from "antd";
import { useEffect, useState } from "react";

import { stamp } from "@/components/admin-sheet";
import { ApiErrorState } from "@/components/ui-kit";
import type { Invitation, InvitationList, InvitationState } from "@/contracts";
import type { ApiError } from "@/providers/data-provider";

import { INVITATIONS, ROLES } from "./user-api";

export const STATE_TEXT: Record<InvitationState, string> = {
  PENDING: "Pending",
  ACCEPTED: "Accepted",
  EXPIRED: "Expired",
  REVOKED: "Revoked",
};
const STATE_COLOR: Record<InvitationState, string> = {
  PENDING: "blue",
  ACCEPTED: "green",
  EXPIRED: "default",
  REVOKED: "red",
};
const roleText = (roles: string[]) =>
  roles.map((r) => ROLES.find((x) => x.value === r)?.label ?? r).join(", ");

/** Pending first (newest first), then the rest, newest first. */
export function ordered(list: Invitation[]): Invitation[] {
  const rank = (i: Invitation) => (i.state === "PENDING" ? 0 : 1);
  return [...list].sort((a, b) => rank(a) - rank(b) || b.created_at.localeCompare(a.created_at));
}

export function InvitationsPanel({
  reload,
  onNotice,
}: {
  /** Bumped by the screen after an invite is sent: the list is read again. */
  reload: number;
  onNotice: (text: string, error?: boolean) => void;
}) {
  const { result, query } = useCustom<InvitationList, ApiError>({
    url: INVITATIONS,
    method: "get",
    errorNotification: false,
  });
  const { refetch } = query;
  useEffect(() => {
    if (reload) void refetch();
  }, [reload, refetch]);
  const { mutateAsync } = useCustomMutation<Invitation, ApiError>();
  const [busy, setBusy] = useState<string | null>(null);
  const rows = ordered(result.data?.invitations ?? []);
  const pending = rows.filter((r) => r.state === "PENDING").length;

  const act = async (row: Invitation, what: "resend" | "revoke") => {
    setBusy(`${row.id}:${what}`);
    try {
      await mutateAsync({
        url: `${INVITATIONS}/${row.id}/${what}`,
        method: "post",
        values: {},
        config: {
          headers: { "if-match": `"${row.row_version}"`, "idempotency-key": crypto.randomUUID() },
        },
        successNotification: false,
        errorNotification: false,
      });
      onNotice(
        what === "resend"
          ? `Invite sent again to ${row.email}`
          : `Invitation to ${row.email} revoked`,
      );
    } catch (e) {
      const err = e as ApiError;
      onNotice(err.problem?.detail ?? err.message ?? "The request failed.", true);
    } finally {
      setBusy(null);
      void refetch();
    }
  };

  return (
    <section className="adm-invitations" aria-labelledby="invitations-title">
      <div className="tools">
        <h3 id="invitations-title">Invitations</h3>
        <span>
          {pending} pending · {rows.length} in all
        </span>
      </div>
      {query.error ? (
        <ApiErrorState error={query.error} onRetry={() => void refetch()} />
      ) : (
        <Table<Invitation>
          size="small"
          rowKey="id"
          loading={query.isLoading}
          dataSource={rows}
          pagination={rows.length > 20 ? { pageSize: 20 } : false}
          locale={{
            emptyText: 'No invitations yet. Use "Invite user" above: the invitation appears here.',
          }}
          columns={[
            { title: "Email", dataIndex: "email", key: "email" },
            { title: "Roles", key: "roles", render: (_, r) => roleText(r.roles) },
            {
              title: "Sent",
              key: "sent",
              render: (_, r) => stamp(r.last_sent_at ?? r.created_at),
            },
            { title: "Expires", key: "expires", render: (_, r) => stamp(r.expires_at) },
            {
              title: "Status",
              key: "state",
              render: (_, r) => (
                <Tag color={STATE_COLOR[r.state]}>
                  {STATE_TEXT[r.state]}
                  {r.state === "ACCEPTED" && r.accepted_at ? ` · ${stamp(r.accepted_at)}` : ""}
                </Tag>
              ),
            },
            {
              title: <span className="sr-only">Actions</span>,
              key: "actions",
              render: (_, r) =>
                r.state === "PENDING" ? (
                  <span className="adm-invitation-actions">
                    <Button
                      size="small"
                      loading={busy === `${r.id}:resend`}
                      disabled={!!busy}
                      onClick={() => void act(r, "resend")}
                    >
                      Resend
                    </Button>
                    <Popconfirm
                      title={`Revoke the invitation to ${r.email}?`}
                      description="The link in the email stops working."
                      okText="Revoke"
                      okButtonProps={{ danger: true }}
                      onConfirm={() => act(r, "revoke")}
                    >
                      <Button
                        size="small"
                        danger
                        disabled={!!busy}
                        loading={busy === `${r.id}:revoke`}
                      >
                        Revoke
                      </Button>
                    </Popconfirm>
                  </span>
                ) : null,
            },
          ]}
        />
      )}
    </section>
  );
}
