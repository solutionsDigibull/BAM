import { fireEvent, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, test, vi } from "vitest";

import type { Preflight } from "@/contracts";

import { fakeApi, problem, renderWithRefine } from "../projects/test-harness";

import { rowsOf } from "./integrations-api";
import { IntegrationsScreen } from "./integrations-screen";

const REPORT: Preflight = {
  status: "down",
  checked_at: "2026-11-27T10:00:00+00:00",
  checks: [
    { id: "db", name: "Database", status: "ok" },
    { id: "keycloak_jwks", name: "Sign-in (Keycloak)", status: "ok" },
    {
      id: "chat_model",
      name: "Language model (SOW, build)",
      status: "down",
      reason: "credentials_refused",
      fix: "Ask an admin to check the provider key.",
    },
    { id: "embeddings", name: "Embeddings (knowledge search)", status: "mock" },
    { id: "new_thing", name: "New service", status: "degraded" },
  ],
};
const GET = "GET /preflight";
const WAIT = { timeout: 15_000 };

afterEach(() => vi.unstubAllGlobals());

describe("Tool Setup & Integrations (#1242)", { timeout: 30_000 }, () => {
  test("test_1242_t01_every_check_is_a_row_in_catalog_order_with_its_status", () => {
    const rows = rowsOf(REPORT);
    expect(rows.map((r) => r.tool)).toEqual([
      "Bifrost",
      "Cognee embeddings",
      "PostgreSQL",
      "Keycloak",
      "New service",
    ]);
    expect(rows.map((r) => r.status)).toEqual([
      "Not connected",
      "Mock (synthetic)",
      "Connected",
      "Connected",
      "Degraded",
    ]);
    expect(rows[0]).toMatchObject({
      id: "INT-01",
      updated: "27-11-2026",
      fix: "Ask an admin to check the provider key.",
    });
    expect(rows[4]!.id).toMatch(/^INT-\d{2}$/);
  });

  test("test_1242_t02_the_grid_shows_the_live_checks_and_what_to_fix", async () => {
    fakeApi({ [GET]: { body: REPORT } });
    renderWithRefine(<IntegrationsScreen />);
    expect(await screen.findByText("PostgreSQL", {}, WAIT)).toBeDefined();
    expect(screen.getByText("5 of 5 integrations")).toBeDefined();
    expect(screen.getByRole("note", { name: "What to fix" }).textContent).toMatch(/provider key/);
  });

  test("test_1242_t03_check_now_reads_the_checks_again", async () => {
    const api = fakeApi({ [GET]: { body: REPORT } });
    renderWithRefine(<IntegrationsScreen />);
    await screen.findByText("PostgreSQL", {}, WAIT);
    const before = api.calls.length;
    fireEvent.click(screen.getByRole("button", { name: "Check now" }));
    await waitFor(() => expect(api.calls.length).toBeGreaterThan(before));
  });

  test("test_1242_t04_an_api_error_shows_the_problem_with_a_retry", async () => {
    fakeApi({ [GET]: problem(503, "UNAVAILABLE", "Try again shortly") });
    renderWithRefine(<IntegrationsScreen />);
    expect(await screen.findByText("Try again shortly", {}, WAIT)).toBeDefined();
  });
});
