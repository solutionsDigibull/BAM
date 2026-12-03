import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, test, vi } from "vitest";

import type { RuleSummary } from "@/contracts";

import { fakeApi, renderWithRefine } from "../projects/test-harness";
import { diffWords, reviewText } from "./rules-review-api";
import { RulesWorkspace } from "./rules-workspace";
import { entry, LAYOUT } from "./test-fixtures";

afterEach(() => vi.unstubAllGlobals());

const ifMatch = (init: RequestInit) => new Headers(init.headers).get("if-match");
const sent = (init: RequestInit) => JSON.parse(String(init.body)) as Record<string, unknown>;

const summary = (id: string, over: Partial<RuleSummary> = {}): RuleSummary => ({
  entry_id: `e-${id}`,
  version: 1,
  stable_id: id,
  name: `${id} check`,
  lifecycle: "Draft",
  family: "Validation",
  category: "BOM",
  owner: "DigiBull",
  version_label: "draft-1",
  used_by: ["SK-01"],
  review_state: "none",
  ...over,
});
const A = summary("RULE-A", { name: "every BOM line needs a part number and price" });
const B = summary("RULE-B", { name: "each BOM line needs a part number and price" });
const REVIEW = {
  body: {
    items: [
      {
        rule: A,
        duplicates: [{ stable_id: "RULE-B", name: B.name, similarity: 0.83 }],
        has_source: true,
        has_review_date: false,
      },
      { rule: B, duplicates: [], has_source: false, has_review_date: true },
    ],
  },
};
const HYGIENE = {
  body: {
    due_for_review: [
      summary("RULE-OLD", { review_state: "overdue", review_days: -3 }),
      summary("RULE-SOON", { review_state: "due_soon", review_days: 5 }),
    ],
    duplicates: [{ a: "RULE-A", b: "RULE-B", similarity: 0.83 }],
    never_used: [summary("RULE-UNUSED", { used_by: [] })],
    no_source_or_owner: [summary("RULE-ORPHAN", { owner: "" })],
    dangling: [{ stable_id: "RULE-BAD", kind: "skill", ref: "SK-99" }],
  },
};
const ENTRY = (id: string) => ({
  body: entry({
    id: `e-${id}`,
    stable_id: id,
    payload: {
      intent: "Catch BOM lines that cannot be costed",
      action: "Block the quote",
      condition: [{ join: "IF", field: "part_number", op: "=", value: "" }],
      source_evidence: "Quote policy v2",
    },
  }),
  etag: '"4"',
});

const render = (routes: Parameters<typeof fakeApi>[0] = {}) => {
  const api = fakeApi({
    "GET /admin/rules": { body: { items: [] } },
    "GET /admin/masters/RULES": { body: { items: [] } },
    "GET /admin/rules/counts": { body: { draft: 2, active: 0, retired: 0, hygiene_issues: 5 } },
    "GET /admin/rules/review": REVIEW,
    "GET /admin/rules/hygiene": HYGIENE,
    "GET /admin/masters/RULES/e-RULE-A": ENTRY("RULE-A"),
    "GET /admin/masters/RULES/e-RULE-B": ENTRY("RULE-B"),
    ...routes,
  });
  renderWithRefine(<RulesWorkspace info={LAYOUT.types[1]!} base="/admin/masters/tenant" />);
  return api;
};
const open = (name: RegExp) => fireEvent.click(screen.getByRole("tab", { name }));

