import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { Refine } from "@refinedev/core";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";

import type { BuildsResponse, TestRunOut, TestRunTraces, TestRunsResponse, TestsResponse } from "@/contracts";

import { type BamApi, dataProvider, setBamApi } from "../api/adapter";
import { TestsPanel } from "./TestsPanel";

const SUB = "0190f3a2-7b1c-7d4e-8f00-0000000000d1";
const RUN_ID = "0190f3a2-7b1c-7d4e-8f00-0000000000e1";
const SANDBOX = "0190f3a2-7b1c-7d4e-8f00-0000000000f1";
const BUILDS: BuildsResponse = {
  workflow_id: "w1", workflow_state: "BUILDING", active: false,
  sub_skills: [{ sub_skill_id: SUB, skill_id: "MS01.1", skill_name: "Verify payment", state: "TESTING", stage: "run_sandbox_tests", attempt: 0, gates: {} }],
};
const TESTS: TestsResponse = {
  dataset: {
    version: 2, sha256: "a".repeat(64), edited_by_fde: false, files_keys: [], created_at: "2026-11-18T10:00:00Z",
    cases: [
      { id: "c1", name: "happy_path", input: { amount: 10 }, expected_terminal: "SUCCESS", expected_output: { ok: true }, kind: "PASS_FIRST" },
      { id: "c2", name: "over_limit", input: { amount: 99999 }, expected_terminal: "ESCALATED", kind: "ESCALATION" },
      { id: "c3", name: "empty_input", input: {}, expected_terminal: "NO_OP", kind: "NO_OP" },
      { id: "c4", name: "missing_amount", input: {}, expected_terminal: "ESCALATED", kind: "EDGE" },
    ],
  },
  input_schema: { type: "object", properties: { amount: { type: "number" } }, additionalProperties: false },
};
const RUN = (over: Partial<TestRunOut> = {}): TestRunOut => ({
  id: RUN_ID, sub_skill_id: SUB, code_attempt_id: "c1", sandbox_run_id: SANDBOX, suite_sha256: "b".repeat(64), state: "FAIL", total: 3, passed: 2, failed: 1,
  results: [
    { case: "happy_path", type: "terminal_state", passed: true },
    { case: "happy_path", type: "output_schema", passed: true },
    { case: "over_limit", type: "terminal_state", passed: false, message: "ended SUCCESS" },
  ],
  created_at: "2026-11-18T11:00:00Z", ...over,
});
const TRACES: TestRunTraces = {
  run_id: RUN_ID,
  traces: [
    { case_id: "happy_path", terminal: "SUCCESS", iterations: 1, handoff_rows: 1, ui_updates: ["done"], passes: [{ pass: 1, fresh_state: {}, action_output: {}, check_output: {}, action_ms: 12, check_ms: 3, ui_update: "Payment verified", gate_eval: { success: true, escalation: false } }] },
    { case_id: "over_limit", terminal: null, iterations: 2, handoff_rows: 0, ui_updates: [], passes: [], error: { category: "ASSERTION_FAILED", pass: 2, step: "check", elapsed_ms: 5, message: "ended SUCCESS, expected ESCALATED" } },
  ],
};

const addTestCase = vi.fn(async () => TESTS.dataset!.cases[0]!);
const editTestCase = vi.fn(async () => TESTS.dataset!.cases[0]!);
const deleteTestCase = vi.fn(async () => undefined);

const install = (over: Partial<BamApi> = {}) =>
  setBamApi({
    getWorkflowBuilds: async () => BUILDS,
    getSubSkillTests: async () => TESTS,
    getTestRuns: async (): Promise<TestRunsResponse> => ({ runs: [RUN()] }),
    getTestRunTraces: async () => TRACES,
    addTestCase,
    editTestCase,
    deleteTestCase,
    ...over,
  } as unknown as BamApi);
const renderPanel = (id = "w1") =>
  render(
    <div className="bam-wb">
      <Refine dataProvider={dataProvider} options={{ disableTelemetry: true, reactQuery: { clientConfig: { defaultOptions: { queries: { retry: false } } } } }}>
        <TestsPanel workflowId={id} />
      </Refine>
    </div>,
  );
beforeEach(() => window.history.pushState({}, "", "/projects/p1/workbench"));
afterEach(() => {
  cleanup();
  setBamApi(null);
});

