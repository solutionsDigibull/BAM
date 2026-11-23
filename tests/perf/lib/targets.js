// E15.4 (#138) performance targets: the ONE place the numbers live. Every scenario builds its
// `options.thresholds` from here, so a breach makes `k6 run` exit non-zero (exit code 99).
//
// Sources:
//   PLAN §28 "Release acceptance targets" (docs/plan/06-mvp-dod-delivery-release.md, lines 176-181)
//   Issue #138, "Inputs" table row "Targets" and test cases E15.4-T01..T06.
//
// These are release targets, not measured baselines. Before a breach is trusted, measure a baseline
// on the prod-like deploy VM (same image digests as the release, obs profile on). See README.md.

export const TARGETS = {
  // PLAN §28: "API p95: ≤ 500 ms for interactive endpoints". #138 T01: "p95 ≤ 500 ms".
  interactiveP95Ms: 500,
  // #138 T01 "error rate < 1%"; safety check "Error rate < 1% during load".
  errorRate: 0.01,
  // #138 safety check "No 5xx or tenant leakage under concurrency": zero 5xx responses.
  max5xx: 0,
  // PLAN §28: "ISATVON grid load ≤ 2 s for 500 Sub-Skills". #138 T02: "Grid data + render ≤ 2 s".
  gridP95Ms: 2000,
  // PLAN §28 / #138 T02: the grid is measured with 500 Sub-Skills.
  gridSubSkills: 500,
  // PLAN §28: "≥ 10 concurrent users (MVP)". #138 T01: "10 VUs 15 min mixed endpoints".
  interactiveVus: 10,
  interactiveDuration: "15m",
  // PLAN §28: "SOW draft: ≤ 5 min after the knowledge version is READY (20 files × 15 MB maximum)".
  // #138 T05: "20 × 15 MB files; All PARSED". The 2026-11-18 update says the SOW timing predates
  // the workflow pivot, so T05 encodes "all PARSED" and records knowledge READY time only.
  ingestFiles: 20,
  ingestFileBytes: 15 * 1024 * 1024, // MAX_FILE_BYTES, server/contracts/sbam_contracts/documents.py:51
  ingestSettleSeconds: 30 * 60, // how long T05 waits for PARSED before failing (not a target)
  sowAfterReadySeconds: 5 * 60, // NOT encoded yet: see README "Not covered"
  // PLAN §28: "Validation gates: ≤ 5 min per Sub-Skill"; "Sandbox + Promptfoo: ≤ 10 min per
  // Sub-Skill"; "≥ 4 parallel Sub-Skill builds". #138 T03/T04 (scenarios/t03-t04-parallel-builds.js).
  // parallelBuilds is MAX_PARALLEL_BUILDS (server/contracts/sbam_contracts/pipeline.py:20), the
  // per-pipeline default of build.max_parallel (BUILD_MAX_PARALLEL, 1-16).
  gatesSeconds: 5 * 60,
  sandboxPromptfooSeconds: 10 * 60,
  parallelBuilds: 4,
  // #138 "Update 2026-11-18": timings for the workbench screens. PROVISIONAL: no agreed number;
  // asked on #138. Until the owner sets one, the screens' data calls (the workbench snapshot:
  // client/src/workbench/http/snapshot.ts buildSnapshot) use PLAN §28's interactive API p95.
  // Encoded in T01 as http_req_duration{screen:workbench}.
  workbenchScreenP95Ms: 500,
  // #138 "Update 2026-11-18": the Temporal runner's loop limits. These are bounds the platform
  // enforces, encoded as checks (T02 on the seeded grid, T03 on every polled build):
  runner: {
    // server/contracts/sbam_contracts/build.py:20 MAX_CORRECTIONS = 2 ("TD §13.2: at most 2
    // correction attempts per build cycle"), then NEEDS_FDE_REVIEW (.claude/rules/temporal.md).
    maxCorrections: 2,
    // TD §10 (docs/design/10-isatvon-1-4-contract.md:61) / ADR 0010 O-20: max_iterations is 1-10.
    maxIterationsMin: 1,
    maxIterationsMax: 10,
    // ADR 0023 §13 (docs/adr/0023-sandbox-adapter.md:77-79): a case may run
    // max_iterations x 2 x budget_ms, never below 60 s; a bound needing more than the policy's
    // 300 s is refused (INPUT_MISMATCH). The runner gets min(case x cases + 30 s, 18 min).
    caseFloorSeconds: 60,
    casePolicySeconds: 300,
    runnerCapSeconds: 18 * 60,
  },
};

/** ADR 0023 §13: the per-case limit (seconds) a Sub-Skill's loop bounds give its sandbox run.
 * `budget` is v_variables.budget_limit, "<n>ms" or "<n>s" (isatvon14.parse_budget_ms); null when
 * it does not parse. */
export function caseLimitSeconds(maxIterations, budget) {
  const m = /^\s*(\d{1,9})\s*(ms|s)(?:\s+[\s\S]*)?$/.exec(String(budget || ""));  // isatvon14.BUDGET
  if (!m) return null;
  const ms = Number(m[1]) * (m[2] === "s" ? 1000 : 1);
  return Math.max(TARGETS.runner.caseFloorSeconds, (maxIterations * 2 * ms) / 1000);
}

/** Thresholds shared by every API scenario: <1% failed requests and no 5xx at all. */
export function commonThresholds() {
  return {
    http_req_failed: [`rate<${TARGETS.errorRate}`],
    server_errors: [`count<=${TARGETS.max5xx}`],
  };
}
