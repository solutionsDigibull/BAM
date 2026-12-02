import { fireEvent, screen } from "@testing-library/react";
import { afterEach, describe, expect, test, vi } from "vitest";

import type { LlmSlotsView } from "@/contracts";

import { fakeApi, problem, renderWithRefine } from "../projects/test-harness";

import { ModelsScreen, toRow } from "./models-screen";

const VIEW: LlmSlotsView = {
  mode: "openai",
  rows: [
    {
      id: "MDL-01",
      slot: "sbam-sow",
      use: "One-shot SOW (SowDocument)",
      model: "gpt-4o",
      provider: "OpenAI",
      tier: "Premium",
      role: "primary",
      status: "Active",
    },
    {
      id: "MDL-02",
      slot: "sbam-sow",
      use: "One-shot SOW (SowDocument)",
      model: "gpt-4o-mini",
      provider: "OpenAI",
      tier: "Standard",
      role: "fallback",
      status: "Active",
    },
  ],
};
const GET = "GET /admin/models";
const WAIT = { timeout: 15_000 };

afterEach(() => vi.unstubAllGlobals());

describe("Model Switching (#1243)", { timeout: 30_000 }, () => {
  test("test_1243_t04_a_slot_model_maps_to_the_wireframe_row", () => {
    expect(toRow(VIEW.rows[1]!)).toEqual({
      id: "MDL-02",
      model: "gpt-4o-mini",
      provider: "OpenAI",
      tier: "Standard",
      use: "sbam-sow · One-shot SOW (SowDocument)",
      default: "No (fallback)",
      status: "Active",
    });
  });

  test("test_1243_t04_the_grid_shows_the_slots_and_the_provider_mode", async () => {
    fakeApi({ [GET]: { body: VIEW } });
    renderWithRefine(<ModelsScreen />);
    expect(await screen.findByText("gpt-4o-mini", {}, WAIT)).toBeDefined();
    expect(screen.getByText("Provider mode: OpenAI")).toBeDefined();
    expect(screen.getByText("2 of 2 models")).toBeDefined();
    fireEvent.change(screen.getByLabelText("Search Model Switching"), {
      target: { value: "fallback" },
    });
    expect(await screen.findByText("1 of 2 models")).toBeDefined();
  });

  test("test_1243_t04_an_api_error_shows_the_problem", async () => {
    fakeApi({ [GET]: problem(503, "UNAVAILABLE", "Try again shortly") });
    renderWithRefine(<ModelsScreen />);
    expect(await screen.findByText("Try again shortly", {}, WAIT)).toBeDefined();
  });
});
