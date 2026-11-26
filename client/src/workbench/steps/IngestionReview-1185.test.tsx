import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";

import type { ParseInfo, Snapshot, UploadRecord } from "../api/types";
import { setRagState } from "../rag/ragPipeline";

vi.mock("./ReviewWaiting", () => ({ ReviewWaiting: () => <p>Waiting for files</p> }));

import { IngestionReview } from "./Ingestion";

const parse = (over: Partial<ParseInfo> = {}): ParseInfo => ({ state: "PARSED", pages: 1, sheets: 0, tables: 0, warnings: [], ocrPages: 0, unreadablePages: 0, ...over });
const file = (id: string, p?: ParseInfo): UploadRecord =>
  ({ id, name: `${id}.pdf`, size: 2048, status: "stored", scan: "verified", released: true, uploadedAt: "2026-11-09T10:00:00Z", objectKey: "", parts: 1, batchId: "project", parse: p }) as UploadRecord;
const snapOf = (uploads: UploadRecord[]) =>
  ({ uploads, ingestion: { runId: "r1", fileIds: uploads.map((u) => u.id) }, sowGeneration: [], persist: {}, steps: [{ editable: true }] }) as unknown as Snapshot;

const summary = () => screen.getByLabelText("Review summary").textContent ?? "";
/** The number shown next to a summary label (the label renders before its value). */
const kpi = (label: string) => Number(new RegExp(`${label}\\s*(\\d+)`).exec(summary())?.[1]);

// The knowledge build is still running: no chunks or entities yet (the state the tester saw for 8+ minutes).
beforeEach(() => setRagState({ loaded: true, runId: "kv1", version: 1, status: "BUILDING", counts: { documents: 0, entities: 0, relations: 0, chunks: 0 } }));
afterEach(cleanup);

describe("Review counters count the rows listed below them (#1185, BUG-11)", () => {
  test("test_1185_t01_read_files_count_as_accepted_while_the_knowledge_build_still_runs", () => {
    const files = Array.from({ length: 20 }, (_, i) => file(`f${i + 1}`, parse()));
    render(<IngestionReview snap={snapOf(files)} />);
    expect(screen.getByLabelText("Accepted files").querySelectorAll("li")).toHaveLength(20);
    expect(kpi("Accepted & read")).toBe(20);
    expect(kpi("Cannot be read")).toBe(0);
  });

  test("test_1185_t02_failed_noted_and_still_reading_files_land_in_the_right_counter", () => {
    render(
      <IngestionReview
        snap={snapOf([
          file("ok", parse()),
          file("noted", parse({ warnings: ["Some text was skipped"] })),
          file("bad", parse({ state: "PARSE_FAILED", reason: "The file is damaged" })),
          file("busy", parse({ state: "PARSING" })),
        ])}
      />,
    );
    expect(kpi("Accepted & read")).toBe(2);
    expect(kpi("Cannot be read")).toBe(1);
    expect(kpi("Excluded")).toBe(0);
  });

  test("test_1185_t03_row_marks_follow_the_file_verdict_not_the_knowledge_build", () => {
    render(<IngestionReview snap={snapOf([file("ok", parse()), file("busy", parse({ state: "PARSING" }))])} />);
    const rows = screen.getByLabelText("Accepted files").querySelectorAll("li");
    expect(rows[0]!.textContent).toContain("Extraction: Complete");
    expect(rows[1]!.textContent).toContain("Extraction: Reading");
  });
});
