"use client";

import { useCustomMutation } from "@refinedev/core";
import { Checkbox, Form, Input, type InputRef, Modal } from "antd";
import { useEffect, useRef, useState } from "react";

import { ApiErrorState, useReturnFocus } from "@/components/ui-kit";
import type { Invitation, UserInvite } from "@/contracts";
import type { ApiError } from "@/providers/data-provider";

import { AccountApproval } from "./account-approval";

import {
  INVITATIONS,
  PENDING_INVITE_MESSAGE,
  PICK_A_ROLE_MESSAGE,
  ROLES,
  USER_EXISTS_MESSAGE,
  isEmail,
  problemCode,
  statusOf,
} from "./user-api";

/** Invite an FDE by email, or continue an admin request through the server's approval gate. Email
 *  invites are listed under Invitations until accepted (DIG-40). Submit stays disabled until the
 *  form is valid, so a bad email is never sent. */
export function InviteDialog({
  onClose,
  onInvited,
  onQueued,
}: {
  onClose: () => void;
  onInvited: (invitation: Invitation) => void;
  onQueued?: () => void;
}) {
  useReturnFocus();
  const [form] = Form.useForm<UserInvite>();
  const email = Form.useWatch("email", form) ?? "";
  const roles = Form.useWatch("roles", form) ?? [];
  const [error, setError] = useState<ApiError | null>(null);
  const [approvalEmail, setApprovalEmail] = useState<string | null>(null);
  const [approvalBusy, setApprovalBusy] = useState(false);
  const inFlight = useRef(false);
  const emailRef = useRef<InputRef>(null);
  const { mutateAsync, mutation } = useCustomMutation<Invitation, ApiError>();
  const valid = isEmail(email) && roles.length > 0;
  useEffect(() => {
    if (approvalEmail === null) emailRef.current?.focus();
  }, [approvalEmail]);

  const invite = async () => {
    if (!valid || inFlight.current) return;
    inFlight.current = true;
    setError(null);
    try {
      const res = await mutateAsync({
        url: INVITATIONS,
        method: "post",
        values: { email: email.trim(), roles },
        errorNotification: false,
        config: { headers: { "idempotency-key": crypto.randomUUID() } },
      });
      onInvited(res.data);
    } catch (e) {
      const err = e as ApiError;
      if (
        statusOf(err) === 403 &&
        roles.includes("sbam-admin") &&
        /admin role.*approval/i.test(err.problem?.detail ?? err.message ?? "")
      ) {
        setApprovalEmail(email.trim());
        return;
      }
      if (problemCode(err) === "USER_EXISTS")
        return form.setFields([{ name: "email", errors: [USER_EXISTS_MESSAGE] }]);
      if (statusOf(err) === 409 && problemCode(err) === "CONFLICT")
        return form.setFields([{ name: "email", errors: [PENDING_INVITE_MESSAGE] }]);
      const fields = (["email", "roles"] as const)
        .filter((name) => err.errors?.[name])
        .map((name) => ({ name, errors: [err.errors?.[name]].flat().map(String) }));
      if (statusOf(err) === 422 && fields.length) return form.setFields(fields);
      setError(err);
    } finally {
      inFlight.current = false;
    }
  };

  return (
    <Modal
      open
      title="Invite user"
      okText="Send invite"
      okButtonProps={{ htmlType: "submit", form: "invite-user-form" }}
      footer={approvalEmail ? null : undefined}
      confirmLoading={mutation.isPending}
      closable={!mutation.isPending && !approvalBusy}
      maskClosable={!mutation.isPending && !approvalBusy}
      keyboard={!mutation.isPending && !approvalBusy}
      cancelButtonProps={{ disabled: mutation.isPending }}
      onCancel={() => {
        if (!inFlight.current && !approvalBusy) onClose();
      }}
      // #1141: antd moves focus to the dialog itself once it has opened, which undid `autoFocus` on the
      // field. Focus Email after that, so the admin can type the address straight away.
      afterOpenChange={(open) => open && emailRef.current?.focus()}
      destroyOnHidden
    >
      {approvalEmail && (
        <AccountApproval
          email={approvalEmail}
          onBack={() => setApprovalEmail(null)}
          onQueued={onQueued}
          onBusyChange={setApprovalBusy}
        />
      )}
      <div hidden={approvalEmail !== null}>
        {error && (
          <div style={{ marginBottom: 16 }}>
            <ApiErrorState error={error} onRetry={invite} />
          </div>
        )}
        <Form
          form={form}
          id="invite-user-form"
          name="invite-user"
          layout="vertical"
          requiredMark={false}
          initialValues={{ roles: ["sbam-fde"] }}
          onFinish={invite}
          scrollToFirstError={{ focus: true }}
          disabled={mutation.isPending}
        >
          <Form.Item
            name="email"
            label="Email"
            validateTrigger="onBlur"
            rules={[
              { required: true, message: "Enter an email address." },
              {
                validator: (_, v: string) =>
                  !v || isEmail(v)
                    ? Promise.resolve()
                    : Promise.reject(new Error("Enter a valid email address.")),
              },
            ]}
            extra="They get an email to set a password and verify the address."
          >
            {/* type=email: mobile keyboards show @. autoComplete stays off: it is someone else's address. */}
            <Input
              ref={emailRef}
              type="email"
              name="email"
              required
              maxLength={254}
              placeholder="name@company.com"
              autoComplete="off"
              autoCorrect="off"
              autoCapitalize="none"
              spellCheck={false}
              style={{ fontSize: 16, minHeight: 48 }}
            />
          </Form.Item>
          <Form.Item
            name="roles"
            label="Roles"
            rules={[{ required: true, message: PICK_A_ROLE_MESSAGE }]}
          >
            <Checkbox.Group options={ROLES.map((r) => ({ value: r.value, label: r.label }))} />
          </Form.Item>
        </Form>
      </div>
    </Modal>
  );
}
