import { fireEvent, screen } from "@testing-library/react";
import { afterEach, describe, expect, test, vi } from "vitest";

import type { FiletypeInfo } from "@/contracts";

import { fakeApi, problem, renderWithRefine } from "../projects/test-harness";

import { COLUMNS, FiletypesScreen, toRow } from "./filetypes-screen";

const ft = (
  n: number,
  format: string,
  ext: string[],
  loader: string | null,
  on: boolean,
): FiletypeInfo => ({
  row_label: `Filetype #${n}`,
  file_format: format,
  tier: 1,
  purpose: "p",
  rag_ingestion: `${format} → text and tables`,
  example: "e",
  mvp_enabled: on,
  loader,
  extensions: ext,
  intent_class: "document",
  default_route: "rag",
});
const LIST = [ft(1, "PDF", ["pdf"], "pdf", true), ft(17, "HTML", ["html", "htm"], null, false)];
const GET = "GET /admin/filetypes";
const WAIT = { timeout: 15_000 };

afterEach(() => vi.unstubAllGlobals());

describe("File Type & Standardization (#1252)", { timeout: 30_000 }, () => {
  test("test_1252_t01_a_file_type_maps_to_the_wireframe_row", () => {
    expect(COLUMNS.map((c) => c.header)).toEqual([
      "Type ID",
      "File type",
      "Extension",
      "Standard",
      "Ingestion",
      "Owner",
      "Status",
    ]);
    expect(toRow(LIST[0]!)).toEqual({
      id: "FT-01",
      type: "PDF",
      extension: ".pdf",
      standard: "pdf loader → doc.md + doc.json",
      ingestion: "PDF → text and tables",
      owner: "Platform",
      status: "Active",
    });
    expect(toRow(LIST[1]!)).toMatchObject({
      id: "FT-17",
      extension: ".html, .htm",
      standard: "No loader yet",
      status: "Off",
    });
  });

  test("test_1252_t02_the_grid_shows_the_file_types", async () => {
    fakeApi({ [GET]: { body: LIST } });
    renderWithRefine(<FiletypesScreen />);
    expect(await screen.findByText("No loader yet", {}, WAIT)).toBeDefined();
    expect(screen.getByText("2 of 2 file types")).toBeDefined();
    fireEvent.change(screen.getByLabelText("Search File Type & Standardization"), {
      target: { value: "html" },
    });
    expect(await screen.findByText("1 of 2 file types")).toBeDefined();
  });

  test("test_1252_t03_an_api_error_shows_the_problem", async () => {
    fakeApi({ [GET]: problem(503, "UNAVAILABLE", "Try again shortly") });
    renderWithRefine(<FiletypesScreen />);
    expect(await screen.findByText("Try again shortly", {}, WAIT)).toBeDefined();
  });
});
