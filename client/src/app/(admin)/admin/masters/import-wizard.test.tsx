import { configure, fireEvent, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, test, vi } from "vitest";

import type { ImportReport } from "@/contracts";

import { fakeApi, problem, renderWithRefine } from "../projects/test-harness";
import { ImportWizard } from "./import-wizard";
import { SCAN_ID, scanRoutes } from "./test-fixtures";

vi.mock("@/app/(auth)/actions", () => ({ verifyAdminMasters: vi.fn() }));

const IMPORT_PATH = "/admin/masters/import";
const SLOW = 15_000; // multi-step flows; see entry-drawer.test.tsx

const report = (over: Partial<ImportReport> = {}): ImportReport => ({
  mode: "validate-only",
  applied: false,
  sha256: `sha256:${"a".repeat(64)}`,
  tabs: [
    { name: "Organization", created: 4, updated: 0, unchanged: 0, missing: 0, errors: [] },
    { name: "Rules", created: 6, updated: 1, unchanged: 0, missing: 2, errors: [] },
    { name: "Filetype", created: 0, updated: 0, unchanged: 43, missing: 0, errors: [] },
  ],
  stable_ids: ["ORG-EMS", "RULE-BOM"],
  statuses: { PROPOSED: 10 },
  ...over,
});

const modeOf = (init: RequestInit) => (init.body as FormData).get("mode");

function pick(name = "BuLLM - Admin Masters.xlsx", size = 40_000) {
  const file = new File([new Uint8Array(size)], name);
  const input = document.querySelector('input[type="file"]') as HTMLInputElement;
  fireEvent.change(input, { target: { files: [file] } });
  return file;
}

const button = (name: string) => screen.getByRole("button", { name });

// A loaded machine can take over findBy's 1 s default to render the next step (seen in a full run).
configure({ asyncUtilTimeout: 8_000 });

afterEach(() => vi.unstubAllGlobals());

