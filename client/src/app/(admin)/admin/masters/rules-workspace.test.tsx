import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, test, vi } from "vitest";

import { fakeApi, renderWithRefine } from "../projects/test-harness";
import { RulesWorkspace } from "./rules-workspace";
import { LAYOUT } from "./test-fixtures";

afterEach(() => vi.unstubAllGlobals());

const ifMatch = (init: RequestInit) => new Headers(init.headers).get("if-match");
const sent = (init: RequestInit) => JSON.parse(String(init.body)) as Record<string, unknown>;

const RBAC = {
  cells: Array.from({ length: 8 }, () => Array.from({ length: 12 }, () => "no")),
};
const GUARDRAILS = {
  items: [
    {
      id: "1",
      name: "Block Competitor Names",
      priority: 50,
      status: "Active",
      type: "Mask Specific Words",
      action: "Block Prompt",
      keywords: "CompetX, RivalCorp",
    },
  ],
};
const AREAS = ["Box Build", "PCB", "Components", "DFM", "QA", "NRE", "FAI", "Packaging"];
const COSTING = {
  areas: Object.fromEntries(
    AREAS.map((a) => [
      a,
      a === "Box Build"
        ? { cols: ["Assembly Class", "Base Labor Rate ($/hr)"], rows: [["BB-SIMPLE", "$32.00"]] }
        : { cols: [], rows: [] },
    ]),
  ),
};
const COUNTS = { body: { draft: 4, active: 2, retired: 1, hygiene_issues: 3 } };

const REVIEW = { body: { items: [] } };
const render = (routes: Parameters<typeof fakeApi>[0] = {}) => {
  const api = fakeApi({
    "GET /admin/rules": { body: { items: [] } },
    "GET /admin/masters/RULES": { body: { items: [] } },
    "GET /admin/rules/counts": COUNTS,
    "GET /admin/rules/review": REVIEW,
    ...routes,
  });
  renderWithRefine(<RulesWorkspace info={LAYOUT.types[1]!} base="/admin/masters/tenant" />);
  return api;
};
const tab = (name: RegExp) => screen.getByRole("tab", { name });

