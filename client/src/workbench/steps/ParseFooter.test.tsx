import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";

import type { Snapshot } from "../api/types";

const ragState = vi.hoisted(() => ({ current: { steps: [] as { key: string; label: string; status: string }[], docs: [] as unknown[] } }));
const goScreen = vi.hoisted(() => vi.fn());
vi.mock("../rag/ragPipeline", async orig => ({
  ...(await orig<typeof import("../rag/ragPipeline")>()),
  useRag: (sel: (s: unknown) => unknown) => sel(ragState.current),
}));
vi.mock("../lib/route", async orig => ({ ...(await orig<typeof import("../lib/route")>()), goScreen, browsedHere: () => false }));

import { ParseFooter } from "./Ingestion";

const snap = { uploads: [], ingestion: { runId: "r", fileIds: [] } } as unknown as Snapshot;
const setExtract = (status: string, chunk = "done") => {
  ragState.current = { docs: [], steps: [{ key: "chunk", label: "Chunk + embed", status: chunk }, { key: "extract", label: "Entity extraction", status: status }] };
};

beforeEach(() => { goScreen.mockClear(); setExtract("running"); });
afterEach(cleanup);

describe("Parse footer waits on the knowledge build and says so", () => {
  test("while the knowledge build runs it says that, not 'Parsing', and does not advance", () => {
    render(<ParseFooter snap={snap} />);
    expect(screen.getByRole("status").textContent).toContain("Waiting for the knowledge build to finish");
    expect(screen.queryByText(/Parsing the standardized files/)).toBeNull();
    expect(goScreen).not.toHaveBeenCalled();
  });

  test("it still advances to Review once the extract step is done", () => {
    const { rerender } = render(<ParseFooter snap={snap} />);
    setExtract("done");
    rerender(<ParseFooter snap={snap} />);
    expect(screen.getByRole("status").textContent).toContain("Extraction complete");
    expect(goScreen).toHaveBeenCalledWith("1.4");
  });

  test("a failed step still shows its failure and Retry, and does not advance", () => {
    setExtract("running", "failed");
    render(<ParseFooter snap={snap} />);
    expect(screen.getByRole("status").textContent).toContain("Chunk + embed failed");
    expect(screen.getByRole("button", { name: /Retry/ })).toBeTruthy();
    expect(goScreen).not.toHaveBeenCalled();
  });
});

describe("Parse has an Approve button that opens Review", () => {
  const approve = () => screen.getByRole("button", { name: /Approve/ });

  test("test_ingest_approve_parse_waits_for_the_extraction", () => {
    render(<ParseFooter snap={snap} />);
    expect(approve().getAttribute("aria-disabled")).toBe("true");
    fireEvent.click(approve());
    expect(goScreen).not.toHaveBeenCalled();
  });

  test("test_ingest_approve_parse_opens_review_when_the_extraction_is_done", () => {
    setExtract("done");
    render(<ParseFooter snap={{ ...snap } as Snapshot} />);
    goScreen.mockClear(); // arriving with the work done may already have advanced
    fireEvent.click(approve());
    expect(goScreen).toHaveBeenCalledWith("1.4");
  });
});