describe("Masters import wizard (E3.10)", () => {
  test("an accepted scan resumes after a failed status read without another upload", async () => {
    const { calls } = fakeApi({
      [`POST ${IMPORT_PATH}`]: {
        status: 202,
        body: { scan_id: SCAN_ID, state: "QUEUED", kind: "IMPORT", run: {} },
      },
      [`GET /admin/masters/scans/${SCAN_ID}`]: [
        problem(503, "UNAVAILABLE", "Status temporarily unavailable"),
        { body: { scan_id: SCAN_ID, state: "DONE", import_report: report() } },
      ],
    });
    renderWithRefine(<ImportWizard onClose={() => {}} onApplied={() => {}} />);
    pick();
    await waitFor(() => expect(button("Validate")).toHaveProperty("disabled", false));
    fireEvent.click(button("Validate"));
    fireEvent.click(await screen.findByRole("button", { name: "Retry status" }));
    expect(await screen.findByText(/The workbook is valid/)).toBeDefined();
    expect(calls.filter((call) => call.method === "POST")).toHaveLength(1);
    expect(calls.filter((call) => call.method === "GET")).toHaveLength(2);
  }, 20_000);

  test("an ambiguous validation request retries with the same key and keeps the file", async () => {
    const { calls } = fakeApi({
      [`POST ${IMPORT_PATH}`]: problem(503, "UNAVAILABLE", "Temporarily unavailable"),
    });
    renderWithRefine(<ImportWizard onClose={() => {}} onApplied={() => {}} />);
    pick();
    await waitFor(() => expect(button("Validate")).toHaveProperty("disabled", false));
    fireEvent.click(button("Validate"));
    fireEvent.click(await screen.findByRole("button", { name: "Retry validation" }));
    await waitFor(() => expect(calls).toHaveLength(2));
    expect(new Headers(calls[0]!.init.headers).get("idempotency-key")).toBe(
      new Headers(calls[1]!.init.headers).get("idempotency-key"),
    );
  }, 20_000);

  test("a fresh-MFA challenge offers same-admin-client verification", async () => {
    const response = problem(401, "UNAUTHENTICATED", "Fresh authentication required");
    fakeApi({
      [`POST ${IMPORT_PATH}`]: {
        ...response,
        headers: {
          "www-authenticate": 'Bearer error="insufficient_user_authentication", acr_values="2"',
        },
      },
    });
    renderWithRefine(<ImportWizard onClose={() => {}} onApplied={() => {}} />);
    pick();
    await waitFor(() => expect(button("Validate")).toHaveProperty("disabled", false));
    fireEvent.click(button("Validate"));
    expect(await screen.findByRole("button", { name: "Verify sign-in" })).toBeDefined();
    expect(screen.queryByRole("link", { name: "Sign in again" })).toBeNull();
  }, 20_000);

  test(
    "e3_10_t01 validate -> preview -> apply",
    async () => {
      const onApplied = vi.fn();
      const { calls } = fakeApi(
        scanRoutes(IMPORT_PATH, "IMPORT", (init) =>
          modeOf(init) === "upsert"
            ? { body: report({ mode: "upsert", applied: true }) }
            : { body: report() },
        ),
      );
      renderWithRefine(<ImportWizard onClose={() => {}} onApplied={onApplied} />);
      expect(button("Validate")).toHaveProperty("disabled", true);
      pick();
      await waitFor(() => expect(button("Validate")).toHaveProperty("disabled", false));
      fireEvent.click(button("Validate"));
      expect(await screen.findByText(/The workbook is valid/)).toBeDefined();
      expect(screen.getByText("Rules")).toBeDefined();
      expect(button("Apply")).toHaveProperty("disabled", false);
      fireEvent.click(button("Apply"));
      await waitFor(() => expect(onApplied).toHaveBeenCalled());
      expect(calls.filter((c) => c.method === "POST").map((c) => modeOf(c.init))).toEqual([
        "validate-only",
        "upsert",
      ]);
      expect(onApplied.mock.calls[0]![0].applied).toBe(true);
    },
    SLOW,
  );

  test("row errors are listed and Apply stays disabled", async () => {
    const bad = report();
    bad.tabs[1]!.errors = [
      { tab: "Rules", row: 6, column: "RAG Reference", message: "RAG Reference is not valid JSON" },
    ];
    fakeApi(scanRoutes(IMPORT_PATH, "IMPORT", { body: bad }));
    renderWithRefine(<ImportWizard onClose={() => {}} onApplied={() => {}} />);
    pick();
    await waitFor(() => expect(button("Validate")).toHaveProperty("disabled", false));
    fireEvent.click(button("Validate"));
    expect(await screen.findByText("RAG Reference is not valid JSON")).toBeDefined();
    expect(screen.getByText(/1 row error: fix the workbook/)).toBeDefined();
    expect(button("Apply")).toHaveProperty("disabled", true);
  });

  test("e3_10_t02 a structure mismatch shows the diff and Apply is impossible", async () => {
    const mismatch = problem(422, "STRUCTURE_MISMATCH", "Use the published template");
    (mismatch.body as Record<string, unknown>).errors = [
      {
        path: "Skills!row2:col1",
        message: "expected 'Documents', found 'RFQ / Inquiries'",
        diff: {
          tab: "Skills",
          expected: "Documents",
          actual: "RFQ / Inquiries",
          kind: "reordered",
        },
      },
      {
        path: "Skills!row2:col2",
        message: "expected 'RFQ / Inquiries', found 'Documents'",
        diff: {
          tab: "Skills",
          expected: "RFQ / Inquiries",
          actual: "Documents",
          kind: "reordered",
        },
      },
    ];
    fakeApi(scanRoutes(IMPORT_PATH, "IMPORT", mismatch));
    renderWithRefine(<ImportWizard onClose={() => {}} onApplied={() => {}} />);
    pick();
    await waitFor(() => expect(button("Validate")).toHaveProperty("disabled", false));
    fireEvent.click(button("Validate"));
    expect(await screen.findByText("Use the published template")).toBeDefined();
    expect(screen.getAllByText("reordered")).toHaveLength(2);
    expect(screen.getAllByText("Documents").length).toBeGreaterThan(0);
    expect(button("Apply")).toHaveProperty("disabled", true);
  });

  test.each([
    ["masters.xlsm", 1000, "Only .xlsx workbooks can be imported."],
    ["masters.xlsx", 15 * 1024 * 1024 + 1, "The workbook is larger than 15 MB."],
  ])("%s (%i bytes) is refused before upload", async (name, size, message) => {
    const { calls } = fakeApi({});
    renderWithRefine(<ImportWizard onClose={() => {}} onApplied={() => {}} />);
    pick(name, size);
    expect(await screen.findByText(message)).toBeDefined();
    expect(button("Validate")).toHaveProperty("disabled", true);
    expect(calls).toEqual([]);
  });

  test("a refusal (Filetype frozen) shows the server's title, detail and rows", async () => {
    const frozen = problem(
      403,
      "FILETYPE_FROZEN",
      "Only a super-admin can change the 43 Filetype rows.",
    );
    Object.assign(frozen.body as Record<string, unknown>, {
      title: "The Filetype master is frozen",
      errors: [{ path: "Filetype!row7:colA", message: "Filetype #4 differs from the frozen row" }],
    });
    fakeApi(scanRoutes(IMPORT_PATH, "IMPORT", frozen));
    renderWithRefine(<ImportWizard onClose={() => {}} onApplied={() => {}} />);
    pick();
    await waitFor(() => expect(button("Validate")).toHaveProperty("disabled", false));
    fireEvent.click(button("Validate"));
    expect(await screen.findByText("The Filetype master is frozen")).toBeDefined();
    expect(screen.getByText(/Only a super-admin/)).toBeDefined();
    expect(screen.getByText("Filetype #4 differs from the frozen row")).toBeDefined();
    expect(button("Apply")).toHaveProperty("disabled", true);
  });

  // #609 (N02B-T17..T19): the import is a scan run; the wizard shows each state of its poll.
  const SCAN = `GET /admin/masters/scans/${SCAN_ID}`;
  const scanning = (state: string, over: Record<string, unknown> = {}) => ({
    body: {
      scan_id: SCAN_ID,
      kind: "IMPORT",
      state,
      created_at: "2026-11-23T10:00:00Z",
      updated_at: "2026-11-23T10:00:00Z",
      ...over,
    },
  });
  const accepted = {
    status: 202,
    body: { scan_id: SCAN_ID, kind: "IMPORT", state: "QUEUED", run: {} },
  };

  test(
    "n02b_t17 shows loading, then the scan's progress, then the report",
    async () => {
      fakeApi({
        [`POST ${IMPORT_PATH}`]: accepted,
        [SCAN]: [
          scanning("QUEUED"),
          scanning("RUNNING"),
          scanning("DONE", { import_report: report() }),
        ],
      });
      renderWithRefine(<ImportWizard onClose={() => {}} onApplied={() => {}} />);
      pick();
      await waitFor(() => expect(button("Validate")).toHaveProperty("disabled", false));
      fireEvent.click(button("Validate"));
      expect(screen.getByText("Sending the workbook…")).toBeDefined(); // loading
      expect(await screen.findByText(/Waiting for a worker/)).toBeDefined(); // QUEUED
      expect(
        await screen.findByText(/Scanning and importing/, {}, { timeout: 4_000 }),
      ).toBeDefined();
      expect(
        await screen.findByText(/The workbook is valid/, {}, { timeout: 5_000 }),
      ).toBeDefined();
      expect(screen.queryByText(/Scanning and importing/)).toBeNull();
    },
    SLOW,
  );

  test(
    "n02b_t18 a FAILED scan shows the problem detail; a 403 shows the server's refusal",
    async () => {
      fakeApi(
        scanRoutes(IMPORT_PATH, "IMPORT", problem(422, "MALWARE", "The file contains malware")),
      );
      const first = renderWithRefine(<ImportWizard onClose={() => {}} onApplied={() => {}} />);
      pick();
      await waitFor(() => expect(button("Validate")).toHaveProperty("disabled", false));
      fireEvent.click(button("Validate"));
      expect(await screen.findByText(/The file contains malware/)).toBeDefined();
      first.unmount();
      fakeApi({ [`POST ${IMPORT_PATH}`]: problem(403, "FORBIDDEN", "Only an Admin can import") });
      renderWithRefine(<ImportWizard onClose={() => {}} onApplied={() => {}} />);
      pick();
      await waitFor(() => expect(button("Validate")).toHaveProperty("disabled", false));
      fireEvent.click(button("Validate"));
      expect(await screen.findByText(/Only an Admin can import/)).toBeDefined();
    },
    SLOW,
  );

  test(
    "n02b_t19 closing the wizard stops the poll",
    async () => {
      const { calls } = fakeApi({
        [`POST ${IMPORT_PATH}`]: accepted,
        [SCAN]: scanning("RUNNING"),
      });
      const view = renderWithRefine(<ImportWizard onClose={() => {}} onApplied={() => {}} />);
      pick();
      await waitFor(() => expect(button("Validate")).toHaveProperty("disabled", false));
      fireEvent.click(button("Validate"));
      await waitFor(() => expect(calls.filter((c) => c.method === "GET")).toHaveLength(1), {
        timeout: 4_000,
      });
      view.unmount();
      const polls = calls.filter((c) => c.method === "GET").length;
      await new Promise((r) => setTimeout(r, 2_000));
      expect(calls.filter((c) => c.method === "GET")).toHaveLength(polls);
    },
    SLOW,
  );
});
