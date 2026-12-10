// #1470 (DIG-32, AMS-NAV-04): the Tool Factory badge, the page and the chips agree. The badge counts Tools and
// Agents/Assistants; its title and a line on the page say how it splits; tools without a category get a chip.
import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, test, vi } from "vitest";

import { fakeApi, renderWithRefine } from "../projects/test-harness";
import { MastersNav } from "./masters-nav";
import { info, LAYOUT, entry } from "./test-fixtures";
import { ToolFactory, UNCATEGORISED } from "./tool-factory";

vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn() }) }));
afterEach(() => vi.unstubAllGlobals());

const TOOLS = info("TOOLING", "Tooling", [
  ["Tooling ID", "tooling_id", ""],
  ["Category", "category", ""],
]);
const AGENTS = info("AGENTS", "Agents", [
  ["Agent ID", "agent_id", ""],
  ["Kind", "kind", ""],
]);
const tool = (id: string, category: string) =>
  entry({
    id: `t-${id}`,
    master_type: "TOOLING",
    stable_id: id,
    payload: { tooling_id: id, category },
  });
const agent = (id: string, kind: string) =>
  entry({ id: `a-${id}`, master_type: "AGENTS", stable_id: id, payload: { agent_id: id, kind } });
const LISTS = {
  "GET /admin/masters/TOOLING": {
    body: { items: [tool("T-1", "MCP"), tool("T-2", "API"), tool("T-3", "")] },
  },
  "GET /admin/masters/AGENTS": {
    body: { items: [agent("AG-01", "Agent"), agent("AS-01", "Assistant")] },
  },
};
const SPLIT = "3 tools · 2 agents and assistants";

describe("#1470 Tool Factory counts agree", () => {
  test("t01 the menu badge counts both masters and its title says how", async () => {
    fakeApi({
      ...LISTS,
      "GET /admin/rules/counts": { body: { draft: 0, active: 0, retired: 0, hygiene_issues: 0 } },
      "GET /admin/masters/ORGANIZATION": { body: { items: [] } },
      "GET /admin/masters/RULES": { body: { items: [] } },
      "GET /admin/masters/SKILLS": { body: { items: [] } },
      "GET /admin/master-documents": { body: { items: [] } },
    });
    renderWithRefine(<MastersNav base="/admin/masters/tenant" master="tools" layout={LAYOUT} />);
    const badge = await screen.findByTitle(SPLIT);
    expect(badge.textContent).toBe("5");
  });

  test("t02 t03 the page says how the total splits, and tools without a category have a chip", async () => {
    fakeApi(LISTS);
    renderWithRefine(<ToolFactory tools={TOOLS} agents={AGENTS} />);
    expect(await screen.findByText(`5 entries: ${SPLIT}`)).toBeDefined();
    const row = screen.getByRole("group", { name: "Tool Factory" });
    await waitFor(() =>
      expect(within(row).getByText(UNCATEGORISED).closest("button")!.textContent).toBe(
        `${UNCATEGORISED}1`,
      ),
    );
    expect(await screen.findByText("T-3")).toBeDefined();
    fireEvent.click(within(row).getByText(UNCATEGORISED));
    await waitFor(() => expect(screen.queryByText("T-1")).toBeNull());
    expect(screen.getByText("T-3")).toBeDefined();
    expect(screen.queryByText("T-2")).toBeNull();
    // Render-heavy (MastersNav + ToolFactory, many findBy/waitFor); the default 5s is borderline under
    // full-suite parallel load (passes in isolation). Give it headroom so it is not load-flaky.
  }, 15000);
});
