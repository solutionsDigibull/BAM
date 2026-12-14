"use client";

import { useCustomMutation } from "@refinedev/core";
import { Checkbox, Form, Input, type InputRef, Modal } from "antd";
import { useRef, useState } from "react";

import { ApiErrorState, useReturnFocus } from "@/components/ui-kit";
import type { Invitation, UserInvite } from "@/contracts";
import type { ApiError } from "@/providers/data-provider";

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

/** Invite by email (DIG-40: an invitation, listed under Invitations until it is accepted). Submit stays disabled
 *  until the form is valid, so a bad email is never sent. */
export function InviteDialog({
  onClose,
  onInvited,
}: {
  onClose: () => void;
  onInvited: (invitation: Invitation) => void;
}) {
  useReturnFocus();
  const [form] = Form.useForm<UserInvite>();
  const email = Form.useWatch("email", form) ?? "";
  const roles = Form.useWatch("roles", form) ?? [];
  const [error, setError] = useState<ApiError | null>(null);
  const emailRef = useRef<InputRef>(null);
  const { mutateAsync, mutation } = useCustomMutation<Invitation, ApiError>();
  const valid = isEmail(email) && roles.length > 0;

  const invite = async () => {
    if (!valid) return;
    setError(null);
    try {
      const res = await mutateAsync({
        url: INVITATIONS,
        method: "post",
        values: { email: email.trim(), roles },
        config: { headers: { "idempotency-key": crypto.randomUUID() } },
      });
      onInvited(res.data);
    } catch (e) {
      const err = e as ApiError;
      if (problemCode(err) === "USER_EXISTS")
        return form.setFields([{ name: "email", errors: [USER_EXISTS_MESSAGE] }]);
      if (statusOf(err) === 409 && problemCode(err) === "CONFLICT")
        return form.setFields([{ name: "email", errors: [PENDING_INVITE_MESSAGE] }]);
      const fields = (["email", "roles"] as const)
        .filter((name) => err.errors?.[name])
        .map((name) => ({ name, errors: [err.errors?.[name]].flat().map(String) }));
      if (statusOf(err) === 422 && fields.length) return form.setFields(fields);
      setError(err);
    }
  };

  return (
    <Modal
      open
      title="Invite user"
      okText="Send invite"
      okButtonProps={{ disabled: !valid }}
      confirmLoading={mutation.isPending}
      onOk={invite}
      onCancel={onClose}
      // #1141: antd moves focus to the dialog itself once it has opened, which undid `autoFocus` on the
      // field. Focus Email after that, so the admin can type the address straight away.
      afterOpenChange={(open) => open && emailRef.current?.focus()}
      destroyOnHidden
    >
      {error && (
        <div style={{ marginBottom: 16 }}>
          <ApiErrorState error={error} onRetry={invite} />
        </div>
      )}
      <Form
        form={form}
        layout="vertical"
        requiredMark={false}
        initialValues={{ roles: ["sbam-fde"] }}
        onFinish={invite}
      >
        <Form.Item
          name="email"
          label="Email"
          validateTrigger={["onChange", "onBlur"]}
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
            maxLength={254}
            placeholder="name@company.com"
            autoComplete="off"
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
    </Modal>
  );
}
