"use client";

import { Button } from "antd";

import { useStatusRead } from "@/components/status/use-status-read";
import { ApiErrorState } from "@/components/ui-kit";

export type ProvisioningOperation = {
  operation_id: string;
  source_kind: "INVITATION" | "CREATE" | "PROMOTE";
  checkpoint: "PENDING" | "PREPARED" | "ACTIVE" | "COMPLETE" | "REFUSED" | "DEACTIVATE_REFUSED";
  subject_email: string | null;
  created_at: string;
  updated_at: string;
  fence: number | null;
};
const pending = (value: ProvisioningOperation) =>
  ["PENDING", "PREPARED", "ACTIVE"].includes(value.checkpoint);
const descriptions: Record<ProvisioningOperation["checkpoint"], string> = {
  PENDING: "Account setup is queued.",
  PREPARED: "Account setup has been prepared and is still in progress.",
  ACTIVE: "The account is active. Final setup may still be in progress.",
  COMPLETE: "Account setup is complete.",
  REFUSED: "Account setup was refused. Review the account with your administrator.",
  DEACTIVATE_REFUSED:
    "Account deactivation was refused. Review the account with your administrator.",
};

export function ProvisioningStatus({ operationId }: { operationId: string }) {
  const { data, error, busy, refresh } = useStatusRead<ProvisioningOperation>(
    `/admin/provisioning-operations/${encodeURIComponent(operationId)}`,
    pending,
  );
  const operation = data?.operation_id === operationId ? data : null;
  return (
    <section aria-label="Account setup status" style={{ overflowWrap: "anywhere" }}>
      <p role="status">
        {operation
          ? `Checkpoint: ${operation.checkpoint}. ${descriptions[operation.checkpoint] ?? "Status is not recognized; review the account before continuing."}`
          : busy
            ? "Reading account setup status…"
            : "Live operation status is not available. The approval remains confirmed."}
      </p>
      {operation && (
        <p>
          {error ? "Last reported update" : "Updated"}:{" "}
          <time dateTime={operation.updated_at}>{operation.updated_at}</time>
        </p>
      )}
      {error &&
        ([401, 403].includes(error.statusCode) ? (
          <ApiErrorState error={error} />
        ) : (
          <p role="alert">
            {error.statusCode === 404
              ? "Operation status is unavailable to this account. Check User Management or try again later."
              : "Could not refresh status. This does not mean account setup failed."}
          </p>
        ))}
      {(!error || ![401, 403].includes(error.statusCode)) && (
        <Button style={{ minHeight: 48 }} aria-disabled={busy} aria-busy={busy} onClick={refresh}>
          Refresh account status
        </Button>
      )}
    </section>
  );
}
