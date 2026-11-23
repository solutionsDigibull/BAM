import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { Refine } from "@refinedev/core";
import { afterEach, describe, expect, test, vi } from "vitest";

import type { KnowledgeDiff } from "@/contracts";

import { type BamApi, dataProvider, setBamApi } from "../api/adapter";
import { KnowledgeDiffPanel } from "./KnowledgeDiffPanel";

const diff = (over: Partial<KnowledgeDiff> = {}): KnowledgeDiff => ({
  knowledge_version_id: "kv2", against_version_id: "kv1", version: 2, against_version: 1,
  added: 2, removed: 1, unchanged: 7, retyped: 0, relations_added: 3, relations_removed: 1,
  added_entities: [{ name: "Acme", type: "Customer" }, { name: "Widget", type: "Product" }],
  removed_entities: [{ name: "Old Co", type: "Customer" }],
  documents_added: ["rfq-v2.pdf"], documents_removed: [], ...over,
});
const install = (get: BamApi["getKnowledgeDiff"]) => setBamApi({ getKnowledgeDiff: get } as unknown as BamApi);
const view = (version = 2) =>
  render(
    <div className="bam-wb">
      <Refine dataProvider={dataProvider} options={{ disableTelemetry: true, reactQuery: { clientConfig: { defaultOptions: { queries: { retry: false } } } } }}>
        <KnowledgeDiffPanel versionId="kv2" version={version} />
      </Refine>
    </div>,
  );
const fail = (statusCode: number, detail?: string) => Promise.reject(Object.assign(new Error("failed"), { statusCode, problem: detail ? { detail } : undefined }));

afterEach(() => {
  cleanup();
  setBamApi(null);
});

describe("the knowledge version diff in the workbench, read only (#716)", () => {
  test("e716_t01_loaded_shows_counts_documents_and_entity_names", async () => {
    install(async () => diff());
    view();
    expect(await screen.findByText("Changes since v1")).toBeTruthy();
    expect(screen.getByRole("list", { name: "Counts" }).textContent).toContain("+2");
    expect(screen.getByText(/rfq-v2\.pdf/)).toBeTruthy();
    expect(screen.getByText("Acme")).toBeTruthy();
    expect(screen.getByText("Old Co")).toBeTruthy();
  });

  test("e716_t02_loading_then_empty_when_nothing_changed", async () => {
    install(() => new Promise((r) => setTimeout(() => r(diff({ added: 0, removed: 0, retyped: 0, relations_added: 0, relations_removed: 0 })), 20)));
    view();
    expect(screen.getByText(/Loading the changes/)).toBeTruthy();
    expect(await screen.findByText(/Nothing changed since v1/)).toBeTruthy();
  });

  test("e716_t03_error_shows_detail_and_retry_asks_again", async () => {
    const get = vi.fn().mockImplementationOnce(() => fail(503, "The graph store is unavailable")).mockResolvedValue(diff());
    install(get);
    view();
    expect((await screen.findByRole("alert")).textContent).toContain("The graph store is unavailable");
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    await waitFor(() => expect(screen.getByText("Changes since v1")).toBeTruthy());
    expect(get).toHaveBeenCalledTimes(2);
  });

  test("e716_t04_forbidden_and_no_earlier_version_are_said_in_words", async () => {
    install(() => fail(403));
    view();
    expect((await screen.findByRole("alert")).textContent).toContain("not assigned");
    cleanup();
    install(() => fail(404));
    view();
    expect(await screen.findByText(/no earlier version/)).toBeTruthy();
  });

  test("e716_t05_the_first_version_has_nothing_to_compare_and_asks_nothing", async () => {
    const get = vi.fn();
    install(get);
    const { container } = view(1);
    expect(container.textContent).toBe("");
    expect(get).not.toHaveBeenCalled();
  });
});
