import { fireEvent, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, test, vi } from "vitest";

import {
  fakeApi,
  problem,
  project,
  renderWithRefine,
} from "@/app/(admin)/admin/projects/test-harness";

import fixture from "../../../../../../e2e/fixtures/sow-ms01.json";
import { approvePath, sourcesChangedWarning } from "./sow-api";
import { SowScreen } from "./sow-screen";

vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn() }) }));

const P = project({ pipeline_state: "SOW_REVIEW" });
const ID = P.id;

const summary = {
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
  verification: null,
};
const uuid = (n: number) => `0190f3a2-7b1c-7d4e-8f00-0000000d${String(n).padStart(4, "0")}`;

const routes = (sources_changed: string[]) => ({
  "GET /projects": { body: { items: [P] } },
  [`GET /projects/${ID}/sow`]: {
    body: {
      sow_id: "0190f3a2-7b1c-7d4e-8f00-00000000a0a1",
      current: summary,
      approved: null,
      etag: '"1"',
      sources_changed,
    },
  },
  [`GET /projects/${ID}/sow/versions`]: { body: { items: [summary] } },
  [`GET /projects/${ID}/sow/versions/1`]: {
    body: { ...summary, content_tiptap: fixture.content_tiptap, structured: null, citations: [] },
  },
});

afterEach(() => {
  vi.unstubAllGlobals();
  window.sessionStorage.clear();
});

describe("SOW sources_changed warning", () => {
  test("helper: empty or missing list is no warning; counts and pluralises", () => {
    expect(sourcesChangedWarning([])).toBeNull();
    expect(sourcesChangedWarning(undefined)).toBeNull();
    expect(sourcesChangedWarning([uuid(1)])?.message).toBe(
      "1 source document used to generate this version has been removed",
    );
    expect(sourcesChangedWarning([uuid(1), uuid(2), uuid(3)])?.message).toContain(
      "3 source documents used to generate this version have been removed",
    );
  });

  test("an empty list shows no warning", async () => {
    fakeApi(routes([]));
    renderWithRefine(<SowScreen projectId={ID} />);
    await screen.findByRole("button", { name: /Approve/ }, { timeout: 5000 });
    expect(screen.queryByTestId("sow-sources-changed")).toBeNull();
  });

  test("a non-empty list shows the warning with the right count", async () => {
    fakeApi(routes([uuid(1), uuid(2)]));
    renderWithRefine(<SowScreen projectId={ID} />);
    const banner = await screen.findByTestId("sow-sources-changed", {}, { timeout: 5000 });
    expect(banner.textContent).toContain("2 source documents used to generate this version");
    expect(banner.textContent).toContain("Approval will be refused until this is resolved");
  });

  test("the warning clears when the Reload after a SOW_STALE refusal returns an empty list", async () => {
    const r = routes([uuid(1)]);
    const overview = `GET /projects/${ID}/sow`;
    const first = r[overview] as { body: Record<string, unknown> };
    fakeApi({
      ...r,
      [overview]: [first, { body: { ...first.body, sources_changed: [] } }],
      [`POST /${approvePath(ID, 1)}`]: problem(409, "SOW_STALE", "A source document was removed"),
    });
    renderWithRefine(<SowScreen projectId={ID} />);
    await screen.findByTestId("sow-sources-changed", {}, { timeout: 5000 });
    fireEvent.click(await screen.findByRole("button", { name: /Approve/ }));
    fireEvent.click(await screen.findByRole("button", { name: "Confirm approval" }));
    fireEvent.click(await screen.findByRole("button", { name: "Reload" }));
    await waitFor(() => expect(screen.queryByTestId("sow-sources-changed")).toBeNull(), {
      timeout: 5000,
    });
  });
});
