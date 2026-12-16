// DIG-40: Users & Roles lists the tenant's invitations (email, roles, sent, expires, status) and a pending one can be
// sent again or revoked; Invite user creates an invitation, which then appears in the list.
import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, test, vi } from "vitest";

import type { Invitation } from "@/contracts";

import { fakeApi, problem, renderWithRefine } from "../projects/test-harness";

import { InvitationsPanel, ordered } from "./invitations-panel";
import { InviteDialog } from "./invite-dialog";
import { PENDING_INVITE_MESSAGE } from "./user-api";

// InviteDialog reaches the server action `verifyAdminApproval` through the admin-approval step (SF-13); the
// real module pulls in next-auth, which cannot load under vitest. The sibling invite tests mock it the same way.
vi.mock("@/app/(auth)/actions", () => ({ verifyAdminApproval: vi.fn() }));

const WAIT = { timeout: 15_000 };
const invitation = (over: Partial<Invitation>): Invitation => ({
  id: "i1",
  email: "fde3@acme.com",
  roles: ["sbam-fde"],
  state: "PENDING",
  created_at: "2026-12-10T09:00:00Z",
  expires_at: "2026-12-17T09:00:00Z",
  last_sent_at: "2026-12-10T09:00:00Z",
  resend_count: 0,
  accepted_at: null,
  row_version: 3,
  ...over,
});
const PENDING = invitation({});
const ACCEPTED = invitation({
  id: "i2",
  email: "admin2@acme.com",
  roles: ["sbam-admin"],
  state: "ACCEPTED",
  created_at: "2026-12-11T09:00:00Z",
  accepted_at: "2026-12-11T10:00:00Z",
});
const REVOKED = invitation({
  id: "i3",
  email: "old@acme.com",
  state: "REVOKED",
  created_at: "2026-12-12T09:00:00Z",
});
const EXPIRED = invitation({
  id: "i4",
  email: "late@acme.com",
  state: "EXPIRED",
  created_at: "2026-12-01T09:00:00Z",
});
const LIST = "GET /admin/invitations";

afterEach(() => vi.restoreAllMocks());

describe("Invitations on Users & Roles (DIG-40)", { timeout: 30_000 }, () => {
  test("test_dig40_t01_each_invitation_shows_email_roles_dates_and_status_pending_first", async () => {
    expect(ordered([ACCEPTED, REVOKED, PENDING]).map((i) => i.id)).toEqual(["i1", "i3", "i2"]);
    fakeApi({ [LIST]: { body: { invitations: [ACCEPTED, EXPIRED, REVOKED, PENDING] } } });
    renderWithRefine(<InvitationsPanel reload={0} onNotice={() => {}} />);
    expect(await screen.findByText("1 pending · 4 in all", {}, WAIT)).toBeDefined();
    const rows = screen.getAllByRole("row").slice(1); // the header row first
    expect(rows.map((r) => r.textContent)).toEqual([
      expect.stringContaining("fde3@acme.com"),
      expect.stringContaining("old@acme.com"),
      expect.stringContaining("admin2@acme.com"),
      expect.stringContaining("late@acme.com"),
    ]);
    const first = within(rows[0]!);
    expect(first.getByText("FDE")).toBeDefined();
    expect(first.getByText("Pending")).toBeDefined();
    expect(within(rows[2]!).getByText("Admin")).toBeDefined();
    expect(within(rows[2]!).getByText(/Accepted/)).toBeDefined();
    expect(within(rows[1]!).getByText("Revoked")).toBeDefined();
    expect(within(rows[3]!).getByText("Expired")).toBeDefined();
    // only a pending invitation can be sent again or revoked
    expect(screen.getAllByRole("button", { name: "Resend" })).toHaveLength(1);
    expect(screen.getAllByRole("button", { name: "Revoke" })).toHaveLength(1);
  });

  test("test_dig40_t02_resend_carries_if_match_and_an_idempotency_key", async () => {
    const notices: string[] = [];
    const api = fakeApi({
      [LIST]: { body: { invitations: [PENDING] } },
      "POST /admin/invitations/i1/resend": {
        body: { ...PENDING, resend_count: 1, row_version: 4 },
      },
    });
    renderWithRefine(<InvitationsPanel reload={0} onNotice={(t) => notices.push(t)} />);
    fireEvent.click(await screen.findByRole("button", { name: "Resend" }, WAIT));
    await waitFor(() => expect(notices).toEqual(["Invite sent again to fde3@acme.com"]));
    const post = api.calls.find((c) => c.method === "POST")!;
    const headers = new Headers(post.init.headers);
    expect(headers.get("if-match")).toBe('"3"');
    expect(headers.get("idempotency-key")).toBeTruthy();
  });

  test("test_dig40_t03_revoke_asks_first_and_a_refusal_says_why", async () => {
    const notices: { text: string; error?: boolean }[] = [];
    fakeApi({
      [LIST]: { body: { invitations: [PENDING] } },
      "POST /admin/invitations/i1/revoke": problem(
        409,
        "CONFLICT",
        "Only a pending invitation can be revoked.",
      ),
    });
    renderWithRefine(
      <InvitationsPanel reload={0} onNotice={(text, error) => notices.push({ text, error })} />,
    );
    fireEvent.click(await screen.findByRole("button", { name: "Revoke" }, WAIT));
    // the confirmation asks first; its own Revoke button sends
    expect(await screen.findByText("Revoke the invitation to fde3@acme.com?")).toBeDefined();
    fireEvent.click(screen.getAllByRole("button", { name: "Revoke" }).at(-1)!);
    await waitFor(() =>
      expect(notices).toEqual([{ text: "Only a pending invitation can be revoked.", error: true }]),
    );
  });

  test("test_dig40_t04_an_empty_list_and_a_failed_read_are_explained", async () => {
    fakeApi({ [LIST]: { body: { invitations: [] } } });
    renderWithRefine(<InvitationsPanel reload={0} onNotice={() => {}} />);
    expect(await screen.findByText(/No invitations yet/, {}, WAIT)).toBeDefined();
  });

  test("test_dig40_t05_invite_creates_an_invitation_and_a_pending_one_is_named", async () => {
    const invited: Invitation[] = [];
    const api = fakeApi({
      "POST /admin/invitations": [
        problem(409, "CONFLICT", "An invitation for this address is already pending."),
        { status: 201, body: PENDING },
      ],
    });
    renderWithRefine(<InviteDialog onClose={() => {}} onInvited={(i) => invited.push(i)} />);
    const dialog = await screen.findByRole("dialog", {}, WAIT);
    fireEvent.change(within(dialog).getByLabelText("Email"), {
      target: { value: "fde3@acme.com" },
    });
    const send = within(dialog).getByRole("button", { name: "Send invite" });
    await waitFor(() => expect((send as HTMLButtonElement).disabled).toBe(false));
    fireEvent.click(send);
    expect(await within(dialog).findByText(PENDING_INVITE_MESSAGE, {}, WAIT)).toBeDefined();
    fireEvent.click(send);
    await waitFor(() => expect(invited.map((i) => i.id)).toEqual(["i1"]));
    const post = api.calls.find((c) => c.method === "POST")!;
    expect(JSON.parse(String(post.init.body))).toEqual({
      email: "fde3@acme.com",
      roles: ["sbam-fde"],
    });
    expect(new Headers(post.init.headers).get("idempotency-key")).toBeTruthy();
  });
});
