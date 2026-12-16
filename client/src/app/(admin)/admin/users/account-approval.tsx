"use client";

import { Button, Form, Input, type InputRef, Typography } from "antd";
import { useEffect, useRef, useState } from "react";

import { verifyAdminApproval } from "@/app/(auth)/actions";
import { Banner, PendingSubmitButton } from "@/components/ui-kit";
import { SESSION_END_PATH } from "@/lib/session-ended";
import { API_BASE, toApiError } from "@/providers/data-provider";

import { ProvisioningStatus } from "./provisioning-status";

type Issued = { approval_id: string; expires_in_seconds: number };
type Confirmed = { state: "CONSUMED"; operation_id: string | null };
type Failure = { message: string; kind: "retry" | "restart" | "verify" | "signin" | "denied" };

/** These are the API's accepted-command results, not a claim that provisioning has completed. */
export function ApprovalReceipt({ result }: { result: Confirmed }) {
  return (
    <Banner
      type="info"
      message="Approval confirmed"
      description={
        <div>
          <p>
            Approval state: {result.state}. Approval confirmation is separate from account setup.
          </p>
          {result.operation_id ? (
            <>
              <p>
                Operation reference:{" "}
                <Typography.Text copyable>{result.operation_id}</Typography.Text>
              </p>
              <ProvisioningStatus key={result.operation_id} operationId={result.operation_id} />
            </>
          ) : (
            <p>This approval was already confirmed. No new operation was created.</p>
          )}
        </div>
      }
    />
  );
}