describe("Rules › Review (#1354)", () => {
  test("1354 the queue, the draft's fields, the checks and the near-duplicate compare", async () => {
    render();
    open(/^Review/);
    const queue = await screen.findByRole("region", { name: "Draft queue" });
    expect(within(queue).getByText("2 waiting")).toBeDefined();
    expect(within(queue).getAllByText("possible duplicate")).toHaveLength(1);
    expect(await screen.findByText("Catch BOM lines that cannot be costed")).toBeDefined();
    expect(screen.getByText("Block the quote")).toBeDefined();
    expect(screen.getByText("Quote policy v2")).toBeDefined();
    const decide = screen.getByRole("region", { name: "Decide" });
    expect(within(decide).getByText(/Has a source/).className).toBe("ok");
    expect(within(decide).getByText(/Upkeep: no review date yet/).className).toBe("warn");
    expect(within(decide).getByText("83% match")).toBeDefined();
    expect(within(decide).getByText("every").tagName).toBe("MARK"); // the word that differs
    expect(within(decide).getByRole("button", { name: "Merge into RULE-B" })).toBeDefined();
  });

  test("1354 Approve and next POSTs approve with the entry's If-Match and moves on", async () => {
    const { calls } = render({
      "POST /admin/rules/e-RULE-A/approve": { body: entry({ status: "APPROVED" }) },
    });
    open(/^Review/);
    fireEvent.click(await screen.findByRole("button", { name: "Approve and next" }));
    expect(await screen.findByText("RULE-A is now Active in the Rules grid.")).toBeDefined();
    const post = calls.find((c) => c.method === "POST")!;
    expect(post.path).toBe("/admin/rules/e-RULE-A/approve");
    expect(ifMatch(post.init)).toBe('"4"');
    await waitFor(() =>
      expect(screen.getByRole("button", { name: /each BOM line/, current: true })).toBeDefined(),
    );
  });

  test("1354 Reject needs a reason and keeps the rule as Retired with it", async () => {
    const { calls } = render({
      "POST /admin/rules/e-RULE-A/reject": { body: entry({ status: "RETIRED" }) },
    });
    open(/^Review/);
    fireEvent.click(await screen.findByRole("button", { name: "Reject…" }));
    const confirm = screen.getByRole("button", { name: "Confirm reject" });
    expect(confirm.hasAttribute("disabled")).toBe(true);
    fireEvent.change(screen.getByLabelText("Reject reason"), {
      target: { value: "Covered by RULE-B" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Confirm reject" }));
    expect(
      await screen.findByText("RULE-A rejected and kept as Retired, with the reason."),
    ).toBeDefined();
    expect(sent(calls.find((c) => c.method === "POST")!.init)).toEqual({
      reason: "Covered by RULE-B",
    });
  });

  test("1354 Merge and Keep both call merge and dismiss; a refusal shows the server's reason", async () => {
    const { calls } = render({
      "POST /admin/rules/e-RULE-A/merge": {
        status: 409,
        body: { status: 409, code: "INVALID_TRANSITION", title: "x", detail: "Only a draft." },
      },
      "POST /admin/rules/duplicates/dismiss": { status: 204 },
    });
    open(/^Review/);
    fireEvent.click(await screen.findByRole("button", { name: "Merge into RULE-B" }));
    expect(await screen.findByText("Only a draft.")).toBeDefined();
    expect(sent(calls.find((c) => c.path.endsWith("/merge"))!.init)).toEqual({ into: "RULE-B" });
    fireEvent.click(screen.getByRole("button", { name: "Keep both" }));
    await waitFor(() =>
      expect(sent(calls.find((c) => c.path === "/admin/rules/duplicates/dismiss")!.init)).toEqual({
        a: "RULE-A",
        b: "RULE-B",
      }),
    );
  });

  test("1354 an empty queue explains where drafts come from", async () => {
    render({ "GET /admin/rules/review": { body: { items: [] } } });
    open(/^Review/);
    expect(await screen.findByText(/No drafts waiting. New rules from Add files/)).toBeDefined();
  });
});

describe("Rules › Hygiene (#1354)", () => {
  test("1354 four cards with counts, the lists, and a card filters to its list", async () => {
    render();
    open(/^Hygiene/);
    expect(await screen.findByText("1 overdue, 1 within 30 days")).toBeDefined();
    expect(screen.getByText("overdue")).toBeDefined();
    expect(screen.getByText("due in 5 days")).toBeDefined();
    expect(screen.getByText("RULE-A ↔ RULE-B")).toBeDefined();
    expect(screen.getByText("Missing owner")).toBeDefined();
    expect(screen.getByText(/names skill SK-99/)).toBeDefined();
    fireEvent.click(screen.getByRole("button", { name: /Never used/ }));
    expect(screen.queryByRole("region", { name: "Due for review" })).toBeNull();
    expect(screen.getByRole("region", { name: "Never used" })).toBeDefined();
  });

  test("1354 Compare opens Review on that draft; Fix opens the rule editor", async () => {
    render();
    open(/^Hygiene/);
    fireEvent.click(await screen.findByRole("button", { name: "Compare" }));
    expect(screen.getByRole("tab", { name: /^Review/ }).getAttribute("aria-selected")).toBe("true");
    open(/^Hygiene/);
    fireEvent.click(await screen.findByRole("button", { name: "Fix" }));
    expect(await screen.findByRole("dialog")).toBeDefined();
  });
});

describe("Rules review helpers (#1354)", () => {
  test("1354 review text and word diff", () => {
    expect(reviewText("overdue", -2)).toBe("overdue");
    expect(reviewText("due_soon", 0)).toBe("due today");
    expect(reviewText("due_soon", 1)).toBe("due in 1 day");
    expect(reviewText("ok", 90)).toBe("");
    expect(diffWords("every BOM line", "each BOM line").map((w) => w.differs)).toEqual([
      true,
      false,
      false,
      false,
      false,
    ]);
  });
});
