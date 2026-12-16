"use client";

import { Button } from "antd";
import { useId } from "react";

import { useStatusRead } from "@/components/status/use-status-read";
import { ApiErrorState, Banner } from "@/components/ui-kit";

type SmtpStatusResponse = {
  configured: boolean;
  host_set: boolean;
  from_set: boolean;
  last_send: { ok: boolean; at: string | null; error_class: string | null };
};

/** Operator-only status. Configuration and secrets stay with the worker environment. */
export function SmtpStatus() {
  const heading = useId();
  const { data, error, busy, refresh } = useStatusRead<SmtpStatusResponse>("/admin/smtp/status");
  const title = !data
    ? "Reading email delivery status…"
    : !data.configured
      ? "Email is not configured"
      : !data.last_send.at
        ? "Email is configured; no delivery attempt recorded"
        : data.last_send.ok
          ? "Email is configured and the last send succeeded"
          : "Email is configured; the last send failed";
  return (
    <section aria-labelledby={heading} style={{ marginBottom: 24, overflowWrap: "anywhere" }}>
      <h2 id={heading}>Email delivery</h2>
      <p>
        Platform email delivery status. Configuration is managed by the operator outside this page.
      </p>
      {data && (
        <Banner
          type={!data.configured || (data.last_send.at && !data.last_send.ok) ? "warning" : "info"}
          message={title}
          description={
            <div>
              <p>
                Host: {data.host_set ? "set" : "not set"}. Sender:{" "}
                {data.from_set ? "set" : "not set"}.
              </p>
              {data.last_send.at && (
                <p>
                  Last attempt: <time dateTime={data.last_send.at}>{data.last_send.at}</time>.
                </p>
              )}
              {data.last_send.at && !data.last_send.ok && (
                <p>Error class: {data.last_send.error_class ?? "Unavailable"}.</p>
              )}
              <p>
                This reports the latest relay attempt; it does not guarantee delivery of a
                particular invitation.
              </p>
            </div>
          }
        />
      )}
      {!data && !error && <p role="status">{title}</p>}
      {error &&
        ([401, 403].includes(error.statusCode) ? (
          <ApiErrorState error={error} />
        ) : (
          <p role="alert">
            {data ? "The last reported status is shown. " : ""}Email delivery status is currently
            unavailable. Try again later.
          </p>
        ))}
      {(!error || ![401, 403].includes(error.statusCode)) && (
        <Button
          style={{ marginTop: 12, minHeight: 48 }}
          aria-disabled={busy}
          aria-busy={busy}
          onClick={refresh}
        >
          Refresh email status
        </Button>
      )}
    </section>
  );
}
