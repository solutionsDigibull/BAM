import { act, fireEvent, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, test, vi } from "vitest";

import { fakeApi, renderWithRefine } from "../projects/test-harness";
import { MastersNav } from "./masters-nav";
import { entry, LAYOUT } from "./test-fixtures";

vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn() }) }));

afterEach(() => vi.unstubAllGlobals());

const rows = (n: number) => ({
  body: { items: Array.from({ length: n }, (_, i) => entry({ id: `id-${i}` })) },
});

const render = (drafts = 0, projectId?: string) => {
  fakeApi({
    "GET /admin/rules/counts": {
      body: { draft: drafts, active: 1, retired: 0, hygiene_issues: 0 },
    },
    "GET /admin/masters/ORGANIZATION": rows(2),
    "GET /admin/masters/RULES": rows(1),
    "GET /admin/masters/SKILLS": rows(3),
    "GET /admin/masters/TOOLING": rows(1),
    "GET /admin/masters/AGENTS": rows(2),
    "GET /admin/master-documents": { body: { items: [] } },
  });
  renderWithRefine(
    <MastersNav
      base={projectId ? `/admin/masters/projects/${projectId}` : "/admin/masters/tenant"}
      master="skills"
      layout={LAYOUT}
      projectId={projectId}
      projectName={projectId ? "Line 4" : undefined}
    />,
  );
};
const branch = (name: string) => screen.getByRole("link", { name: new RegExp(`^${name}`) });

describe("Admin Masters NAVIGATE (#972 PR 2)", () => {
  test("1354 the BuLLM Masters tree: Rules is its own branch, with counts from the lists", async () => {
    render();
    const tree = document.getElementById("masters-branches")!;
    const top = [...tree.children].map((li) => li.querySelector("a .mt-label")?.textContent);
    expect(top).toEqual(["Organisations", "Rules", "Skills", "Tool Factory", "Documents"]);
    await waitFor(() => expect(branch("Tool Factory").textContent).toBe("Tool Factory3"));
    expect(branch("Organisations").textContent).toBe("Organisations2");
    expect(branch("Rules").textContent).toBe("Rules1");
    expect(branch("Skills").getAttribute("aria-current")).toBe("page");
    expect(branch("Skills").getAttribute("href")).toBe("/admin/masters/tenant/skills");
    await waitFor(() => expect(branch("Documents").textContent).toBe("Documents0"));
  });

  test("1354 tenant masters open straight away: WORKSPACE, no projects link, a draft badge on Rules", async () => {
    render(3);
    expect(screen.getByText("WORKSPACE")).toBeDefined();
    expect(screen.queryByRole("link", { name: /projects/i })).toBeNull();
    const badge = await screen.findByTitle("Draft rules waiting for review");
    expect(badge.textContent).toBe("3");
    expect(branch("Rules").contains(badge)).toBe(true);
  });

  test("1354 no draft badge without drafts; a project's masters link back to the tenant masters", async () => {
    render(0, "p-1");
    await waitFor(() => expect(branch("Rules").textContent).toBe("Rules1"));
    expect(screen.queryByTitle("Draft rules waiting for review")).toBeNull();
    expect(screen.getByRole("link", { name: "Tenant masters" }).getAttribute("href")).toBe(
      "/admin/masters/tenant",
    );
    expect(screen.getByText("Line 4")).toBeDefined();
  });

  test("mui_9_t09 the ⓘ opens on hover, focus and click, and closes on Esc", async () => {
    render();
    const info = screen.getByRole("button", { name: "Information about Skills" });
    const region = () => screen.queryByRole("region", { name: "Skills information" });
    fireEvent.mouseEnter(info);
    expect(region()).not.toBeNull();
    fireEvent.mouseLeave(info);
    await waitFor(() => expect(region()).toBeNull()); // after the 180 ms delay
    act(() => info.focus());
    expect(region()).not.toBeNull();
    fireEvent.keyDown(info, { key: "Escape" });
    expect(region()).toBeNull();
    fireEvent.click(info);
    expect(region()).not.toBeNull();
    fireEvent.click(info); // a second click keeps it open: a real click focuses first, then clicks
    expect(region()).not.toBeNull();
    fireEvent.keyDown(info, { key: "Escape" });
    expect(region()).toBeNull();
  });

  test("mui_9_t10 the field guide lists every column with its master-types description", () => {
    render();
    fireEvent.click(screen.getByRole("button", { name: "Information about Rules" }));
    const panel = screen.getByRole("region", { name: "Rules information" });
    const rules = LAYOUT.types.find((t) => t.master_type === "RULES")!;
    const guide = [...panel.querySelectorAll(".mi-row")].map((r) => [
      r.children[0]?.textContent,
      r.children[1]?.textContent,
    ]);
    expect(guide).toEqual(rules.columns.map((c) => [c.header, c.description]));
    // The Masters root lists every README row.
    fireEvent.click(screen.getByRole("button", { name: "Information about Masters" }));
    expect(screen.getByRole("region", { name: "Masters information" }).textContent).toContain(
      "1. STRUCTURE",
    );
  });

  test("mui_9_t13 Add files and Add templates open the #784 flows", async () => {
    render();
    fireEvent.click(screen.getByRole("button", { name: "Add files" }));
    expect(await screen.findByText("Choose files")).toBeDefined(); // Add files, part 2
    fireEvent.click(screen.getByRole("button", { name: "Add templates" }));
    expect(await screen.findByText("BuLLM Recommended templates")).toBeDefined(); // part 3
  });
});
