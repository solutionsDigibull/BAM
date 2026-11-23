import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";

import type { ParseInfo, Snapshot, UploadRecord } from "../api/types";

const ragState = vi.hoisted(() => ({ current: { steps: [] as { key: string; label: string; status: string; error?: string }[], docs: [] as unknown[] } }));
const goScreen = vi.hoisted(() => vi.fn());
vi.mock("../rag/ragPipeline", async orig => ({
  ...(await orig<typeof import("../rag/ragPipeline")>()),
  useRag: (sel: (s: unknown) => unknown) => sel(ragState.current),
}));
vi.mock("../lib/route", async orig => ({ ...(await orig<typeof import("../lib/route")>()), goScreen }));

import { ParseView } from "./Ingestion";

const parse = (over: Partial<ParseInfo> = {}): ParseInfo => ({ state: "PARSED", pages: 0, sheets: 0, tables: 0, warnings: [], ocrPages: 0, unreadablePages: 0, ...over });
const file = (id: string, p?: ParseInfo): UploadRecord =>
  ({ id, name: `${id}.pdf`, size: 1, status: "stored", scan: "verified", released: true, uploadedAt: "2026-11-09T10:00:00Z", objectKey: "", parts: 1, batchId: "p", parse: p }) as UploadRecord;
const snapOf = (uploads: UploadRecord[]) =>
  ({ uploads, ingestion: { runId: "r", fileIds: uploads.map(u => u.id) } }) as unknown as Snapshot;
const setSteps = (extract: string, chunk = "done", error?: string) => {
  ragState.current = { docs: [], steps: [{ key: "chunk", label: "Chunk + embed", status: chunk }, { key: "extract", label: "Entity extraction", status: extract, error }] };
};
const row = (name: string) => screen.getByText(name).closest("li")!;
const kpi = (label: string) => within(screen.getByLabelText("Parse summary")).getByText(label).parentElement!.textContent;

beforeEach(() => { goScreen.mockClear(); setSteps("done"); });
afterEach(cleanup);

describe("Parse shows each file's own parse state", () => {
  test("parsed files stay Parsed when the knowledge build failed, with a separate banner", () => {
    setSteps("failed", "done", "Model account is out of credit");
    render(<ParseView snap={snapOf([file("a", parse()), file("b", parse())])} />);
    expect(within(row("a.pdf")).getByText("Parsed")).toBeTruthy();
    expect(within(row("b.pdf")).getByText("Parsed")).toBeTruthy();
    expect(screen.queryByText("Failed", { selector: ".dc-pill" })).toBeNull();
    const alert = screen.getByRole("alert");
    expect(within(alert).getByText("Knowledge build failed")).toBeTruthy();
    expect(alert.textContent).toContain("Model account is out of credit");
    expect(alert.textContent).toContain("Rebuild from Index.");
    expect(within(alert).getByRole("button", { name: "Go to Index" })).toBeTruthy();
    fireEvent.click(within(alert).getByRole("button"));
    expect(goScreen).toHaveBeenCalledWith("2.1");
  });

  test("one failed file among parsed files is the only Failed row, with its reason", () => {
    render(<ParseView snap={snapOf([file("a", parse({ sheets: 2, tables: 5 })), file("b", parse({ state: "PARSE_FAILED", reason: "Password protected" })), file("c", parse())])} />);
    expect(within(row("b.pdf")).getByText("Failed")).toBeTruthy();
    expect(within(row("b.pdf")).getByText("Password protected")).toBeTruthy();
    expect(within(row("a.pdf")).getByText("Parsed")).toBeTruthy();
    expect(within(row("a.pdf")).getByText("2 sheets · 5 tables")).toBeTruthy();
    expect(within(row("c.pdf")).getByText("Text, tables and structure extracted")).toBeTruthy();
    expect(screen.queryByRole("alert")).toBeNull();
  });

  test("failed file without a reason falls back to plain text", () => {
    render(<ParseView snap={snapOf([file("a", parse({ state: "PARSE_FAILED" }))])} />);
    expect(within(row("a.pdf")).getByText("Could not be read")).toBeTruthy();
  });

  test("a non-credit knowledge failure shows its own reason, or a fallback", () => {
    setSteps("failed", "done", "Embedding service timed out");
    const { unmount } = render(<ParseView snap={snapOf([file("a", parse())])} />);
    expect(screen.getByRole("alert").textContent).toContain("Embedding service timed out");
    expect(screen.getByRole("alert").textContent).not.toContain("credit");
    unmount();
    setSteps("failed");
    render(<ParseView snap={snapOf([file("a", parse())])} />);
    expect(screen.getByRole("alert").textContent).toContain("No reason reported · Rebuild from Index.");
  });

  test("parsed files stay Parsed while the knowledge build is running", () => {
    setSteps("running");
    render(<ParseView snap={snapOf([file("a", parse()), file("b", parse())])} />);
    expect(within(row("a.pdf")).getByText("Parsed")).toBeTruthy();
    expect(within(row("b.pdf")).getByText("Parsed")).toBeTruthy();
    expect(screen.queryByText("Parsing", { selector: ".dc-pill" })).toBeNull();
  });

  test("a file with no parse info is Pending, not Parsing", () => {
    setSteps("running");
    render(<ParseView snap={snapOf([file("a", undefined)])} />);
    expect(within(row("a.pdf")).getByText("Pending")).toBeTruthy();
    expect(within(row("a.pdf")).getByText("Waiting to be read")).toBeTruthy();
    expect(within(row("a.pdf")).queryByRole("img")).toBeNull();
    expect(screen.queryByText("Parsing", { selector: ".dc-pill" })).toBeNull();
  });

  test("a PARSING file shows the Parsing pill with a named spinner", () => {
    render(<ParseView snap={snapOf([file("a", parse({ state: "PARSING" }))])} />);
    const r = row("a.pdf");
    expect(r.textContent).toContain("Parsing");
    expect(within(r).getByRole("img", { name: "Parsing" })).toBeTruthy();
  });

  test("KPIs count per-file states for a mixed set", () => {
    setSteps("failed");
    render(<ParseView snap={snapOf([file("a", parse()), file("b", parse()), file("c", parse({ state: "PARSING" })), file("d", parse({ state: "PARSE_FAILED" })), file("e", undefined)])} />);
    expect(kpi("Ready files")).toBe("Ready files5");
    expect(kpi("Parsed")).toBe("Parsed2");
    expect(kpi("Parsing")).toBe("Parsing1");
    expect(kpi("Errors")).toBe("Errors1");
  });

  test("zero files shows zero counts and no rows", () => {
    render(<ParseView snap={snapOf([])} />);
    for (const l of ["Ready files", "Parsed", "Parsing", "Errors"]) expect(kpi(l)).toBe(`${l}0`);
    expect(screen.queryAllByRole("listitem").length).toBe(0);
  });
});
