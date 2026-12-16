"use client";

import { Button, Modal, Result, theme } from "antd";
import { useSyncExternalStore, type CSSProperties } from "react";
import { clearTenantScopedBrowserState } from "@/lib/tenant-workspace";

import { Banner } from "./banner";
import { ErrorPanel } from "./error-panel";
import "./api-error-state.css";

/** The part of a data-provider error this needs (see ApiError in providers/data-provider.ts). */
export type ApiErrorLike = {
  statusCode: number;
  message?: string;
  errors?: Record<string, unknown>;
  problem?: { title?: string; detail?: string | null; code?: string };
  authChallenge?: string;
};

export const STALE_MESSAGE =
  "This item changed since you opened it. Reload to see the latest version.";
export const CONFLICT_MESSAGE = "Someone else changed this at the same time. Reload and try again.";

const noop = () => () => {};
// false during SSR and hydration, true after: a portal-based Modal opened on the server can't hydrate.
const useIsClient = () =>
  useSyncExternalStore(
    noop,
    () => true,
    () => false,
  );

/**
 * One UI state per API status (E1.14), including explicit recovery for fresh-assurance challenges.
 * 422 field errors also land on the form fields themselves (Refine useForm reads `errors`).
 */
export function ApiErrorState({
  error,
  onReload,
  onRetry,
}: {
  error: ApiErrorLike;
  onReload?: () => void;
  onRetry?: () => void;
}) {
  const isClient = useIsClient();
  const { token } = theme.useToken();
  const { statusCode: status, problem } = error;
  const detail = problem?.detail ?? error.message;
  const reload = onReload && (
    <Button type="primary" onClick={onReload}>
      Reload
    </Button>
  );

  switch (status) {
    case 401: {
      const fresh = error.authChallenge?.includes("insufficient_user_authentication");
      const next =
        typeof window === "undefined"
          ? "/"
          : window.location.pathname + window.location.search + window.location.hash;
      const acr = error.authChallenge?.match(/acr_values="?([12])(?:"|\s|,|$)/)?.[1] ?? "2";
      return (
        <Banner
          className="api-session-recovery"
          style={{ "--api-session-focus": token.colorPrimary } as CSSProperties}
          type="warning"
          showIcon
          message={fresh ? "Verify your sign-in" : "Your session has ended"}
          description={
            fresh
              ? "This action needs a recent sign-in. Verify, then reopen the action. Unsaved entries may need to be entered again."
              : "Sign in again to continue."
          }
          action={
            <Button
              onClick={() => {
                try {
                  clearTenantScopedBrowserState(window.localStorage);
                } catch {
                  /* storage can be blocked */
                }
              }}
              href={
                fresh
                  ? `/api/session/verify?${new URLSearchParams({ next, acr })}`
                  : "/api/session/end"
              }
            >
              {fresh ? "Verify sign-in" : "Sign in again"}
            </Button>
          }
        />
      );
    }
    case 404:
      return <Result status="404" title="Not found" subTitle={detail} />;
    case 409:
      // Only a version conflict is "someone else changed this" (#1469, DIG-33). Any other 409 says what it is:
      // an id that already exists, an archived project, a state that refuses the change.
      return problem?.code && problem.code !== "VERSION_CONFLICT" ? (
        <Banner
          type="warning"
          showIcon
          message={problem.title ?? "Conflict"}
          description={problem.detail ?? undefined}
        />
      ) : (
        <Banner
          type="warning"
          showIcon
          message="Conflict"
          description={CONFLICT_MESSAGE}
          action={reload}
        />
      );
    case 412: {
      // The modal is a blocking gate (not closable), so it must always offer a way out.
      const doReload = onReload ?? (() => window.location.reload());
      return (
        <Modal
          open={isClient}
          title="Out of date"
          closable={false}
          footer={
            <Button type="primary" onClick={doReload}>
              Reload
            </Button>
          }
        >
          {STALE_MESSAGE}
        </Modal>
      );
    }
    case 422:
      return (
        <Banner
          type="error"
          showIcon
          message={problem?.title ?? "Check the highlighted fields"}
          description={
            <ul style={{ margin: 0, paddingLeft: 20 }}>
              {Object.entries(error.errors ?? {}).map(([field, msgs]) => (
                <li key={field}>
                  {field}: {[msgs].flat().join(", ")}
                </li>
              ))}
            </ul>
          }
        />
      );
    case 503:
      return (
        <Banner
          type="warning"
          showIcon
          message="Service temporarily unavailable"
          description={detail}
          action={onRetry && <Button onClick={onRetry}>Retry</Button>}
        />
      );
    default:
      return (
        <ErrorPanel
          problem={{
            status,
            title: problem?.title,
            detail: detail ?? undefined,
            code: problem?.code,
          }}
        />
      );
  }
}
