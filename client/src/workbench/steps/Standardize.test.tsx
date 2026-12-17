import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { ReactElement } from "react";
import { afterEach, describe, expect, test, vi } from "vitest";

import type { ParseInfo, Snapshot, UploadRecord } from "../api/types";
import { type BamApi, setBamApi } from "../api/adapter";

// The review screen's waiting state animates text with WebGL-free but timer-driven effects; a plain stub keeps the test about data.
vi.mock("./ReviewWaiting", () => ({ ReviewWaiting: () => <p>Waiting for files</p> }));

import { IngestionReview } from "./Ingestion";
import { StandardizeFooter, StandardizeView } from "./Standardize";

const parse = (over: Partial<ParseInfo> = {}): ParseInfo => ({ state: "PARSED", pages: 0, sheets: 0, tables: 0, warnings: [], ocrPages: 0, unreadablePages: 0, ...over });
const file = (id: string, name: string, p?: ParseInfo): UploadRecord =>
  ({ id, name, size: 2048, status: "stored", scan: "verified", released: true, uploadedAt: "2026-11-09T10:00:00Z", objectKey: "", parts: 1, batchId: "project", parse: p }) as UploadRecord;
const snapOf = (uploads: UploadRecord[], ingestion?: { fileIds: string[] }) =>
  ({ uploads, ingestion: ingestion && { runId: "r1", ...ingestion }, sowGeneration: [], persist: {}, steps: [{ editable: true }] }) as unknown as Snapshot;

afterEach(() => {
  cleanup();
  setBamApi(null);
});

const withClient = (ui: ReactElement) => <QueryClientProvider client={new QueryClient()}>{ui}</QueryClientProvider>;

describe("Standardize shows the backend's verdict on each accepted file (#711)", () => {
  test("test_711_each_file_shows_its_verdict_reason_and_facts", () => {
    render(
      <StandardizeView
        snap={snapOf([
          file("1", "rfq.pdf", parse({ pages: 12, tables: 3 })),
          file("2", "locked.pdf", parse({ state: "PARSE_FAILED", reason: "The file is password protected" })),
          file("3", "scan.pdf", parse({ unreadablePages: 2, pages: 5 })),
        ])}
      />,
    );
    expect(screen.getByText("Read successfully")).toBeTruthy();
    expect(screen.getByText("The file is password protected")).toBeTruthy();
    expect(screen.getByText("2 pages could not be read")).toBeTruthy();
    expect(screen.getByText(/12 pages · 3 tables/)).toBeTruthy();
    expect(screen.getByLabelText("Standardize summary").textContent).toMatch(/Ready\s*1/);
    expect(screen.getByLabelText("Standardize summary").textContent).toMatch(/Cannot be read\s*1/);
    expect(screen.getByText(/stays out of Context/)).toBeTruthy();
  });

  test("test_711_no_browser_side_checks_are_shown_nothing_is_invented", () => {
    render(<StandardizeView snap={snapOf([file("1", "rfq.pdf", parse())])} />);
    expect(screen.queryByText(/Local AI fix/i)).toBeNull();
    expect(screen.queryByText(/Manual review/i)).toBeNull();
    expect(screen.queryByText(/Gerber|Geometry Kernel|XREF/i)).toBeNull();
  });

  test("test_711_an_empty_project_points_back_to_upload", () => {
    render(<StandardizeView snap={snapOf([])} />);
    expect(screen.getByText(/No files yet. Add documents in Upload/)).toBeTruthy();
  });
});

describe("Review is a last look at what goes to Context, from the same verdicts (#711)", () => {
  test("test_711_before_ingestion_starts_review_is_the_waiting_state", () => {
    render(<IngestionReview snap={snapOf([file("1", "rfq.pdf", parse())])} />);
    expect(screen.getByText("Waiting for files")).toBeTruthy();
  });

  test("test_711_after_start_it_lists_handed_on_files_with_their_verdicts_and_the_not_handed_on_ones", () => {
    render(
      <IngestionReview
        snap={snapOf(
          [file("1", "rfq.pdf", parse({ pages: 4 })), file("2", "late.pdf", parse({ pages: 1 })), file("3", "bad.pdf", parse({ state: "PARSE_FAILED", reason: "The file is damaged and cannot be read" }))],
          { fileIds: ["1", "3"] },
        )}
      />,
    );
    expect(screen.getByLabelText("Accepted files").textContent).toContain("rfq.pdf");
    expect(screen.getByLabelText("Accepted files").textContent).toContain("The file is damaged and cannot be read");
    expect(screen.getByLabelText("Accepted files").textContent).not.toContain("late.pdf");
    expect(screen.getByText("Not handed on")).toBeTruthy();
    expect(screen.getByText("Ready: Read successfully · not sent to Context")).toBeTruthy();
    expect(screen.getByLabelText("Review summary").textContent).toMatch(/Cannot be read\s*1/);
  });
});

