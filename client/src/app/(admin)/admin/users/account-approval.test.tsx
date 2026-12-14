import { configure, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { fakeApi, problem, renderWithRefine } from "../projects/test-harness";
import { AccountApproval } from "./account-approval";
import { InviteDialog } from "./invite-dialog";

vi.mock("@/app/(auth)/actions", () => ({ verifyAdminApproval: vi.fn() }));
// Multi-step dialogs need rendering time on a shared regression worker.
configure({ asyncUtilTimeout: 8_000 });

afterEach(() => vi.unstubAllGlobals());
const issued = { approval_id: "d37cd201-5708-4d64-81e9-ce972e44d73d", expires_in_seconds: 600 };
const intent = "POST /admin/account-approvals";
const confirm = `${intent}/${issued.approval_id}/confirm`;
const open = () => renderWithRefine(<AccountApproval email="new@example.com" onBack={() => {}} />);
const issueCode = async () => {
  fireEvent.click(await screen.findByRole("button", { name: "Send approval code" }));
  return screen.findByLabelText("Approval code (6 digits)");
};

describe("privileged account approval", () => {
  it("SF-13 routes an admin invitation refusal into approval with the email preserved", async () => {
    fakeApi({
      "POST /admin/users/invite": problem(
        403,
        "FORBIDDEN",
        "The admin role is granted only through an approval (POST /admin/privileged-accounts/intent).",
      ),
    });
    renderWithRefine(<InviteDialog onClose={() => {}} onInvited={vi.fn()} />);
    const dialog = within(await screen.findByRole("dialog"));
    fireEvent.change(dialog.getByLabelText("Email"), { target: { value: "new@example.com" } });
    fireEvent.click(dialog.getByLabelText("Admin"));
    fireEvent.submit(dialog.getByLabelText("Email").closest("form")!);
    expect(await dialog.findByRole("button", { name: "Send approval code" })).toBeTruthy();
    expect(dialog.getByText("new@example.com")).toBeTruthy();
    fireEvent.click(dialog.getByRole("button", { name: "Back to invitation" }));
    expect((dialog.getByLabelText("Email") as HTMLInputElement).value).toBe("new@example.com");
  }, 20_000);

  it("posts server-owned-scope-free intent, accepts a leading-zero OTP, then shows only queued state", async () => {
    const api = fakeApi({
      [intent]: { body: issued },
      [confirm]: { body: { state: "CONSUMED", operation_id: "op-123" } },
    });
    open();
    const code = await issueCode();
    expect(document.activeElement).toBe(code);
    expect(code.getAttribute("autocomplete")).toBe("one-time-code");
    fireEvent.change(code, { target: { value: "012345" } });
    fireEvent.submit(code.closest("form")!);
    expect(await screen.findByText("Approval confirmed")).toBeTruthy();
    expect(screen.getByText(/Approval confirmation is separate from account setup/)).toBeTruthy();
    expect(JSON.parse(String(api.calls[0]!.init.body))).toEqual({
      purpose: "CREATE",
      target_email: "new@example.com",
    });
    expect(JSON.parse(String(api.calls[1]!.init.body))).toEqual({ code: "012345" });
    expect(
      api.calls
        .filter((c) => c.method === "POST")
        .every((c) => c.path.startsWith("/admin/account-approvals")),
    ).toBe(true);
    expect(screen.queryByRole("textbox")).toBeNull();
  });

  it("preserves the intent idempotency key across an ambiguous failure and retries an incorrect code", async () => {
    const api = fakeApi({
      [intent]: [problem(503, "SERVICE_UNAVAILABLE"), { body: issued }],
      [confirm]: [
        problem(400, "VALIDATION_ERROR"),
        { body: { state: "CONSUMED", operation_id: null } },
      ],
    });
    open();
    fireEvent.click(screen.getByRole("button", { name: "Send approval code" }));
    await screen.findByText("SERVICE_UNAVAILABLE");
    const code = await issueCode();
    const headers = api.calls
      .slice(0, 2)
      .map((c) => new Headers(c.init.headers).get("idempotency-key"));
    expect(headers[0]).toBe(headers[1]);
    fireEvent.change(code, { target: { value: "000001" } });
    fireEvent.submit(code.closest("form")!);
    await screen.findByText(/The approval code is not correct/);
    expect((code as HTMLInputElement).value).toBe("000001");
    fireEvent.change(code, { target: { value: "000002" } });
    fireEvent.submit(code.closest("form")!);
    expect(await screen.findByText(/already confirmed/)).toBeTruthy();
    expect(new Headers(api.calls[2]!.init.headers).get("idempotency-key")).not.toBe(
      new Headers(api.calls[3]!.init.headers).get("idempotency-key"),
    );
  });

  it("shows step-up for an authentication challenge and never silently retries it", async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(JSON.stringify({ detail: "Sign-in verification required" }), {
        status: 401,
        headers: {
          "www-authenticate":
            'Bearer error="insufficient_user_authentication", acr_values="2", max_age="300"',
        },
      }),
    );
    vi.stubGlobal("fetch", fetchMock);
    open();
    fireEvent.click(screen.getByRole("button", { name: "Send approval code" }));
    expect(await screen.findByRole("button", { name: "Verify sign-in" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Send approval code" })).toBeNull();
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("ordinary session expiry clears the stale session before sign-in", async () => {
    fakeApi({ [intent]: problem(401, "UNAUTHENTICATED", "Your session has ended.") });
    open();
    fireEvent.click(screen.getByRole("button", { name: "Send approval code" }));
    const signin = await screen.findByRole("link", { name: "Sign in again" });
    expect(signin.getAttribute("href")).toBe("/api/session/end");
    expect(screen.queryByRole("button", { name: "Verify sign-in" })).toBeNull();
  });

  it("expired or locked approval offers restart without reusing a code", async () => {
    fakeApi({
      [intent]: { body: issued },
      [confirm]: problem(410, "GONE", "This approval has expired. Start a new one."),
    });
    open();
    const code = await issueCode();
    fireEvent.change(code, { target: { value: "123456" } });
    fireEvent.submit(code.closest("form")!);
    fireEvent.click(await screen.findByRole("button", { name: "Start a new approval" }));
    await waitFor(() => expect(screen.queryByRole("textbox")).toBeNull());
    expect(screen.getByRole("button", { name: "Send approval code" })).toBeTruthy();
  });
});
