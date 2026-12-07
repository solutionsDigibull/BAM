import { render as rtl, screen } from "@testing-library/react";
import { afterEach, describe, expect, test, vi } from "vitest";

import { fakeApi, project, renderWithRefine } from "@/app/(admin)/admin/projects/test-harness";
import type { SowVerification } from "@/contracts";

import fixture from "../../../../../../e2e/fixtures/sow-ms01.json";
import { unverifiedWarning } from "./sow-api";
import { ApproveDialog } from "./sow-approve";
import { SowScreen } from "./sow-screen";

vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn() }) }));

const P = project({ pipeline_state: "SOW_REVIEW" });
const ID = P.id;

const summary = (verification: SowVerification | null) => ({
  id: "0190f3a2-7b1c-7d4e-8f00-000000000101",
  version: 1,
  status: "IN_REVIEW",
  source: "GENERATED",
  sha256: "ab".repeat(32),
  parent_version: null,
  knowledge_version_id: "0190f3a2-7b1c-7d4e-8f00-00000000c0a1",
  error_reason: null,
  author: null,
  created_at: "2026-10-22T10:00:00Z",
  verification,
});

function show(verification: SowVerification | null) {
  fakeApi({
    "GET /projects": { body: { items: [P] } },
    [`GET /projects/${ID}/sow`]: {
      body: {
        sow_id: "0190f3a2-7b1c-7d4e-8f00-00000000a0a1",
        current: summary(verification),
        approved: null,
        etag: '"1"',
      },
    },
    [`GET /projects/${ID}/sow/versions`]: { body: { items: [summary(verification)] } },
    [`GET /projects/${ID}/sow/versions/1`]: {
      body: {
        ...summary(verification),
        content_tiptap: fixture.content_tiptap,
        structured: null,
        citations: [],
      },
    },
  });
  renderWithRefine(<SowScreen projectId={ID} />);
}

afterEach(() => {
  vi.unstubAllGlobals();
  window.sessionStorage.clear();
});

describe("DF-30: a partially verified SOW is flagged to the FDE (#1431)", () => {
  test("df30 the banner names the modules that kept their unchecked first draft", async () => {
    show({ unverified_modules: ["M-ACCESS", "M-QUALITY"], first_pass_used: false });
    const banner = await screen.findByTestId("sow-unverified", {}, { timeout: 5000 });
    expect(banner.textContent).toContain("Partially verified: modules M-ACCESS, M-QUALITY");
    expect(banner.textContent).toContain("Review them before you approve, or regenerate.");
  });

  test("df30 a SOW that fell back to its first pass says it is the first draft", async () => {
    show({ unverified_modules: [], first_pass_used: true });
    const banner = await screen.findByTestId("sow-unverified", {}, { timeout: 5000 });
    expect(banner.textContent).toContain("this is the first draft of the SOW");
  });

  test("df30 a fully checked SOW shows no warning", async () => {
    show(null);
    await screen.findByRole("button", { name: /Approve/ }, { timeout: 5000 });
    expect(screen.queryByTestId("sow-unverified")).toBeNull();
  });

  test("df30 the approve dialog repeats the warning, and Approve still works", () => {
    const onConfirm = vi.fn();
    const unverified = unverifiedWarning({ unverified_modules: ["M-2"], first_pass_used: false });
    rtl(
      <ApproveDialog
        open
        version={1}
        sha256={"ab".repeat(32)}
        unverified={unverified}
        busy={false}
        onConfirm={onConfirm}
        onCancel={() => {}}
      />,
    );
    expect(screen.getByTestId("approve-unverified").textContent).toContain("module M-2");
    screen.getByRole("button", { name: "Confirm approval" }).click();
    expect(onConfirm).toHaveBeenCalledOnce(); // a warning, never a block
  });

  test("df30 the wording: one module, several, the first pass, nothing to say", () => {
    expect(unverifiedWarning(null)).toBeNull();
    expect(unverifiedWarning({})).toBeNull();
    expect(unverifiedWarning({ unverified_modules: [] })).toBeNull();
    expect(unverifiedWarning({ unverified_modules: ["M-1"] })?.message).toBe(
      "Partially verified: module M-1",
    );
    expect(unverifiedWarning({ unverified_modules: ["M-1", "M-2"] })?.message).toBe(
      "Partially verified: modules M-1, M-2",
    );
    expect(unverifiedWarning({ first_pass_used: true, unverified_modules: ["M-1"] })?.message).toBe(
      "Partially verified: this is the first draft of the SOW",
    );
  });
});
