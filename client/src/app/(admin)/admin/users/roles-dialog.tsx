"use client";

import { useCustomMutation } from "@refinedev/core";
import { Button } from "antd";
import { useState } from "react";

import { ApiErrorState, Banner } from "@/components/ui-kit";
import type { TenantUser, UserPatch } from "@/contracts";
import type { ApiError } from "@/providers/data-provider";

// Roles are edited in the User Management grid now (#1237); this keeps the shared PATCH and its error banner.
import {
  LAST_ADMIN_MESSAGE,
  STALE_USER_MESSAGE,
  ifMatch,
  problemCode,
  statusOf,
  userPath,
} from "./user-api";

/** PATCH a user with If-Match. No optimistic update: the caller refreshes the list on success. */
export function usePatchUser(user: TenantUser) {
  const [error, setError] = useState<ApiError | null>(null);
  const { mutateAsync, mutation } = useCustomMutation<TenantUser, ApiError>();
  const patch = async (values: UserPatch): Promise<TenantUser | null> => {
    setError(null);
    try {
      const res = await mutateAsync({
        url: userPath(user.id),
        method: "patch",
        values,
        config: { headers: ifMatch(user) },
        successNotification: false,
      });
      return res.data;
    } catch (e) {
      setError(e as ApiError);
      return null;
    }
  };
  return { patch, error, pending: mutation.isPending };
}

/** 409 LAST_ADMIN → banner; 412 → "changed by someone else" with Reload; anything else → ApiErrorState. */
export function PatchError({ error, onReload }: { error: ApiError | null; onReload: () => void }) {
  if (!error) return null;
  if (problemCode(error) === "LAST_ADMIN")
    return (
      <Banner
        type="warning"
        showIcon
        message={LAST_ADMIN_MESSAGE}
        description="Make another user an active admin first."
        style={{ marginBottom: 16 }}
      />
    );
  if (statusOf(error) === 412)
    return (
      <Banner
        type="info"
        showIcon
        message={STALE_USER_MESSAGE}
        description="Reload to see their current roles and status, then try again."
        action={
          <Button size="small" type="primary" onClick={onReload}>
            Reload
          </Button>
        }
        style={{ marginBottom: 16 }}
      />
    );
  return (
    <div style={{ marginBottom: 16 }}>
      <ApiErrorState error={error} />
    </div>
  );
}
