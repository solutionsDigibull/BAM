import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";

import { fakeApi, problem } from "../projects/test-harness";
import { SmtpStatus } from "../settings/smtp-status";
import { ProvisioningStatus } from "./provisioning-status";

const operationId = "d37cd201-5708-4d64-81e9-ce972e44d73e";
const path = `GET /admin/provisioning-operations/${operationId}`;
const operation = (checkpoint: string) => ({
  operation_id: operationId,
  source_kind: "CREATE",
  checkpoint,
  subject_email: "new@example.com",
  created_at: "2026-12-13T00:00:00Z",
  updated_at: "2026-12-13T00:01:00Z",
  fence: 1,
});
afterEach(() => {
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

test("polls checkpoints to COMPLETE without issuing a command", async () => {
  const { calls } = fakeApi({
    [path]: [
      { body: operation("PENDING") },
      { body: operation("ACTIVE") },
      { body: operation("COMPLETE") },
    ],
  });
  render(<ProvisioningStatus operationId={operationId} />);
  await screen.findByText(/Checkpoint: PENDING/);
  await screen.findByText(/Checkpoint: ACTIVE/, {}, { timeout: 4000 });
  await screen.findByText(/Account setup is complete/, {}, { timeout: 4000 });
  expect(calls).toHaveLength(3);
  expect(calls.every((call) => call.method === "GET")).toBe(true);
}, 15000);

test("concealed 404 keeps an honest receipt and supports read-only retry", async () => {
  const { calls } = fakeApi({
    [path]: [problem(404, "NOT_FOUND"), { body: operation("REFUSED") }],
  });
  render(<ProvisioningStatus operationId={operationId} />);
  await screen.findByText(/Operation status is unavailable to this account/);
  expect(screen.queryByText(/Account setup is complete/)).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Refresh account status" }));
  await screen.findByText(/Checkpoint: REFUSED/);
  expect(calls).toHaveLength(2);
});

test("does not poll a hidden tab and aborts its read when removed", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn((_url, init: RequestInit) => {
      return new Promise((_resolve, reject) => {
        init.signal?.addEventListener("abort", () =>
          reject(new DOMException("Aborted", "AbortError")),
        );
      });
    }),
  );
  const hidden = vi.spyOn(document, "hidden", "get").mockReturnValue(true);
  const { unmount } = render(<ProvisioningStatus operationId={operationId} />);
  expect(fetch).not.toHaveBeenCalled();
  hidden.mockReturnValue(false);
  act(() => document.dispatchEvent(new Event("visibilitychange")));
  await waitFor(() => expect(fetch).toHaveBeenCalledTimes(1));
  const signal = vi.mocked(fetch).mock.calls[0]![1]!.signal;
  unmount();
  expect(signal?.aborted).toBe(true);
  hidden.mockRestore();
});

test("SMTP shows configuration, no-history, failure and recovery without secret fields", async () => {
  const status = (over = {}) => ({
    configured: true,
    host_set: true,
    from_set: true,
    last_send: { ok: false, at: null, error_class: null },
    password: "must-never-render",
    ...over,
  });
  fakeApi({
    "GET /admin/smtp/status": [
      { body: status() },
      {
        body: status({
          last_send: { ok: false, at: "2026-12-13T00:00:00Z", error_class: "ConnectionError" },
        }),
      },
      { body: status({ last_send: { ok: true, at: "2026-12-13T00:01:00Z", error_class: null } }) },
      { body: status({ configured: false, host_set: false }) },
    ],
  });
  render(<SmtpStatus />);
  await screen.findByText(/no delivery attempt recorded/);
  fireEvent.click(screen.getByRole("button", { name: "Refresh email status" }));
  await screen.findByText(/the last send failed/);
  expect(screen.getByText(/ConnectionError/)).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Refresh email status" }));
  await screen.findByText(/the last send succeeded/);
  fireEvent.click(screen.getByRole("button", { name: "Refresh email status" }));
  await screen.findByText("Email is not configured");
  expect(screen.queryByText("must-never-render")).toBeNull();
});

test("SMTP permission failure has no automatic retry", async () => {
  const { calls } = fakeApi({ "GET /admin/smtp/status": problem(403, "FORBIDDEN") });
  render(<SmtpStatus />);
  await waitFor(() => expect(calls).toHaveLength(1));
  await waitFor(() =>
    expect(screen.queryByRole("button", { name: "Refresh email status" })).toBeNull(),
  );
});
