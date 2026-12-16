import { fireEvent, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";

import { fakeApi, problem, renderWithRefine } from "../projects/test-harness";
import { emptyMessage } from "./masters-api";
import { MastersScreen } from "./masters-screen";
import { entry, LAYOUT } from "./test-fixtures";

vi.mock("@/app/(auth)/actions", () => ({ verifyAdminMasters: vi.fn() }));

const routes = (over: Record<string, unknown> = {}) => ({
  "GET /admin/master-types": { body: LAYOUT },
  "GET /admin/masters/ORGANIZATION": { body: { items: [] } },
  "GET /admin/masters/RULES": { body: { items: [entry()] } },
  ...over,
});

const OTHER_ID = "0190f3a2-7b1c-7d4e-8f00-00000000e002";
const summary = (entry_id: string, stable_id: string, name: string) => ({
  entry_id,
  version: 1,
  stable_id,
  name,
  lifecycle: "Draft",
  family: "Validation",
  category: "BOM",
  owner: "DigiBull",
  version_label: "draft-1",
  used_by: ["SK-01"],
  review_state: "none",
});
const RULES_ROUTES = {
  "GET /admin/rules/counts": { body: { draft: 2, active: 0, retired: 0, hygiene_issues: 0 } },
  "GET /admin/rules": {
    body: {
      items: [
        summary(entry().id, "RULE-BOM", "Scrub the BOM"),
        summary(OTHER_ID, "RULE-OFFER", "Check the offer"),
      ],
    },
  },
  "GET /admin/masters/RULES": {
    body: {
      items: [
        entry({
          payload: {
            intent: "Catch BOM lines that cannot be costed",
            action: "Block the quote",
            review_date: "2027-01-31",
          },
        }),
        entry({ id: OTHER_ID, stable_id: "RULE-OFFER", row_label: "Rule #3" }),
      ],
    },
  },
};

afterEach(() => vi.unstubAllGlobals());

describe("Admin Masters screen (E3.10)", () => {
  test("mui_9_t12 one master per page: no tabs, and the workbook buttons are in the header", async () => {
    fakeApi(routes());
    renderWithRefine(<MastersScreen master="organization" />);
    expect(await screen.findByText(emptyMessage("Organization"))).toBeDefined();
    expect(screen.queryAllByRole("tab")).toEqual([]);
    expect(screen.queryByText(LAYOUT.readme.title)).toBeNull();
    const head = screen.getByRole("heading", { level: 1 });
    expect(head.textContent).toBe("Admin MastersOrganisations");
    for (const name of [/Download template/, /Export/, /Import workbook/])
      expect(screen.getByRole("button", { name })).toBeDefined();
    // the edit hint and the column count sit under the header, not in its row
    expect(
      screen.getByText(/to edit · Ctrl\+Enter to save · Esc to cancel · 1 fixed columns$/),
    ).toBeDefined();
  });

  test("e3_10_t03 1354 the Rules page is the Rules workspace: tabs, status chips, Family › Category groups", async () => {
    fakeApi(routes(RULES_ROUTES));
    renderWithRefine(<MastersScreen master="rules" />);
    expect(await screen.findByRole("tablist", { name: "Rules workspace" })).toBeDefined();
    const table = await screen.findByRole("table", { name: "Rules" });
    expect([...table.querySelectorAll("thead th")].map((th) => th.textContent)).toEqual([
      "Rule ID",
      "Name",
      "Status",
      "Intent",
      "Condition",
      "Action",
      "Source",
      "Owner / version",
      "Review date",
      "Used by",
    ]);
    // no Active rule yet: the All chip is the default, drafts grouped Validation › BOM
    expect(screen.getByRole("button", { name: "All2" }).getAttribute("aria-pressed")).toBe("true");
    expect(within(table).getByRole("button", { name: /Validation 2 rules/ })).toBeDefined();
    expect(within(table).getByRole("button", { name: /BOM 2/ })).toBeDefined();
    expect(within(table).getByText("Catch BOM lines that cannot be costed")).toBeDefined();
    expect(within(table).getByText("Block the quote")).toBeDefined();
    expect(within(table).getByText("31 Jan 2027")).toBeDefined();
    expect(screen.queryByText(/fixed columns$/)).toBeNull(); // the grid has its own note line
  });

  test("1354 search, the status chips and collapsing a family filter the grid", async () => {
    fakeApi(routes(RULES_ROUTES));
    renderWithRefine(<MastersScreen master="rules" />);
    const table = await screen.findByRole("table", { name: "Rules" });
    fireEvent.change(screen.getByLabelText("Search rules"), { target: { value: "offer" } });
    expect(within(table).queryByText("RULE-BOM")).toBeNull();
    expect(within(table).getByText("RULE-OFFER")).toBeDefined();
    fireEvent.change(screen.getByLabelText("Search rules"), { target: { value: "" } });
    fireEvent.click(screen.getByRole("button", { name: "Active0" }));
    expect(await screen.findByText("No active rules - 2 drafts wait in Review.")).toBeDefined();
    fireEvent.click(screen.getByRole("button", { name: "Draft2" }));
    const family = await screen.findByRole("button", { name: /Validation 2 rules/ });
    fireEvent.click(family);
    expect(screen.queryByText("RULE-BOM")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Expand all" }));
    expect(await screen.findByText("RULE-BOM")).toBeDefined();
  });

  test("1354 the Rule ID opens the rule editor", async () => {
    fakeApi(
      routes({
        ...RULES_ROUTES,
        "GET /admin/masters/RULES/0190f3a2-7b1c-7d4e-8f00-00000000e001": { body: entry() },
      }),
    );
    renderWithRefine(<MastersScreen master="rules" />);
    fireEvent.click(await screen.findByRole("button", { name: "RULE-BOM" }));
    expect(await screen.findByRole("dialog")).toBeDefined();
  });

  test("a master with no entries shows its empty state", async () => {
    fakeApi(routes());
    renderWithRefine(<MastersScreen master="organization" />);
    expect(await screen.findByText(emptyMessage("Organization"))).toBeDefined();
  });

  test("layout error shows the problem detail with a retry", async () => {
    fakeApi(
      routes({ "GET /admin/master-types": problem(503, "UNAVAILABLE", "Try again shortly") }),
    );
    renderWithRefine(<MastersScreen master="organization" />);
    expect(await screen.findByText("Try again shortly")).toBeDefined();
    expect(screen.getByRole("button", { name: "Retry" })).toBeDefined();
  });
});

describe("Export and template downloads (E3.4 hand-off)", () => {
  let clicked: string[];
  beforeEach(() => {
    clicked = [];
    URL.createObjectURL = vi.fn(() => "blob:sbam");
    URL.revokeObjectURL = vi.fn();
    vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(function (
      this: HTMLAnchorElement,
    ) {
      clicked.push(this.download);
    });
  });

  test("Export downloads the workbook through the proxy", async () => {
    const { calls } = fakeApi(routes({ "GET /admin/masters/export": { body: {} } }));
    renderWithRefine(<MastersScreen master="organization" />);
    fireEvent.click(await screen.findByRole("button", { name: /Export/ }));
    expect(await screen.findByText("Downloaded BAM_masters.xlsx")).toBeDefined();
    expect(calls.some((c) => c.path === "/admin/masters/export")).toBe(true);
    expect(clicked).toEqual(["BAM_masters.xlsx"]);
  });

  test("mui_9_t12 Export on a project page sends its project_id", async () => {
    const { calls } = fakeApi(routes({ "GET /admin/masters/export": { body: {} } }));
    const id = "0190f3a2-7b1c-7d4e-8f00-00000000000a";
    renderWithRefine(<MastersScreen master="organization" projectId={id} />);
    fireEvent.click(await screen.findByRole("button", { name: /Export/ }));
    expect(await screen.findByText("Downloaded BAM_masters.xlsx")).toBeDefined();
    const call = calls.find((c) => c.path.startsWith("/admin/masters/export"))!;
    expect(new URL(call.path, "http://x").searchParams.get("project_id")).toBe(id);
  });

  test("Download template fetches the empty template", async () => {
    fakeApi(routes({ "GET /admin/masters/template": { body: {} } }));
    renderWithRefine(<MastersScreen master="organization" />);
    fireEvent.click(await screen.findByRole("button", { name: /Download template/ }));
    expect(await screen.findByText("Downloaded BAM_masters_template.xlsx")).toBeDefined();
  });

  test("an export that fails names the cell that is too long", async () => {
    const message = "Rule #2 has a value longer than 32767 characters";
    const tooLong = problem(422, "VALIDATION_ERROR", "Shorten Rule #2, then export again.");
    (tooLong.body as Record<string, unknown>).errors = [{ path: "Rules!row4:col12", message }];
    fakeApi(routes({ "GET /admin/masters/export": tooLong }));
    renderWithRefine(<MastersScreen master="organization" />);
    fireEvent.click(await screen.findByRole("button", { name: /Export/ }));
    expect(await screen.findByText(`Rules!row4:col12: ${message}`)).toBeDefined();
    expect(clicked).toEqual([]);
  });
});
