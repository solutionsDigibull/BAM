"use client";

import { useCustom, useCustomMutation } from "@refinedev/core";
import { Button, Form, Input, type InputRef, Modal, Radio, Select } from "antd";
import Link from "next/link";
import { useMemo, useRef, useState } from "react";

import { PageHead } from "@/components/shell/page-head";
import { ApiErrorState, Banner, LoadingState, useReturnFocus } from "@/components/ui-kit";
import type { Invitation, InvitationList } from "@/contracts";
import type { ApiError } from "@/providers/data-provider";

import { AccountApproval } from "../users/account-approval";
import { isEmail, roleLabel } from "../users/user-api";

import "./invitations-screen.css";

const RESOURCE = "admin/invitations";
const stamp = (value: string) =>
  new Intl.DateTimeFormat(undefined, { dateStyle: "medium", timeStyle: "short" }).format(
    new Date(value),
  );

export function InvitationsScreen() {
  const { result, query } = useCustom<InvitationList, ApiError>({
    url: RESOURCE,
    method: "get",
    errorNotification: false,
  });
  const { mutateAsync } = useCustomMutation<Invitation, ApiError>();
  const [search, setSearch] = useState("");
  const [state, setState] = useState("ALL");
  const [creating, setCreating] = useState(false);
  const [confirm, setConfirm] = useState<{ row: Invitation; action: "resend" | "revoke" } | null>(
    null,
  );
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiError | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const inFlight = useRef(false);
  const commandKey = useRef<string | null>(null);
  const all = useMemo(() => result.data?.invitations ?? [], [result.data?.invitations]);
  const rows = useMemo(
    () =>
      all.filter(
        (row) =>
          (state === "ALL" || row.state === state) &&
          row.email.toLowerCase().includes(search.trim().toLowerCase()),
      ),
    [all, search, state],
  );

  const command = async () => {
    if (!confirm || inFlight.current) return;
    inFlight.current = true;
    setBusy(true);
    setError(null);
    commandKey.current ??= crypto.randomUUID();
    try {
      await mutateAsync({
        url: `${RESOURCE}/${encodeURIComponent(confirm.row.id)}/${confirm.action}`,
        method: "post",
        values: {},
        config: {
          headers: {
            "If-Match": `"${confirm.row.row_version}"`,
            "Idempotency-Key": commandKey.current,
          },
        },
        errorNotification: false,
      });
      setNotice(
        confirm.action === "revoke"
          ? `Invitation for ${confirm.row.email} revoked.`
          : `Invitation for ${confirm.row.email} queued for delivery. The previous link no longer works.`,
      );
      setConfirm(null);
      commandKey.current = null;
      void query.refetch();
    } catch (failure) {
      setError(failure as ApiError);
    } finally {
      inFlight.current = false;
      setBusy(false);
    }
  };

  return (
    <PageHead
      kicker="Admin"
      title="Invitations"
      hint="Invite people and manage pending access"
      actions={<Link href="/admin/users">User Management</Link>}
    >
      {query.isLoading ? (
        <LoadingState />
      ) : query.error && !result.data ? (
        <ApiErrorState error={query.error} onRetry={() => void query.refetch()} />
      ) : (
        <>
          {query.error && (
            <Banner
              type="warning"
              message="Could not refresh invitations. The list may be out of date."
              action={<Button onClick={() => void query.refetch()}>Retry</Button>}
            />
          )}
          {notice && (
            <div role="status">
              <p>{notice}</p>
            </div>
          )}
          <div className="invitation-tools">
            <label>
              Search invitations
              <Input
                type="search"
                value={search}
                onChange={(event) => setSearch(event.target.value)}
                allowClear
              />
            </label>
            <label>
              Status
              <Select
                aria-label="Invitation status"
                value={state}
                onChange={setState}
                options={[
                  { value: "ALL", label: "All statuses" },
                  ...["PENDING", "ACCEPTED", "EXPIRED", "REVOKED"].map((value) => ({
                    value,
                    label: value.charAt(0) + value.slice(1).toLowerCase(),
                  })),
                ]}
              />
            </label>
            <Button
              onClick={() => void query.refetch()}
              loading={query.isFetching}
              aria-label="Refresh invitations"
            >
              Refresh
            </Button>
            <Button type="primary" onClick={() => setCreating(true)}>
              Send invitation
            </Button>
          </div>
          {!rows.length ? (
            <p>
              {all.length
                ? "No invitations match these filters. Clear the search or choose another status."
                : "No invitations yet. Send an invitation to give someone access to this workspace."}
            </p>
          ) : (
            <div
              className="invitation-table"
              role="region"
              aria-labelledby="invitations-caption"
              tabIndex={0}
            >
              <table>
                <caption id="invitations-caption">
                  {rows.length} of {all.length} invitations
                </caption>
                <thead>
                  <tr>
                    <th scope="col">Email</th>
                    <th scope="col">Roles</th>
                    <th scope="col">Status</th>
                    <th scope="col">Expires</th>
                    <th scope="col">Actions</th>
                  </tr>
                </thead>
                <tbody>
                  {rows.map((row) => (
                    <tr key={row.id}>
                      <th scope="row">{row.email}</th>
                      <td>{row.roles.map(roleLabel).join(", ")}</td>
                      <td>{row.state.charAt(0) + row.state.slice(1).toLowerCase()}</td>
                      <td>
                        <time dateTime={row.expires_at}>{stamp(row.expires_at)}</time>
                      </td>
                      <td>
                        {row.state === "PENDING" ? (
                          <div className="invitation-actions">
                            {(["resend", "revoke"] as const).map((action) => (
                              <Button
                                key={action}
                                danger={action === "revoke"}
                                aria-label={`${action === "resend" ? "Resend" : "Revoke"} invitation for ${row.email}`}
                                onClick={() => {
                                  setError(null);
                                  commandKey.current = null;
                                  setConfirm({ row, action });
                                }}
                              >
                                {action === "resend" ? "Resend" : "Revoke"}
                              </Button>
                            ))}
                          </div>
                        ) : (
                          "No pending actions"
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </>
      )}
      {creating && (
        <CreateInvitation
          onClose={() => setCreating(false)}
          onCreated={(email) => {
            setCreating(false);
            setNotice(`Invitation for ${email} queued for delivery.`);
            void query.refetch();
          }}
          onQueued={() => void query.refetch()}
        />
      )}
      {confirm && (
        <Modal
          open
          title={`${confirm.action === "revoke" ? "Revoke" : "Resend"} invitation?`}
          okText={confirm.action === "revoke" ? "Revoke invitation" : "Resend invitation"}
          okButtonProps={{
            danger: confirm.action === "revoke",
            disabled: error?.statusCode === 412,
          }}
          confirmLoading={busy}
          cancelButtonProps={{ disabled: busy }}
          closable={!busy}
          maskClosable={!busy}
          keyboard={!busy}
          onCancel={() => {
            if (!inFlight.current) {
              setConfirm(null);
              setError(null);
            }
          }}
          onOk={() => void command()}
          destroyOnHidden
        >
          <p>{confirm.row.email}</p>
          <p>
            {confirm.action === "revoke"
              ? "The invitation link will stop working. You can send a new invitation later."
              : "A new email will be queued. The previous invitation link will stop working."}
          </p>
          {error && (
            <ApiErrorState
              error={error}
              onReload={() => {
                setConfirm(null);
                setError(null);
                void query.refetch();
              }}
              onRetry={() => void command()}
            />
          )}
        </Modal>
      )}
    </PageHead>
  );
}

function CreateInvitation({
  onClose,
  onCreated,
  onQueued,
}: {
  onClose: () => void;
  onCreated: (email: string) => void;
  onQueued: () => void;
}) {
  useReturnFocus();
  const [form] = Form.useForm<{
    email: string;
    kind: "new" | "existing";
    role: "sbam-fde" | "sbam-admin";
  }>();
  const kind = Form.useWatch("kind", form) ?? "new";
  const [approvalEmail, setApprovalEmail] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiError | null>(null);
  const emailRef = useRef<InputRef>(null);
  const inFlight = useRef(false);
  const request = useRef<{ body: string; key: string } | null>(null);
  const { mutateAsync } = useCustomMutation<Invitation, ApiError>();
  const create = async (values: {
    email: string;
    kind: "new" | "existing";
    role: "sbam-fde" | "sbam-admin";
  }) => {
    if (inFlight.current) return;
    const email = values.email.trim();
    if (values.role === "sbam-admin" && values.kind === "new") {
      setApprovalEmail(email);
      return;
    }
    // Membership creation never invents a privileged promotion or asks whether an account exists.
    const body = { email, roles: ["sbam-fde"] };
    const identity = JSON.stringify([values.kind, body]);
    if (request.current?.body !== identity)
      request.current = { body: identity, key: crypto.randomUUID() };
    inFlight.current = true;
    setBusy(true);
    setError(null);
    try {
      await mutateAsync({
        url: values.kind === "existing" ? "admin/memberships/invitations" : RESOURCE,
        method: "post",
        values: body,
        config: { headers: { "Idempotency-Key": request.current.key } },
        errorNotification: false,
      });
      onCreated(email);
    } catch (failure) {
      setError(failure as ApiError);
    } finally {
      inFlight.current = false;
      setBusy(false);
    }
  };

  return (
    <Modal
      open
      title="Send invitation"
      footer={null}
      onCancel={() => {
        if (!inFlight.current && !busy) onClose();
      }}
      closable={!busy}
      keyboard={!busy}
      maskClosable={!busy}
      afterOpenChange={(open) => {
        if (open && !approvalEmail) emailRef.current?.focus();
      }}
      destroyOnHidden
    >
      {approvalEmail ? (
        <AccountApproval
          email={approvalEmail}
          onBack={() => {
            setApprovalEmail(null);
            requestAnimationFrame(() => emailRef.current?.focus());
          }}
          onQueued={onQueued}
          onBusyChange={setBusy}
        />
      ) : (
        <Form
          form={form}
          layout="vertical"
          initialValues={{ kind: "new", role: "sbam-fde" }}
          onFinish={(values) => void create(values)}
          disabled={busy}
          scrollToFirstError={{ focus: true }}
        >
          {error && <ApiErrorState error={error} />}
          <Form.Item
            name="email"
            label="Email"
            validateTrigger="onBlur"
            rules={[
              { required: true, message: "Enter the invited person's email." },
              {
                validator: (_, value: string) =>
                  !value || isEmail(value)
                    ? Promise.resolve()
                    : Promise.reject(new Error("Enter a valid email address.")),
              },
            ]}
          >
            <Input
              ref={emailRef}
              name="email"
              type="email"
              required
              autoComplete="off"
              autoCapitalize="none"
              autoCorrect="off"
              spellCheck={false}
              maxLength={254}
              style={{ fontSize: 16, minHeight: 48 }}
            />
          </Form.Item>
          <Form.Item name="kind" label="Account">
            <Radio.Group aria-label="Account">
              <Radio value="new">New account</Radio>
              <Radio value="existing">Existing account joining this workspace</Radio>
            </Radio.Group>
          </Form.Item>
          <p>
            {kind === "existing"
              ? "The recipient must sign in with the invited email address to accept. This invitation grants FDE access only."
              : "They will receive an invitation, followed by an account setup email. Admin accounts require approval."}
          </p>
          {kind === "new" && (
            <Form.Item name="role" label="Role">
              <Radio.Group aria-label="Role">
                <Radio value="sbam-fde">FDE</Radio>
                <Radio value="sbam-admin">Admin (requires approval)</Radio>
              </Radio.Group>
            </Form.Item>
          )}
          <Button type="primary" htmlType="submit" loading={busy} aria-label="Continue invitation">
            Continue
          </Button>
          <Button disabled={busy} onClick={onClose} style={{ marginInlineStart: 8 }}>
            Cancel
          </Button>
        </Form>
      )}
    </Modal>
  );
}