/** Approval IDs and codes stay in component memory; they never enter URLs or browser storage. */
export function AccountApproval({
  email,
  onBack,
  onQueued,
  onBusyChange,
}: {
  email: string;
  onBack: () => void;
  onQueued?: () => void;
  onBusyChange?: (busy: boolean) => void;
}) {
  const [issued, setIssued] = useState<Issued | null>(null);
  const [confirmed, setConfirmed] = useState<Confirmed | null>(null);
  const [failure, setFailure] = useState<Failure | null>(null);
  const [busy, setBusy] = useState(false);
  const [form] = Form.useForm<{ code: string }>();
  const codeRef = useRef<InputRef>(null);
  const headingRef = useRef<HTMLHeadingElement>(null);
  const inFlight = useRef(false);
  // Keep the same key after an ambiguous network failure, so retry cannot create a second intent.
  const requestKey = useRef<string | null>(null);
  const confirmKey = useRef<string | null>(null);
  const confirmCode = useRef<string | undefined>(undefined);

  useEffect(() => {
    if (issued && !confirmed) codeRef.current?.focus();
    else headingRef.current?.focus();
  }, [issued, confirmed]);

  const submit = async (values?: { code: string }) => {
    if (inFlight.current || confirmed) return;
    inFlight.current = true;
    setBusy(true);
    onBusyChange?.(true);
    setFailure(null);
    try {
      if (issued && confirmCode.current !== values?.code) {
        confirmKey.current = null;
        confirmCode.current = values?.code;
      }
      const keyRef = issued ? confirmKey : requestKey;
      keyRef.current ??= crypto.randomUUID();
      const response = await fetch(
        `${API_BASE}/admin/account-approvals${issued ? `/${encodeURIComponent(issued.approval_id)}/confirm` : ""}`,
        {
          method: "POST",
          credentials: "same-origin",
          headers: { "content-type": "application/json", "Idempotency-Key": keyRef.current },
          body: JSON.stringify(
            issued ? { code: values?.code } : { purpose: "CREATE", target_email: email },
          ),
        },
      );
      if (!response.ok) {
        const error = await toApiError(response);
        if (response.status === 401) {
          const challenge = response.headers.get("www-authenticate") ?? "";
          setFailure({
            kind: challenge.includes("insufficient_user_authentication") ? "verify" : "signin",
            message: challenge.includes("insufficient_user_authentication")
              ? "Verify your sign-in with multi-factor authentication, then start a new approval. Approval codes are tied to the session that requested them."
              : "Your session has ended. Sign in again, then start a new approval.",
          });
        } else if (issued && response.status === 400) {
          form.setFields([
            {
              name: "code",
              errors: ["The approval code is not correct. Check the email and try again."],
            },
          ]);
          codeRef.current?.focus();
        } else {
          const restart = [404, 410, 423].includes(response.status);
          setFailure({
            kind: restart
              ? "restart"
              : [403, 422, 429].includes(response.status)
                ? "denied"
                : "retry",
            message: error.message || "Account approval is unavailable. Try again.",
          });
        }
        return;
      }
      if (issued) {
        const result = (await response.json()) as Confirmed;
        setConfirmed(result);
        confirmCode.current = undefined;
        form.resetFields();
        onQueued?.();
      } else setIssued((await response.json()) as Issued);
    } catch {
      setFailure({
        kind: "retry",
        message: "Could not reach the server. Your details are preserved; try again.",
      });
    } finally {
      inFlight.current = false;
      setBusy(false);
      onBusyChange?.(false);
    }
  };

  const blocked = failure && failure.kind !== "retry";
  return (
    <section aria-labelledby="approval-heading">
      <h2 id="approval-heading" ref={headingRef} tabIndex={-1}>
        Approve admin account
      </h2>
      {confirmed ? (
        <ApprovalReceipt result={confirmed} />
      ) : (
        <>
          <p>
            Create an Admin account for <strong>{email}</strong>. This flow grants the Admin role
            only.
          </p>
          <p>
            A six-digit approval code will be emailed to your own verified mailbox. The invited user
            receives their account setup email separately.
          </p>
          <div aria-live="polite" aria-atomic="true">
            {failure && <Banner type="error" message={failure.message} />}
          </div>
          {failure?.kind === "verify" && (
            <form action={verifyAdminApproval}>
              <PendingSubmitButton>Verify sign-in</PendingSubmitButton>
            </form>
          )}
          {failure?.kind === "signin" && <Button href={SESSION_END_PATH}>Sign in again</Button>}
          {failure?.kind === "restart" && (
            <Button
              onClick={() => {
                setIssued(null);
                setFailure(null);
                form.resetFields();
                requestKey.current = null;
                confirmKey.current = null;
              }}
            >
              Start a new approval
            </Button>
          )}
          {!blocked &&
            (issued ? (
              <Form
                form={form}
                layout="vertical"
                onFinish={(values) => void submit(values)}
                disabled={busy}
                scrollToFirstError={{ focus: true }}
              >
                <p>
                  The code expires {Math.ceil(issued.expires_in_seconds / 60)} minutes after it was
                  sent. If it expires, start a new approval.
                </p>
                <Form.Item
                  name="code"
                  label="Approval code (6 digits)"
                  validateTrigger="onBlur"
                  rules={[
                    { required: true, message: "Enter the approval code from your email." },
                    { pattern: /^[0-9]{6}$/, message: "Enter exactly 6 digits." },
                  ]}
                >
                  <Input
                    ref={codeRef}
                    name="code"
                    type="text"
                    inputMode="numeric"
                    autoComplete="one-time-code"
                    autoCapitalize="none"
                    autoCorrect="off"
                    spellCheck={false}
                    maxLength={6}
                    required
                    style={{ fontSize: 16, minHeight: 48 }}
                  />
                </Form.Item>
                <Button
                  type="primary"
                  htmlType="submit"
                  loading={busy}
                  aria-label="Confirm approval"
                >
                  Confirm approval
                </Button>
              </Form>
            ) : (
              <Button
                type="primary"
                loading={busy}
                aria-label="Send approval code"
                onClick={() => void submit()}
              >
                Send approval code
              </Button>
            ))}
        </>
      )}
      {!confirmed && (
        <Button disabled={busy} onClick={onBack} style={{ marginTop: 16 }}>
          Back to invitation
        </Button>
      )}
    </section>
  );
}
