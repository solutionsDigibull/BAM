import { screen } from "@testing-library/react";
import { afterEach, describe, expect, test, vi } from "vitest";

import { ProjectsScreen } from "./projects-screen";
import { fakeApi, project, renderWithRefine } from "./test-harness";

afterEach(() => vi.unstubAllGlobals());

const LONG = `SEC ${"x".repeat(60)}`; // one 60-character token, no break
const XSS = 'SEC <img src=x onerror="window.__xss=1">';

// Admin Projects SEC-BUG-03 / SEC-21 (#1162): a long project name never pushes the row actions off-screen.
describe("long project names keep the actions in view (#1162)", { timeout: 20_000 }, () => {
  const view = (name: string) => {
    fakeApi({ "GET /admin/projects": { body: { items: [project({ name })] } } });
    renderWithRefine(<ProjectsScreen />);
  };

  test("test_1162_t01_a_long_unbroken_name_is_cut_with_an_ellipsis", async () => {
    view(LONG);
    const cell = (await screen.findAllByText(LONG))[0]!.closest("td")!;
    expect(cell.className).toContain("ant-table-cell-ellipsis");
    expect(screen.getByRole("columnheader", { name: /project/i }).className).toContain(
      "ant-table-cell-ellipsis",
    );
  });

  test("test_1162_t02_the_actions_are_fixed_to_the_right", async () => {
    view(LONG);
    const edit = await screen.findByRole("button", { name: `Edit ${LONG}` });
    expect(screen.getByRole("columnheader", { name: /actions/i }).className).toContain(
      "ant-table-cell-fix-right",
    );
    for (const button of [
      edit,
      screen.getByRole("button", { name: `FDEs of ${LONG}` }),
      screen.getByRole("button", { name: `Archive ${LONG}` }),
    ])
      expect(button.closest("td")!.className).toContain("ant-table-cell-fix-right");
  });

  test("test_1162_t03_markup_in_a_name_is_text_not_an_element", async () => {
    view(XSS);
    expect((await screen.findAllByText(XSS)).length).toBeGreaterThan(0);
    expect(document.querySelector("img[src='x']")).toBeNull();
    expect((window as { __xss?: number }).__xss).toBeUndefined();
  });
});