describe("Standardize's one action is Approve, which starts ingestion (#711)", () => {
  const startButton = () => screen.getByRole("button", { name: /Approve/ });

  test("test_711_start_is_offered_when_every_accepted_file_was_read", () => {
    render(withClient(<StandardizeFooter snap={snapOf([file("1", "rfq.pdf", parse({ pages: 2 }))])} />));
    expect(screen.getByText("1 file will go to Context")).toBeTruthy();
    expect(startButton().getAttribute("aria-disabled")).not.toBe("true");
  });

  test("test_711_start_waits_while_a_file_is_still_being_read", () => {
    render(withClient(<StandardizeFooter snap={snapOf([file("1", "rfq.pdf", parse({ state: "PARSING" }))])} />));
    expect(screen.getAllByText("Checking files").length).toBeGreaterThan(0);
    expect(startButton().getAttribute("aria-disabled") === "true" || (startButton() as HTMLButtonElement).disabled).toBe(true);
  });

  test("test_711_start_is_refused_when_no_file_could_be_read", () => {
    render(withClient(<StandardizeFooter snap={snapOf([file("1", "bad.pdf", parse({ state: "PARSE_FAILED", reason: "The file is damaged and cannot be read" }))])} />));
    expect(startButton().getAttribute("aria-disabled") === "true" || (startButton() as HTMLButtonElement).disabled).toBe(true);
    expect(screen.getByText(/1 cannot be read/)).toBeTruthy();
  });

  test("test_711_once_started_the_footer_opens_parse_instead_of_starting_twice", () => {
    render(withClient(<StandardizeFooter snap={snapOf([file("1", "rfq.pdf", parse())], { fileIds: ["1"] })} />));
    expect(screen.getByText("Ingestion has started")).toBeTruthy();
    // One Approve that opens Parse; it no longer starts ingestion a second time.
    expect(screen.getAllByRole("button", { name: /Approve/ })).toHaveLength(1);
    expect(screen.queryByRole("button", { name: /Approving/ })).toBeNull();
  });
});

describe("a failed Approve shows what went wrong, instead of nothing (#1585)", () => {
  test("test_1585_the_api_being_unreachable_shows_a_visible_error", async () => {
    setBamApi({
      startIngestionRun: async () => {
        throw new Error("The processing engine is unavailable. Try again shortly.");
      },
    } as unknown as BamApi);
    render(withClient(<StandardizeFooter snap={snapOf([file("1", "rfq.pdf", parse({ pages: 2 }))])} />));

    fireEvent.click(screen.getByRole("button", { name: /Approve/ }));

    expect((await screen.findByRole("alert")).textContent).toContain("The processing engine is unavailable. Try again shortly.");
    // The button is usable again (not stuck busy), so the FDE can retry.
    await waitFor(() => expect(screen.getByRole("button", { name: "Approve" }).getAttribute("aria-disabled")).not.toBe("true"));
    // Nothing moved on: a failed command never opens Parse.
    expect(screen.getByText(/will go to Context/)).toBeTruthy();
  });

  test("test_1585_a_retry_that_succeeds_clears_the_error", async () => {
    let attempt = 0;
    setBamApi({
      startIngestionRun: async () => {
        attempt += 1;
        if (attempt === 1) throw new Error("The processing engine is unavailable. Try again shortly.");
        return { runId: "r1", at: "2026-12-17T00:00:00Z", fileIds: ["1"] };
      },
    } as unknown as BamApi);
    render(withClient(<StandardizeFooter snap={snapOf([file("1", "rfq.pdf", parse({ pages: 2 }))])} />));

    fireEvent.click(screen.getByRole("button", { name: /Approve/ }));
    expect(await screen.findByRole("alert")).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: /Approve/ }));
    await waitFor(() => expect(screen.queryByRole("alert")).toBeNull());
  });
});

describe("Relevance v2: a hint before Start, advice only (#1016)", () => {
  const scored = (id: string, level: "HIGH" | "LOW") =>
    ({
      ...file(id, `${id}.xlsx`, parse()),
      relevance: { level, score: level === "LOW" ? 10 : 80, reason: "r", goal_sha256: "a".repeat(64), scored_at: "2026-11-25T10:00:00Z" },
    }) as UploadRecord;

  test("test_1016_b4_low_relevance_files_are_named_before_start_and_start_stays_offered", () => {
    render(withClient(<StandardizeFooter snap={snapOf([scored("1", "LOW"), scored("2", "LOW"), scored("3", "HIGH")])} />));
    expect(screen.getByText("2 files are LOW relevance. Review them in Upload before building knowledge?")).toBeTruthy();
    expect(screen.getByText("3 files will go to Context")).toBeTruthy(); // nothing is removed
    const start = screen.getByRole("button", { name: /Approve/ });
    expect(start.getAttribute("aria-disabled")).not.toBe("true");
  });

  test("test_1016_b4_no_low_file_keeps_the_usual_line", () => {
    render(withClient(<StandardizeFooter snap={snapOf([scored("1", "HIGH")])} />));
    expect(screen.getByText("One start: ingestion, then the knowledge build, then the SOW")).toBeTruthy();
  });
});
