import { fireEvent, screen } from "@testing-library/react";
import { afterEach, describe, expect, test, vi } from "vitest";

import type { EvalSuite, EvalsView } from "@/contracts";

import { fakeApi, problem, renderWithRefine } from "../projects/test-harness";

import { COLUMNS, EvalsScreen, headerStatus } from "./evals-screen";

const suite = (n: number, name: string, status: EvalSuite["status"]): EvalSuite => ({
  id: `EVAL-0${n}`,
  suite: `${name} · Sub-Skill tests`,
  dataset: "3 Sub-Skills · 12 cases",
  trigger: "On build (sandbox run)",
  score: "91.7% pass (11/12)",
  owner: "Build pipeline",
  updated: "27-11-2026",
  status,
});
const VIEW: EvalsView = { rows: [suite(1, "Innotech", "Failing"), suite(2, "Acme", "Passing")] };
const GET = "GET /admin/evals";
const WAIT = { timeout: 15_000 };

afterEach(() => vi.unstubAllGlobals());

describe("Evals (#1245)", { timeout: 30_000 }, () => {
  test("test_1245_t04_the_wireframe_columns_and_the_header_status", () => {
    expect(COLUMNS.map((c) => c.header)).toEqual([
      "ID",
      "Suite",
      "Model / Dataset",
      "Trigger",
      "Score / Last Result",
      "Owner",
      "Updated",
      "Status",
    ]);
    expect(headerStatus(VIEW.rows)).toBe("1 passing · 1 not");
  });

  test("test_1245_t04_the_grid_shows_each_projects_suite", async () => {
    fakeApi({ [GET]: { body: VIEW } });
    renderWithRefine(<EvalsScreen />);
    expect(await screen.findByText("Innotech · Sub-Skill tests", {}, WAIT)).toBeDefined();
    expect(screen.getByText("Suites · 1 passing · 1 not")).toBeDefined();
    fireEvent.change(screen.getByLabelText("Search Evals"), { target: { value: "acme" } });
    expect(await screen.findByText("1 of 2 suites")).toBeDefined();
  });

  test("test_1245_t04_an_api_error_shows_the_problem", async () => {
    fakeApi({ [GET]: problem(503, "UNAVAILABLE", "Try again shortly") });
    renderWithRefine(<EvalsScreen />);
    expect(await screen.findByText("Try again shortly", {}, WAIT)).toBeDefined();
  });
});
