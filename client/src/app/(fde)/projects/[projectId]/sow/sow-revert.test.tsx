import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, test, vi } from "vitest";

import {
  fakeApi,
  problem,
  project,
  renderWithRefine,
} from "@/app/(admin)/admin/projects/test-harness";

import fixture from "../../../../../../e2e/fixtures/sow-ms01.json";
import { REVERT_TITLE, revertWarning } from "./sow-api";
import { SowScreen } from "./sow-screen";

vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn() }) }));

const P = project({ pipeline_state: "SOW_REVIEW" });
const ID = P.id;
const SOW = `GET /projects/${ID}/sow`;
const VERSIONS = `GET /projects/${ID}/sow/versions`;
const REVERT = `POST /projects/${ID}/sow/revert`;

const summary = (version: number, status: string) => ({
  id: `0190f3a2-7b1c-7d4e-8f00-00000000010${version}`,
  version,
  status,
  source: version === 1 ? "GENERATED" : "EDITED",
  sha256: String(version).repeat(64).slice(0, 64),
  parent_version: version === 1 ? null : 1,
  knowledge_version_id: "0190f3a2-7b1c-7d4e-8f00-00000000c0a1",
  error_reason: null,
  author: null,
  created_at: "2026-10-22T10:00:00Z",
});
const detail = (version: number, status: string) => ({
  body: {
    ...summary(version, status),
    content_tiptap: fixture.content_tiptap,
    structured: null,
    citations: [],
  },
});
const impact = {
  body: {
    version: 2,
    base_version: 1,
    affected_sub_skills: [],
    affected_macro_skills: [],
    added_modules: [],
    changed_sections: [],
    reused_sub_skills_count: 3,
  },
};

/** v1 approved, v2 an open scope-change draft (current). */
const scopeChange = (extra: Parameters<typeof fakeApi>[0] = {}): Parameters<typeof fakeApi>[0] => ({
  [`GET /projects`]: { body: { items: [P] } },
  [SOW]: {
    body: {
      sow_id: "0190f3a2-7b1c-7d4e-8f00-00000000a0a1",
      current: summary(2, "IN_REVIEW"),
      approved: summary(1, "APPROVED"),
      etag: '"3"',
    },
  },
  [VERSIONS]: { body: { items: [summary(1, "APPROVED"), summary(2, "IN_REVIEW")] } },
  [`GET /projects/${ID}/sow/versions/2`]: detail(2, "IN_REVIEW"),
  [`GET /projects/${ID}/sow/versions/1`]: detail(1, "APPROVED"),
  [`GET /projects/${ID}/sow/versions/2/impact`]: impact,
  ...extra,
});

afterEach(() => {
  vi.unstubAllGlobals();
  window.sessionStorage.clear();
});

const render = () => renderWithRefine(<SowScreen projectId={ID} />);

describe("revert a scope change to the approved SOW", () => {
  test("an open scope-change draft offers the way back", async () => {
    fakeApi(scopeChange());
    render();
    const button = await screen.findByTestId("sow-revert", {}, { timeout: 5000 });
    expect(button.textContent).toContain("Revert to approved v1");
  });

  test("confirming posts the revert, then reloads the SOW", async () => {
    const api = fakeApi(
      scopeChange({
        [REVERT]: { status: 200, body: summary(1, "APPROVED") },
      }),
    );
    render();
    fireEvent.click(await screen.findByTestId("sow-revert", {}, { timeout: 5000 }));
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getAllByText(REVERT_TITLE).length).toBeGreaterThan(0);
    expect(dialog.textContent).toContain(revertWarning(1, 2)); // what is dropped, what stays
    fireEvent.click(within(dialog).getByRole("button", { name: "Revert" }));
    await waitFor(() =>
      expect(api.calls.some((c) => c.method === "POST" && c.path.endsWith("/sow/revert"))).toBe(
        true,
      ),
    );
    // the screen asks again for the SOW and the versions (the approved one is current now)
    await waitFor(() =>
      expect(api.calls.filter((c) => c.method === "GET" && c.path.endsWith("/sow")).length).toBe(2),
    );
  });

  test("cancelling the confirm posts nothing", async () => {
    const api = fakeApi(scopeChange());
    render();
    fireEvent.click(await screen.findByTestId("sow-revert", {}, { timeout: 5000 }));
    const dialog = await screen.findByRole("dialog");
    fireEvent.click(within(dialog).getByRole("button", { name: "Cancel" }));
    await new Promise((resolve) => setTimeout(resolve, 300)); // the fade-out keeps the node mounted
    expect(api.calls.some((c) => c.method === "POST")).toBe(false);
    expect(screen.getByTestId("sow-revert")).toBeDefined(); // still a scope change
  });

  test("a refusal shows the reason, and the draft stays", async () => {
    fakeApi(
      scopeChange({
        [REVERT]: problem(409, "SOW_GENERATING", "A SOW generation is already running"),
      }),
    );
    render();
    fireEvent.click(await screen.findByTestId("sow-revert", {}, { timeout: 5000 }));
    const dialog = await screen.findByRole("dialog");
    fireEvent.click(within(dialog).getByRole("button", { name: "Revert" }));
    expect(await screen.findByText(/still running/i)).toBeDefined();
    expect(screen.getByTestId("sow-revert")).toBeDefined(); // still a scope change
  });

  test("an unavailable revert keeps its confirmation open and reuses the retry intent", async () => {
    const api = fakeApi(
      scopeChange({
        [REVERT]: [problem(503, "TEMPORARY", "Try later"), { body: summary(1, "APPROVED") }],
      }),
    );
    render();
    fireEvent.click(await screen.findByTestId("sow-revert", {}, { timeout: 5000 }));
    const dialog = await screen.findByRole("dialog");
    fireEvent.click(within(dialog).getByRole("button", { name: "Revert" }));
    await screen.findByText("Try later");
    expect(screen.getByRole("dialog")).toBeDefined();
    await waitFor(() =>
      expect(within(dialog).getByRole("button", { name: "Cancel" })).not.toHaveProperty(
        "disabled",
        true,
      ),
    );
    fireEvent.click(within(dialog).getByRole("button", { name: "Revert" }));
    await waitFor(() => expect(api.calls.filter((c) => c.method === "POST")).toHaveLength(2));
    const keys = api.calls
      .filter((c) => c.method === "POST")
      .map((c) => new Headers(c.init.headers).get("idempotency-key"));
    expect(keys[0]).toBeTruthy();
    expect(keys[1]).toBe(keys[0]);
  });

  test("no scope change, no button: the approved version is the current one", async () => {
    fakeApi({
      [`GET /projects`]: { body: { items: [P] } },
      [SOW]: {
        body: {
          sow_id: "0190f3a2-7b1c-7d4e-8f00-00000000a0a1",
          current: summary(1, "APPROVED"),
          approved: summary(1, "APPROVED"),
          etag: '"1"',
        },
      },
      [VERSIONS]: { body: { items: [summary(1, "APPROVED")] } },
      [`GET /projects/${ID}/sow/versions/1`]: detail(1, "APPROVED"),
    });
    render();
    await screen.findByTestId("sow-screen", {}, { timeout: 5000 });
    expect(screen.queryByTestId("sow-revert")).toBeNull();
  });

  test("while a generation runs the button is disabled", async () => {
    const generating = project({ pipeline_state: "SOW_GENERATING" });
    fakeApi(scopeChange({ [`GET /projects`]: { body: { items: [generating] } } }));
    render();
    const button = await screen.findByTestId("sow-revert", {}, { timeout: 5000 });
    expect((button as HTMLButtonElement).disabled).toBe(true);
  });
});