describe("the tests of a Sub-Skill in Translate (#715)", () => {
  beforeEach(() => { addTestCase.mockClear(); editTestCase.mockClear(); deleteTestCase.mockClear(); });
  test("test_715_a_run_shows_its_state_the_pass_count_and_each_cases_result", async () => {
    install();
    renderPanel();
    const runs = await screen.findByRole("list", { name: "Test runs" });
    expect(runs.textContent).toContain("Failed");
    expect(runs.textContent).toContain("2 of 3 passed");
    const results = within(runs).getByRole("list", { name: "Results by case" });
    expect(results.textContent).toContain("happy_path");
    expect(results.textContent).toContain("terminal state failed (ended SUCCESS)");
  });

  test("test_715_the_sandbox_log_is_a_download_of_that_runs_route", async () => {
    install();
    renderPanel();
    const link = (await screen.findByText("Sandbox log")).closest("a")!;
    expect(link.getAttribute("href")).toBe(`/api/proxy/api/v1/projects/p1/workflows/w1/sandbox-runs/${SANDBOX}/logs`);
    expect(link.hasAttribute("download")).toBe(true);
  });

  test("test_715_the_traces_load_on_request_and_show_each_pass_and_the_failing_step", async () => {
    const getTestRunTraces = vi.fn(async () => TRACES);
    install({ getTestRunTraces });
    renderPanel();
    await screen.findByRole("list", { name: "Test runs" });
    expect(getTestRunTraces).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Show the traces" }));
    const trace = await screen.findByRole("region", { name: "Trace of happy_path" });
    expect(trace.textContent).toContain("action 12 ms");
    expect(trace.textContent).toContain("Payment verified");
    const failing = screen.getByRole("region", { name: "Trace of over_limit" });
    expect(failing.textContent).toContain("assertion failed");
    expect(failing.textContent).toContain("check step of pass 2");
    expect(getTestRunTraces).toHaveBeenCalledWith("w1", SUB, RUN_ID);
  });

  test("test_715_a_non_certifying_run_says_it_does_not_certify", async () => {
    install({ getTestRuns: async () => ({ runs: [RUN({ state: "NON_CERTIFYING", non_certifying: true })] }) });
    renderPanel();
    expect((await screen.findByText(/This run does not certify/)).textContent).toBeTruthy();
    expect(screen.getByText("Not certifying")).toBeTruthy();
  });

  test("test_715_the_test_data_lists_the_cases_with_their_input_as_text", async () => {
    install();
    renderPanel();
    const cases = await screen.findByRole("list", { name: "Test cases" });
    expect(cases.textContent).toContain("Passes first time");
    expect(cases.textContent).toContain("Escalates");
    expect(within(cases).getByLabelText("Input of over_limit").textContent).toContain("99999");
    expect(screen.getByText("Synthetic, generated")).toBeTruthy();
  });

  test("test_128_an_editable_dataset_has_add_edit_and_delete_controls", async () => {
    install();
    renderPanel();
    await screen.findByRole("list", { name: "Test cases" });
    expect(screen.getByRole("button", { name: "Add case" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Edit happy_path" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Delete happy_path" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: /run|start/i })).toBeNull();
  });

  test("keeps other case actions disabled until the open draft is cancelled", async () => {
    install();
    renderPanel();
    await screen.findByRole("list", { name: "Test cases" });
    fireEvent.click(screen.getByRole("button", { name: "Edit happy_path" }));
    for (const name of ["Add case", "Edit over_limit", "Delete over_limit"]) {
      expect((screen.getByRole("button", { name }) as HTMLButtonElement).disabled).toBe(true);
    }
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    for (const name of ["Add case", "Edit over_limit", "Delete over_limit"]) {
      expect((screen.getByRole("button", { name }) as HTMLButtonElement).disabled).toBe(false);
    }
  });

  test("test_128_edit_sends_only_editable_fields_with_the_current_dataset_hash", async () => {
    install();
    renderPanel();
    await screen.findByRole("list", { name: "Test cases" });
    fireEvent.click(screen.getByRole("button", { name: "Edit happy_path" }));
    fireEvent.change(screen.getByRole("textbox", { name: "Input JSON" }), { target: { value: '{"amount":12}' } });
    fireEvent.click(screen.getByRole("button", { name: "Save case" }));
    await waitFor(() => expect(editTestCase).toHaveBeenCalledWith("w1", SUB, "c1", { input: { amount: 12 }, expected_terminal: "SUCCESS" }, "a".repeat(64)));
    await waitFor(() => expect(screen.queryByRole("textbox", { name: "Input JSON" })).toBeNull());
    expect((screen.getByRole("button", { name: "Add case" }) as HTMLButtonElement).disabled).toBe(false);
    expect((screen.getByRole("button", { name: "Edit over_limit" }) as HTMLButtonElement).disabled).toBe(false);
  });

  test("test_128_add_creates_an_FDE_case_with_the_dataset_hash", async () => {
    install();
    renderPanel();
    await screen.findByRole("list", { name: "Test cases" });
    fireEvent.click(screen.getByRole("button", { name: "Add case" }));
    fireEvent.change(screen.getByRole("textbox", { name: "Case name" }), { target: { value: "manual_case" } });
    fireEvent.change(screen.getByRole("textbox", { name: "Input JSON" }), { target: { value: '{"amount":5}' } });
    fireEvent.click(screen.getByRole("button", { name: "Save case" }));
    await waitFor(() => expect(addTestCase).toHaveBeenCalledWith("w1", SUB, { name: "manual_case", input: { amount: 5 }, expected_terminal: "SUCCESS" }, "a".repeat(64)));
  });

  test("test_128_delete_is_confirmed_and_pins_the_current_dataset_hash", async () => {
    const confirm = vi.spyOn(window, "confirm").mockReturnValue(true);
    install();
    renderPanel();
    await screen.findByRole("list", { name: "Test cases" });
    fireEvent.click(screen.getByRole("button", { name: "Delete happy_path" }));
    await waitFor(() => expect(deleteTestCase).toHaveBeenCalledWith("w1", SUB, "c1", "a".repeat(64)));
    expect(confirm).toHaveBeenCalled();
    confirm.mockRestore();
  });

  test("test_128_a_frozen_or_certified_sub_skill_is_read_only", async () => {
    install({ getWorkflowBuilds: async () => ({ ...BUILDS, sub_skills: [{ ...BUILDS.sub_skills[0]!, state: "CERTIFIED" }] }) });
    renderPanel();
    await screen.findByRole("list", { name: "Test cases" });
    expect(screen.queryByRole("button", { name: "Add case" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Edit happy_path" })).toBeNull();
    expect(screen.getAllByText(/frozen/i).length).toBeGreaterThan(0);
  });

  test.each([
    [423, "RESOURCE_LOCKED", /Sub-Skill is certified, frozen, or superseded/],
    [423, "WORKFLOW_FROZEN", /workflow is frozen/],
    [409, "WORKFLOW_BUILDING", /workflow is building/],
  ])("shows the server lock reason on a refused case save (%s %s)", async (statusCode, code, message) => {
    editTestCase.mockRejectedValueOnce(Object.assign(new Error("refused"), { statusCode, problem: { code } }));
    install();
    renderPanel();
    await screen.findByRole("list", { name: "Test cases" });
    fireEvent.click(screen.getByRole("button", { name: "Edit happy_path" }));
    fireEvent.click(screen.getByRole("button", { name: "Save case" }));
    expect(await screen.findByText(message)).toBeTruthy();
    expect(screen.getByRole("textbox", { name: "Input JSON" })).toBeTruthy();
  });

  test("an empty refreshed Sub-Skill list exposes no case editor", async () => {
    install({ getWorkflowBuilds: async () => ({ ...BUILDS, sub_skills: [] }) });
    renderPanel();
    expect(await screen.findByText("Nothing is building")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Add case" })).toBeNull();
  });

  test("test_128_stale_dataset_write_requires_reload_and_does_not_overwrite", async () => {
    editTestCase.mockRejectedValueOnce(Object.assign(new Error("stale"), { statusCode: 412 }));
    install();
    renderPanel();
    await screen.findByRole("list", { name: "Test cases" });
    fireEvent.click(screen.getByRole("button", { name: "Edit happy_path" }));
    fireEvent.click(screen.getByRole("button", { name: "Save case" }));
    expect(await screen.findByText(/Someone else changed these test cases/)).toBeTruthy();
    expect(screen.getByRole("button", { name: "Reload" })).toBeTruthy();
  });

  test("test_128_delete_stays_disabled_at_the_three_case_minimum", async () => {
    install({ getSubSkillTests: async () => ({ ...TESTS, dataset: { ...TESTS.dataset!, cases: TESTS.dataset!.cases.slice(0, 3) } }) });
    renderPanel();
    await screen.findByRole("list", { name: "Test cases" });
    expect((screen.getByRole("button", { name: "Delete happy_path" }) as HTMLButtonElement).disabled).toBe(true);
  });

  test("test_715_no_runs_and_no_test_data_are_empty_states", async () => {
    install({ getTestRuns: async () => ({ runs: [] }), getSubSkillTests: async () => ({ dataset: null }) });
    renderPanel();
    expect(await screen.findByText("Tests not run yet")).toBeTruthy();
    expect(await screen.findByText("No test data yet")).toBeTruthy();
  });

  test("test_715_another_sub_skill_reads_its_own_runs", async () => {
    const getTestRuns = vi.fn(async () => ({ runs: [] }));
    install({
      getWorkflowBuilds: async () => ({ ...BUILDS, sub_skills: [...BUILDS.sub_skills, { ...BUILDS.sub_skills[0]!, sub_skill_id: "s2", skill_name: "Book entry" }] }),
      getTestRuns,
    });
    renderPanel();
    await screen.findByText("Tests not run yet");
    fireEvent.change(screen.getByLabelText("Sub-Skill"), { target: { value: "s2" } });
    await waitFor(() => expect(getTestRuns).toHaveBeenCalledWith("w1", "s2"));
  });

  test("test_715_a_failed_load_shows_the_detail_and_a_retry", async () => {
    install({ getTestRuns: async () => { throw Object.assign(new Error("x"), { statusCode: 500, problem: { detail: "the runs store is down" } }); } });
    renderPanel();
    expect((await screen.findByText("the runs store is down")).textContent).toBeTruthy();
    expect(screen.getAllByRole("button", { name: "Retry" }).length).toBeGreaterThan(0);
  });

  test("test_715_another_tenants_workflow_is_the_forbidden_state", async () => {
    install({ getWorkflowBuilds: async () => { throw Object.assign(new Error("x"), { statusCode: 404 }); } });
    renderPanel();
    expect(await screen.findByText("You can't see these tests")).toBeTruthy();
  });

  test("test_715_no_workflow_is_the_empty_state", async () => {
    install();
    renderPanel("");
    expect(await screen.findByText("No tests yet")).toBeTruthy();
  });
});
