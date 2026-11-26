// #1200 (BUG-15, FT-82): an approved SOW shows who approved it and when, from the version itself, so it
// still shows after a reload or for an approval made in another session. No approve click happens here.
import { screen } from "@testing-library/react";
import { afterEach, describe, expect, test, vi } from "vitest";

import { fakeApi, project, renderWithRefine } from "@/app/(admin)/admin/projects/test-harness";

import fixture from "../../../../../../e2e/fixtures/sow-ms01.json";
import { approvalOf } from "./sow-approve";
import { SowScreen } from "./sow-screen";

vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn() }) }));

const P = project({ pipeline_state: "WORKFLOW_CREATED" });
const ID = P.id;
const APPROVER = "0190f3a2-7b1c-7d4e-8f00-0000000fde01";
const AT = "2026-11-26T11:11:30Z";

const summary = (approved: boolean) => ({
  id: "0190f3a2-7b1c-7d4e-8f00-000000000101",
  version: 1,
  status: approved ? "APPROVED" : "IN_REVIEW",
  source: "GENERATED",
  sha256: "ab".repeat(32),
  parent_version: null,
  knowledge_version_id: "0190f3a2-7b1c-7d4e-8f00-00000000c0a1",
  error_reason: null,
  author: null, // a generated version has no author: that is not the approver
  created_at: "2026-11-26T11:11:04Z",
  approved_by: approved ? APPROVER : null,
  approved_at: approved ? AT : null,
});

afterEach(() => {
  vi.unstubAllGlobals();
  window.sessionStorage.clear();
});

function serve(approved: boolean) {
  const s = summary(approved);
  fakeApi({
    "GET /projects": { body: { items: [P] } },
    [`GET /projects/${ID}/sow`]: {
      body: { sow_id: "s1", current: s, approved: approved ? s : null, etag: '"1"' },
    },
    [`GET /projects/${ID}/sow/versions`]: { body: { items: [s] } },
    [`GET /projects/${ID}/sow/versions/1`]: {
      body: { ...s, content_tiptap: fixture.content_tiptap, structured: null, citations: [] },
    },
  });
  renderWithRefine(<SowScreen projectId={ID} />);
}

describe("#1200 the approver and time of an approved SOW", () => {
  test("test_1200_t05_an_approved_version_opened_fresh_shows_approver_and_time", async () => {
    serve(true);
    const banner = await screen.findByTestId("sow-locked", {}, { timeout: 5000 });
    const details = await screen.findByTestId("sow-approval");
    expect(banner.contains(details)).toBe(true);
    expect(details.textContent).toContain(`v1 approved by ${APPROVER} on`);
    expect(details.textContent).toContain(new Date(AT).toLocaleString());
  });

  test("test_1200_t05b_approvalOf_is_null_until_a_version_is_approved", () => {
    expect(approvalOf(undefined)).toBeNull();
    expect(approvalOf(summary(false) as never)).toBeNull();
    expect(approvalOf(summary(true) as never)).toMatchObject({
      version: 1,
      approved_by: APPROVER,
      approved_at: AT,
      sha256: "ab".repeat(32),
    });
  });
});