describe("Rules workspace (#1354)", () => {
  test("1354 the BuLLM tab strip: counts, PREMIUM on Costing, the draft count on Review", async () => {
    render();
    const strip = screen.getByRole("tablist", { name: "Rules workspace" });
    expect(
      within(strip)
        .getAllByRole("tab")
        .map((t) => t.textContent?.replace(/\d+$/, "")),
    ).toEqual(["Rules", "RBAC", "Guardrails", "CostingPREMIUM", "Review", "Hygiene"]);
    await waitFor(() => expect(tab(/^Rules/).textContent).toBe("Rules7"));
    expect(tab(/^Review/).querySelector(".rm-cnt2")?.textContent).toBe("4");
    expect(tab(/^Hygiene/).textContent).toBe("Hygiene3");
    expect(tab(/^Rules/).getAttribute("aria-selected")).toBe("true");
    expect(await screen.findByText("No rules yet. Right-click to add one.")).toBeDefined();
    fireEvent.click(tab(/^Review/));
    expect(await screen.findByText(/No drafts waiting. New rules from Add files/)).toBeDefined();
    expect(
      screen.getByText("4 drafts waiting · nothing is active until you approve it"),
    ).toBeDefined();
  });

  test("1354 RBAC: a double-click cycles the cell and PUTs the whole matrix with If-Match", async () => {
    const saved = structuredClone(RBAC);
    saved.cells[0]![0] = "yes";
    const { calls } = render({
      "GET /admin/rule-settings/rbac_matrix": { body: RBAC, etag: '"0"' },
      "PUT /admin/rule-settings/rbac_matrix": [
        { body: saved, etag: '"1"' },
        { body: saved, etag: '"2"' },
      ],
    });
    fireEvent.click(tab(/^RBAC/));
    const cell = await screen.findByLabelText("End User / Subordinate, Unchecked AI: no");
    fireEvent.doubleClick(cell);
    expect(screen.getByLabelText("End User / Subordinate, Unchecked AI: yes")).toBeDefined();
    fireEvent.doubleClick(screen.getByLabelText("End User / Subordinate, Unchecked AI: yes"));
    expect(screen.getByLabelText("End User / Subordinate, Unchecked AI: limited")).toBeDefined();
    await waitFor(() => expect(calls.filter((c) => c.method === "PUT")).toHaveLength(2));
    const puts = calls.filter((c) => c.method === "PUT");
    expect(puts.map((c) => ifMatch(c.init))).toEqual(['"0"', '"1"']); // one save after the other
    expect((sent(puts[1]!.init).cells as string[][])[0]![0]).toBe("limited");
    expect(screen.getByText("8 roles · 12 capabilities")).toBeDefined();
  });

  test("1354 a refused save shows the server's reason and reloads the stored document", async () => {
    render({
      "GET /admin/rule-settings/rbac_matrix": { body: RBAC, etag: '"3"' },
      "PUT /admin/rule-settings/rbac_matrix": {
        status: 409,
        body: { status: 409, code: "VERSION_CONFLICT", title: "x", detail: "Reload the entry." },
      },
    });
    fireEvent.click(tab(/^RBAC/));
    fireEvent.doubleClick(await screen.findByLabelText("End User / Subordinate, Unchecked AI: no"));
    expect(await screen.findByText("Reload the entry.")).toBeDefined();
    await screen.findByLabelText("End User / Subordinate, Unchecked AI: no"); // reloaded
  });

  test("1354 Guardrails: add a template, toggle status, change the action and edit a name", async () => {
    const { calls } = render({
      "GET /admin/rule-settings/guardrails": { body: GUARDRAILS, etag: '"0"' },
      "GET /admin/rule-settings/guardrail_lists": { body: { lists: {} }, etag: '"0"' },
      "PUT /admin/rule-settings/guardrails": (init) => ({ body: sent(init), etag: '"9"' }),
    });
    fireEvent.click(tab(/^Guardrails/));
    fireEvent.click(await screen.findByRole("button", { name: "+ Add template" }));
    expect(screen.getByText("New guardrail")).toBeDefined();
    fireEvent.click(screen.getAllByRole("button", { name: "Active" })[0]!);
    expect(screen.getAllByRole("button", { name: "Inactive" })).toHaveLength(1);
    fireEvent.change(screen.getAllByLabelText("Action")[0]!, { target: { value: "Redact" } });
    fireEvent.doubleClick(screen.getByText("Block Competitor Names"));
    const name = screen.getByLabelText("Guardrail name");
    fireEvent.keyDown(name, { key: "Enter", target: { value: "Block rivals" } });
    await waitFor(() => expect(calls.filter((c) => c.method === "PUT")).toHaveLength(4));
    const last = sent(calls.filter((c) => c.method === "PUT")[3]!.init).items as {
      id: string;
      name: string;
      status: string;
      action: string;
      priority: number;
    }[];
    expect(last.map((g) => g.id)).toEqual(["1", "2"]);
    expect(last[0]).toMatchObject({ status: "Inactive", action: "Redact", priority: 50 });
    expect(last[1]).toMatchObject({ name: "New guardrail", priority: 50, status: "Active" });
  });

  test("1354 Guardrails: a priority outside 0-100 is not saved", async () => {
    const { calls } = render({
      "GET /admin/rule-settings/guardrails": { body: GUARDRAILS, etag: '"0"' },
      "GET /admin/rule-settings/guardrail_lists": { body: { lists: {} }, etag: '"0"' },
    });
    fireEvent.click(tab(/^Guardrails/));
    fireEvent.doubleClick(await screen.findByText("50"));
    const input = screen.getByLabelText("Priority") as HTMLInputElement;
    input.value = "150";
    fireEvent.keyDown(input, { key: "Enter" });
    expect(await screen.findByText("Priority is a whole number from 0 to 100")).toBeDefined();
    expect(calls.some((c) => c.method === "PUT")).toBe(false);
  });

  test("1354 Guardrails: an uploaded company list lands on the Company lists chip", async () => {
    const { calls } = render({
      "GET /admin/rule-settings/guardrails": { body: GUARDRAILS, etag: '"0"' },
      "GET /admin/rule-settings/guardrail_lists": { body: { lists: {} }, etag: '"0"' },
      "PUT /admin/rule-settings/guardrail_lists": (init) => ({ body: sent(init), etag: '"1"' }),
    });
    fireEvent.click(tab(/^Guardrails/));
    const file = new File(["Acme\nGlobex; Initech"], "rivals.txt", { type: "text/plain" });
    fireEvent.change(await screen.findByLabelText("Company list file"), {
      target: { files: [file] },
    });
    expect(await screen.findByRole("button", { name: "Company lists" })).toBeDefined();
    expect(screen.getByText("Globex")).toBeDefined();
    await waitFor(() =>
      expect(sent(calls.find((c) => c.method === "PUT")!.init)).toEqual({
        lists: { Templates: ["Acme", "Globex", "Initech"] },
      }),
    );
  });

  test("1354 Costing: always on, rows are added and deleted, empty areas explain themselves", async () => {
    const { calls } = render({
      "GET /admin/rule-settings/costing_tables": { body: COSTING, etag: '"0"' },
      "PUT /admin/rule-settings/costing_tables": (init) => ({ body: sent(init), etag: '"1"' }),
    });
    fireEvent.click(tab(/^Costing/));
    expect(
      await screen.findByText(
        "Premium: costing rules are enabled per customer, at the sales decision.",
      ),
    ).toBeDefined();
    fireEvent.click(screen.getByRole("button", { name: "+ Add rule" }));
    expect(screen.getByText("2 of 2 rules")).toBeDefined();
    fireEvent.click(screen.getAllByRole("button", { name: "Delete" })[0]!);
    const confirm = await screen.findByRole("dialog");
    expect(within(confirm).getAllByText("Delete this rule?").length).toBeGreaterThan(0);
    fireEvent.click(within(confirm).getByRole("button", { name: "Delete" }));
    await waitFor(() => expect(calls.filter((c) => c.method === "PUT")).toHaveLength(2));
    const areas = sent(calls.filter((c) => c.method === "PUT")[1]!.init).areas as Record<
      string,
      { rows: string[][] }
    >;
    expect(areas["Box Build"]!.rows).toEqual([["", ""]]);
    expect(Object.keys(areas)).toEqual(AREAS);
    fireEvent.click(screen.getByRole("button", { name: "PCB" }));
    expect(screen.getByText(/The PCB rule table has no columns loaded yet/)).toBeDefined();
    expect(screen.getByRole("button", { name: "+ Add rule" }).hasAttribute("disabled")).toBe(true);
  });
});
