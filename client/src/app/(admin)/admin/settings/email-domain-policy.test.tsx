import { fireEvent, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, test, vi } from "vitest";

import type { EmailPolicyImpact, EmailPolicyView } from "@/contracts";

import { fakeApi, problem, renderWithRefine } from "../projects/test-harness";

import { EmailDomainPolicy } from "./email-domain-policy";

const GET = "GET /admin/org/email-policy";
const PUT = "PUT /admin/org/email-policy";
const PREVIEW = "POST /admin/org/email-policy/impact-preview";

const view = (over: Partial<EmailPolicyView> = {}): EmailPolicyView => ({
  mode: "any",
  domains: [],
  is_default: true,
  ...over,
});

const impact = (items: EmailPolicyImpact["items"] = []): EmailPolicyImpact => ({ items });

afterEach(() => vi.unstubAllGlobals());

describe("Email-domain policy (P3: Tenant Admin Security UI)", () => {
  test("loads and shows the saved (default) policy", async () => {
    fakeApi({ [GET]: { body: view(), etag: '"0"' } });
    renderWithRefine(<EmailDomainPolicy callerEmail="admin@acme.example" />);
    const radio = await screen.findByRole("radio", { name: "Any domain (no restriction)" });
    expect((radio as HTMLInputElement).checked).toBe(true);
    expect(screen.getByText("Using the default (open) policy")).toBeDefined();
  });

  test("forbidden: a non-admin sees the forbidden state, not a crash", async () => {
    fakeApi({ [GET]: problem(403, "WRONG_PORTAL") });
    renderWithRefine(<EmailDomainPolicy />);
    expect(await screen.findByText("Forbidden")).toBeDefined();
  });

  test("a save the preview says is safe goes straight through, no warning shown", async () => {
    const saved = view({
      mode: "allowlist",
      domains: [{ domain: "acme.example", kind: "company" }],
    });
    fakeApi({
      [GET]: [
        { body: view(), etag: '"0"' },
        { body: saved, etag: '"1"' },
      ],
      [PREVIEW]: { body: impact() },
      [PUT]: { body: saved, etag: '"1"' },
    });
    renderWithRefine(<EmailDomainPolicy callerEmail="admin@acme.example" />);
    await screen.findByRole("radio", { name: "Any domain (no restriction)" });
    fireEvent.click(screen.getByRole("radio", { name: "Only the domains listed below" }));
    fireEvent.click(screen.getByRole("button", { name: "Add domain" }));
    fireEvent.change(screen.getByLabelText("Domain 1"), { target: { value: "acme.example" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(screen.getByText("Email-domain policy saved")).toBeDefined());
    expect(screen.queryByText("This would lock you out")).toBeNull();
  });

  test("a save that would exclude the caller's own account is gated behind an explicit confirm", async () => {
    const saved = view({
      mode: "allowlist",
      domains: [{ domain: "other.example", kind: "company" }],
    });
    const { calls } = fakeApi({
      [GET]: [
        { body: view(), etag: '"0"' },
        { body: saved, etag: '"1"' },
      ],
      [PREVIEW]: {
        body: impact([{ kind: "member", id: "u1", email: "admin@acme.example", state: "ACTIVE" }]),
      },
      [PUT]: { body: saved, etag: '"1"' },
    });
    renderWithRefine(<EmailDomainPolicy callerEmail="admin@acme.example" />);
    await screen.findByRole("radio", { name: "Any domain (no restriction)" });
    fireEvent.click(screen.getByRole("radio", { name: "Only the domains listed below" }));
    fireEvent.click(screen.getByRole("button", { name: "Add domain" }));
    fireEvent.change(screen.getByLabelText("Domain 1"), { target: { value: "other.example" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));

    const dialog = await screen.findByRole("dialog");
    expect(dialog.textContent).toContain("admin@acme.example");
    expect(calls.some((c) => c.method === "PUT")).toBe(false); // not saved until confirmed

    fireEvent.click(screen.getByRole("button", { name: "Save anyway" }));
    await waitFor(() => expect(calls.some((c) => c.method === "PUT")).toBe(true));
    const put = calls.find((c) => c.method === "PUT")!;
    expect(new Headers(put.init.headers).get("if-match")).toBe('"0"');
  });

  test("cancelling the lock-out confirm leaves the policy unsaved", async () => {
    const { calls } = fakeApi({
      [GET]: { body: view(), etag: '"0"' },
      [PREVIEW]: {
        body: impact([{ kind: "member", id: "u1", email: "admin@acme.example", state: "ACTIVE" }]),
      },
    });
    renderWithRefine(<EmailDomainPolicy callerEmail="admin@acme.example" />);
    await screen.findByRole("radio", { name: "Any domain (no restriction)" });
    fireEvent.click(screen.getByRole("radio", { name: "Only the domains listed below" }));
    fireEvent.click(screen.getByRole("button", { name: "Add domain" }));
    fireEvent.change(screen.getByLabelText("Domain 1"), { target: { value: "other.example" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await screen.findByRole("dialog");
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(calls.some((c) => c.method === "PUT")).toBe(false);
  });

  test("when the preview is unavailable (routed path), it says so openly and still warns from a basic check", async () => {
    fakeApi({
      [GET]: { body: view(), etag: '"0"' },
      [PREVIEW]: problem(503, "FEATURE_UNAVAILABLE"),
    });
    renderWithRefine(<EmailDomainPolicy callerEmail="admin@acme.example" />);
    await screen.findByRole("radio", { name: "Any domain (no restriction)" });
    fireEvent.click(screen.getByRole("radio", { name: "Only the domains listed below" }));
    fireEvent.click(screen.getByRole("button", { name: "Add domain" }));
    fireEvent.change(screen.getByLabelText("Domain 1"), { target: { value: "other.example" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));

    expect(
      await screen.findByText("Lock-out checking isn't available in this environment"),
    ).toBeDefined();
    const dialog = await screen.findByRole("dialog");
    expect(dialog.textContent).toContain("platform's own denylist");
    expect(dialog.textContent).toContain("admin@acme.example");
  });

  test("when the preview is unavailable but the basic check finds no issue, it saves without a confirm, banner still shown", async () => {
    const saved = view({
      mode: "allowlist",
      domains: [{ domain: "acme.example", kind: "company" }],
    });
    const { calls } = fakeApi({
      [GET]: [
        { body: view(), etag: '"0"' },
        { body: saved, etag: '"1"' },
      ],
      [PREVIEW]: problem(503, "FEATURE_UNAVAILABLE"),
      [PUT]: { body: saved, etag: '"1"' },
    });
    renderWithRefine(<EmailDomainPolicy callerEmail="admin@acme.example" />);
    await screen.findByRole("radio", { name: "Any domain (no restriction)" });
    fireEvent.click(screen.getByRole("radio", { name: "Only the domains listed below" }));
    fireEvent.click(screen.getByRole("button", { name: "Add domain" }));
    fireEvent.change(screen.getByLabelText("Domain 1"), { target: { value: "acme.example" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));

    expect(
      await screen.findByText("Lock-out checking isn't available in this environment"),
    ).toBeDefined();
    await waitFor(() => expect(calls.some((c) => c.method === "PUT")).toBe(true));
    expect(screen.queryByText("This would lock you out")).toBeNull();
  });

  const draftAllowlist = async (email: string | undefined, domain = "acme.example") => {
    renderWithRefine(<EmailDomainPolicy callerEmail={email} />);
    await screen.findByRole("radio", { name: "Any domain (no restriction)" });
    fireEvent.click(screen.getByRole("radio", { name: "Only the domains listed below" }));
    fireEvent.click(screen.getByRole("button", { name: "Add domain" }));
    fireEvent.change(screen.getByLabelText("Domain 1"), { target: { value: domain } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
  };

  test("an unknown caller address is never treated as safe: an explicit 'can't confirm' dialog, no save yet", async () => {
    const { calls } = fakeApi({
      [GET]: { body: view(), etag: '"0"' },
      [PREVIEW]: { body: impact() },
    });
    await draftAllowlist("Admin Name"); // the session can carry a display name, not an address
    const dialog = await screen.findByRole("dialog");
    expect(dialog.textContent).toContain("can't confirm");
    expect(calls.some((c) => c.method === "PUT")).toBe(false);
  });

  test("a preview cut at the server limit is never treated as safe", async () => {
    const many = Array.from({ length: 1000 }, (_, i) => ({
      kind: "member",
      id: `0190f3a2-7b1c-7d4e-8f00-${String(i).padStart(12, "0")}`,
      email: `p${i}@old.example`,
      state: "ACTIVE",
    }));
    const { calls } = fakeApi({
      [GET]: { body: view(), etag: '"0"' },
      [PREVIEW]: { body: impact(many) },
    });
    await draftAllowlist("admin@acme.example");
    const dialog = await screen.findByRole("dialog");
    expect(dialog.textContent).toContain("too many people");
    expect(calls.some((c) => c.method === "PUT")).toBe(false);
  });

  test("a 503 that is not FEATURE_UNAVAILABLE is a real failure: shown, nothing saved", async () => {
    const { calls } = fakeApi({
      [GET]: { body: view(), etag: '"0"' },
      [PREVIEW]: problem(503, "TEMPORARY"),
    });
    await draftAllowlist("admin@acme.example", "other.example");
    await screen.findByRole("alert");
    expect(calls.some((c) => c.method === "PUT")).toBe(false);
    expect(screen.queryByText("Lock-out checking isn't available in this environment")).toBeNull();
  });

  test("a body that is not a policy shows 'couldn't be read' instead of crashing the page", async () => {
    fakeApi({ [GET]: { body: {}, etag: '"0"' } });
    renderWithRefine(<EmailDomainPolicy callerEmail="admin@acme.example" />);
    expect(await screen.findByText("The email-domain policy couldn't be read")).toBeDefined();
    expect(screen.queryByRole("button", { name: "Save" })).toBeNull();
  });
});
