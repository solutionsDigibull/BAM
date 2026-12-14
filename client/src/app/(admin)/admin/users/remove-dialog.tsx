"use client";

import { useCustomMutation } from "@refinedev/core";
import { Input, Modal, Typography } from "antd";
import { useState } from "react";

import { useReturnFocus } from "@/components/ui-kit";
import type { TenantUser } from "@/contracts";

import { PatchError } from "./roles-dialog";
import { userLabel, userPath } from "./user-api";

type ApiError = Parameters<typeof PatchError>[0]["error"];

/** Permanent removal of a DEACTIVATED member (audit R8 erasure). The email is typed back and a
 *  reason is required; the API refuses anything that is not deactivated, yourself, and (for now)
 *  deployments that run under database routing (501). */
export function RemoveDialog({
  user,
  onClose,
  onRemoved,
  onReload,
}: {
  user: TenantUser;
  onClose: () => void;
  onRemoved: (user: TenantUser) => void;
  onReload: () => void;
}) {
  useReturnFocus();
  const [typed, setTyped] = useState("");
  const [reason, setReason] = useState("");
  const [error, setError] = useState<ApiError>(null);
  const { mutateAsync, mutation } = useCustomMutation();
  const target = user.email ?? userLabel(user);
  const ready = typed.trim() === target && reason.trim().length > 0;

  const remove = async () => {
    if (!ready) return;
    setError(null);
    try {
      await mutateAsync({
        url: `${userPath(user.id)}/erase`,
        method: "post",
        values: { confirm: typed.trim(), reason: reason.trim() },
        successNotification: false,
      });
      onRemoved(user);
    } catch (e) {
      setError(e as ApiError);
    }
  };

  return (
    <Modal
      open
      title="Remove user permanently"
      okText="Remove permanently"
      okButtonProps={{ danger: true, disabled: !ready }}
      confirmLoading={mutation.isPending}
      onOk={remove}
      onCancel={onClose}
      destroyOnHidden
    >
      <PatchError error={error} onReload={onReload} />
      <Typography.Paragraph>
        This removes{" "}
        <Typography.Text strong ellipsis={{ tooltip: userLabel(user) }} style={{ maxWidth: 360 }}>
          {userLabel(user)}
        </Typography.Text>{" "}
        for good: their sign-in account (unless they belong to another tenant), project assignments,
        and the address on their invitations and queued mail. History in the audit log stays. This
        cannot be undone; a deactivated user can still be reactivated instead.
      </Typography.Paragraph>
      <Typography.Paragraph>
        Type <Typography.Text code>{target}</Typography.Text> to confirm.
      </Typography.Paragraph>
      <Input
        aria-label="Type the user's email to confirm"
        value={typed}
        onChange={(e) => setTyped(e.target.value)}
        autoFocus
      />
      <Input.TextArea
        aria-label="Reason for removal"
        placeholder="Reason (kept in the audit log, no personal data)"
        value={reason}
        onChange={(e) => setReason(e.target.value)}
        maxLength={500}
        rows={2}
        style={{ marginTop: 12 }}
      />
    </Modal>
  );
}
