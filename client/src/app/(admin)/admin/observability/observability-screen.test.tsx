import { fireEvent, screen } from "@testing-library/react";
import { afterEach, describe, expect, test, vi } from "vitest";

import type { ObservabilitySignal, ObservabilityView } from "@/contracts";

import { fakeApi, problem, renderWithRefine } from "../projects/test-harness";

import { COLUMNS, ObservabilityScreen, headerStatus } from "./observability-screen";

const sig = (n: number, signal: string, status: "Enabled" | "Off"): ObservabilitySignal => ({
  id: `OBS-0${n}`,
  signal,
  configuration: `${signal} config`,
  scope: "Platform-wide",
  owner: "Admin",
  updated: "27-11-2026",
  status,
});
const VIEW: ObservabilityView = {
  rows: [
    sig(1, "Distributed tracing", "Off"),
    sig(2, "Audit log", "Enabled"),
    sig(3, "Token usage · sbam-sow", "Enabled"),
  ],
};
const GET = "GET /admin/observability";
const WAIT = { timeout: 15_000 };

afterEach(() => vi.unstubAllGlobals());

describe("Observability (#1244)", { timeout: 30_000 }, () => {
  test("test_1244_t04_the_wireframe_columns_and_the_header_status", () => {
    expect(COLUMNS.map((c) => c.header)).toEqual([
      "ID",
      "Signal",
      "Configuration",
      "Scope",
      "Owner",
      "Updated",
      "Status",
    ]);
    expect(headerStatus(VIEW.rows)).toBe("2 on · 1 off");
  });

  test("test_1244_t04_the_grid_shows_the_signals_and_usage", async () => {
    fakeApi({ [GET]: { body: VIEW } });
    renderWithRefine(<ObservabilityScreen />);
    expect(await screen.findByText("Token usage · sbam-sow", {}, WAIT)).toBeDefined();
    expect(screen.getByText("Signals · 2 on · 1 off")).toBeDefined();
    fireEvent.change(screen.getByLabelText("Search Observability"), { target: { value: "audit" } });
    expect(await screen.findByText("1 of 3 signals")).toBeDefined();
  });

  test("test_1244_t04_an_api_error_shows_the_problem", async () => {
    fakeApi({ [GET]: problem(503, "UNAVAILABLE", "Try again shortly") });
    renderWithRefine(<ObservabilityScreen />);
    expect(await screen.findByText("Try again shortly", {}, WAIT)).toBeDefined();
  });
});
