import { act, cleanup, render, screen } from "@testing-library/react";
import { themeQuartz } from "ag-grid-community";
import type { ComponentType } from "react";
import { afterEach, describe, expect, test, vi } from "vitest";

import { HostTheme } from "@/app/(workbench)/projects/[projectId]/workbench/host-theme";
import { setUi } from "@/workbench/lib/store";

import IsatvonGrid, { ISATVON_GRID_DARK } from "./isatvon-grid";
import type { MacroRow } from "./workbench-api";

// jsdom can't paint AG Grid; the stub keeps the props the grid was given (theme, full-width renderer).
const seen = vi.hoisted(() => ({ props: {} as Record<string, unknown> }));
vi.mock("ag-grid-react", () => ({
  AgGridReact: function AgGridStub(props: Record<string, unknown>) {
    seen.props = props;
    return <div data-testid="ag-grid-stub" />;
  },
}));

afterEach(() => {
  cleanup();
  setUi({ theme: "light" });
});

const noop = () => {};
const grid = () => (
  <HostTheme>
    <IsatvonGrid
      groups={[]}
      rows={[]}
      onToggle={noop}
      onEdit={noop}
      onAction={noop}
      state={undefined}
    />
  </HostTheme>
);
const macro: MacroRow = {
  kind: "macro",
  id: "m1",
  macro: { id: "m1", macro_category: "MS01", name: "Intake" } as MacroRow["macro"],
  count: 1,
  expanded: true,
  actions: false,
};

describe("BUG-16: the ISATVON grid follows the workbench theme (#1196)", () => {
  test("test_1196_t01_light_theme_keeps_the_light_quartz_theme", () => {
    setUi({ theme: "light" });
    render(grid());
    expect(seen.props.theme).toBe(themeQuartz);
  });

  test("test_1196_t02_dark_theme_gives_the_dark_quartz_theme", () => {
    setUi({ theme: "dark" });
    render(grid());
    expect(ISATVON_GRID_DARK).toBeTruthy();
    expect(seen.props.theme).toBe(ISATVON_GRID_DARK);
  });

  test("test_1196_t03_switching_the_theme_switches_the_grid_live", () => {
    setUi({ theme: "light" });
    render(grid());
    expect(seen.props.theme).toBe(themeQuartz);
    act(() => setUi({ theme: "dark" }));
    expect(seen.props.theme).toBe(ISATVON_GRID_DARK);
    act(() => setUi({ theme: "light" }));
    expect(seen.props.theme).toBe(themeQuartz);
  });

  test("test_1196_t04_macro_rows_are_not_light_in_the_dark_theme", () => {
    setUi({ theme: "dark" });
    render(grid());
    const Row = seen.props.fullWidthCellRenderer as ComponentType<Record<string, unknown>>;
    const params = seen.props.fullWidthCellRendererParams as Record<string, unknown>;
    cleanup();
    render(
      <HostTheme>
        <Row {...params} data={macro} />
      </HostTheme>,
    );
    const row = screen.getByRole("button", { name: "Collapse MS01 Intake" }).parentElement!;
    expect(row.style.background).not.toBe("");
    expect(row.style.background).not.toBe("rgb(248, 250, 252)"); // #f8fafc
  });
});
