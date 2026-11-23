// E15.4-T03 / E15.4-T04 (#138): parallel Sub-Skill builds, and the 5th one queued.
//
// T03 "4 parallel builds": gates ≤ 5 min and sandbox + Promptfoo ≤ 10 min per Sub-Skill
//     (PLAN §28; TARGETS.gatesSeconds / sandboxPromptfooSeconds), 4 builds running at once.
// T04 "5th build queued": the 5th waits and does not fail (#138 safety check "Builds limited to 4
//     parallel (Temporal limit), 5th queues, not fails").
//
// How builds start: ONE call, POST /projects/{p}/workflows/{w}/generate {sub_skill_ids:[5 ids]}
// with an Idempotency-Key (server/api/sbam_api/isatvon/router.py:257), 202 + RunAccepted. It signals
// the ProjectPipeline waiting at WAIT_GENERATE, which runs at most plan.max_parallel builds at once
// (BuildScheduler in workflow state, server/workers/sbam_workers/pipeline/project_pipeline.py:_schedule;
// MAX_PARALLEL_BUILDS = 4, server/contracts/sbam_contracts/pipeline.py:20; env BUILD_MAX_PARALLEL,
// 1-16). The limit is PER PIPELINE, not global: builds of two workflows do not share the 4 slots.
//
// What is measured (#1012, merged as #1020: the API now says both directly):
//   - running / queued: GET W/builds (builds/router.py:55) every POLL_S (default 5 s). A Sub-Skill
//     whose BuildRow.stage is "queued" was moved to BUILDING by generate but waits for one of the
//     max_parallel slots (builds/dashboard.py _stage); any other stage of a non-VALID row is running.
//   - gate time: GET W/timeline (builds/router.py:63) `stages` (StageTiming, server timestamps):
//     per build attempt, the sum of finished_at - started_at over ast_gate, static_gate,
//     import_gate and compliance_gates (`stageTimes`).
//   - sandbox + Promptfoo: the same `stages`, each run_sandbox_tests timing.
//   - runner loop limits (#138 update 2026-11-18; TARGETS.runner): BuildRow.attempt never above
//     MAX_CORRECTIONS (2); each Sub-Skill's max_iterations within 1-10 and its ADR 0023 case limit
//     within the 300 s policy; each sandbox run within the runner's 18 min cap.
//
// Needs a real LLM and a sandbox host (the perf VM): under the CI/local LLM mock, sbam-codegen and
// sbam-testgen only replay recorded answers, so builds stop early. Locally it can only be loaded
// (selftest/init_check.mjs).
//
// Env: PROJECT_ID, WORKFLOW_ID (a workflow in ISATVON_REVIEW with ≥ BUILDS VALID Sub-Skills, the
// pipeline waiting for Generate), optional SUB_SKILL_IDS (comma list; default: the first BUILDS VALID
// ones of the tree), BUILDS (default parallelBuilds + 1 = 5), POLL_S, BUILD_DEADLINE_S.
import http from "k6/http";
import { check, sleep } from "k6";
import crypto from "k6/crypto";
import exec from "k6/execution";
import { Gauge, Rate, Trend } from "k6/metrics";

import { API, PROJECT_ID, WORKFLOW_ID, apiGet, guard, serverErrors, token } from "../lib/config.js";
import { TARGETS, caseLimitSeconds, commonThresholds } from "../lib/targets.js";

guard(["PROJECT_ID", "WORKFLOW_ID"]);

const W = `/projects/${PROJECT_ID}/workflows/${WORKFLOW_ID}`;
const BUILDS = Number(__ENV.BUILDS || TARGETS.parallelBuilds + 1);
const POLL_S = Number(__ENV.POLL_S || 5);
const DEADLINE_S = Number(__ENV.BUILD_DEADLINE_S || 90 * 60);

export const GATE_STAGES = new Set(["ast_gate", "static_gate", "import_gate", "compliance_gates"]);
const SANDBOX_STAGE = "run_sandbox_tests";
const QUEUED = "queued";
const NOT_STARTED = new Set(["VALID"]);
// Where a build stops for this test: certified, or parked for the FDE / failed.
const STOPPED = new Set([
  "CERTIFIED",
  "FROZEN",
  "NEEDS_FDE_REVIEW",
  "TESTING_BLOCKED",
  "BUILD_ERROR",
  "DEPENDENCY_FAILED",
  "INVALID",
]);
const FAILED = new Set(["BUILD_ERROR", "DEPENDENCY_FAILED"]);

const gatesS = new Trend("build_gates_s");
const sandboxS = new Trend("build_sandbox_promptfoo_s");
const running = new Gauge("builds_running_max");
const queuedThenRan = new Rate("build_queued_then_ran");
const notFailed = new Rate("build_not_failed");
const certified = new Rate("build_certified"); // reported, not a threshold: a real model may park one

export const options = {
  scenarios: {
    builds: { executor: "per-vu-iterations", vus: 1, iterations: 1, maxDuration: `${DEADLINE_S + 300}s` },
  },
  thresholds: Object.assign(commonThresholds(), {
    build_gates_s: [`max<${TARGETS.gatesSeconds}`],
    build_sandbox_promptfoo_s: [`max<${TARGETS.sandboxPromptfooSeconds}`],
    builds_running_max: [`value<=${TARGETS.parallelBuilds}`],
    build_queued_then_ran: ["rate==1"],
    build_not_failed: ["rate==1"],
    checks: ["rate==1"],
  }),
  summaryTrendStats: ["avg", "min", "med", "p(90)", "p(95)", "max"],
};

const get = (path, route) => {
  const res = apiGet(path, route);
  if (res.status !== 200) throw new Error(`GET ${route} answered ${res.status}`);
  return res.json();
};

/** The Sub-Skills to build, with the runner bound checks on their ISATVON. */
export function setup() {
  const tree = get(`${W}/macro-skills`, "/projects/{project_id}/workflows/{workflow_id}/macro-skills");
  const subs = tree.macros.flatMap((m) => m.sub_skills);
  const wanted = __ENV.SUB_SKILL_IDS ? __ENV.SUB_SKILL_IDS.split(",") : null;
  const picked = (wanted ? subs.filter((s) => wanted.includes(s.id)) : subs.filter((s) => s.state === "VALID")).slice(0, BUILDS);
  if (picked.length < BUILDS) exec.test.abort(`need ${BUILDS} VALID Sub-Skills, found ${picked.length}`);
  const r = TARGETS.runner;
  for (const s of picked) {
    const v = ((s.sub_skill || {}).isatvon_definition || {}).v_variables || {};
    const limit = caseLimitSeconds(v.max_iterations, v.budget_limit);
    check(v, {
      [`max_iterations within ${r.maxIterationsMin}-${r.maxIterationsMax}`]: (x) =>
        x.max_iterations >= r.maxIterationsMin && x.max_iterations <= r.maxIterationsMax,
      [`case limit within the ${r.casePolicySeconds} s policy`]: () => limit !== null && limit <= r.casePolicySeconds,
    });
  }
  return { ids: picked.map((s) => s.id) };
}

function generate(ids) {
  const res = http.post(`${API}${W}/generate`, JSON.stringify({ sub_skill_ids: ids }), {
    headers: {
      Authorization: `Bearer ${token()}`,
      "Content-Type": "application/json",
      "Idempotency-Key": crypto.hexEncode(crypto.randomBytes(16)),
    },
    tags: { name: "POST /projects/{project_id}/workflows/{workflow_id}/generate" },
  });
  if (res.status >= 500) serverErrors.add(1);
  if (!check(res, { "generate 202": (r) => r.status === 202 })) exec.test.abort(`generate answered ${res.status}: ${res.body}`);
}

/** A Sub-Skill's StageTiming list (#1020) as seconds: gate time per build attempt (the gate stages
 * of one cycle/attempt summed) and each sandbox run. A stage still open counts up to `now`. */
export function stageTimes(stages, now) {
  const seconds = (st) => ((st.finished_at ? Date.parse(st.finished_at) : now) - Date.parse(st.started_at)) / 1000;
  const gates = {};
  const sandbox = [];
  for (const st of stages || []) {
    if (GATE_STAGES.has(st.stage)) {
      const key = `${st.cycle ?? 0}/${st.attempt ?? 0}`;
      gates[key] = (gates[key] || 0) + seconds(st);
    } else if (st.stage === SANDBOX_STAGE) sandbox.push(seconds(st));
  }
  return { gates: Object.values(gates), sandbox };
}

function timings(ids) {
  const timeline = get(`${W}/timeline`, "/projects/{project_id}/workflows/{workflow_id}/timeline");
  const now = Date.now();
  return Object.fromEntries(
    timeline.sub_skills.filter((x) => ids.includes(x.sub_skill_id)).map((x) => [x.sub_skill_id, stageTimes(x.stages, now)]),
  );
}

export default function (data) {
  const ids = data.ids;
  const track = Object.fromEntries(ids.map((id) => [id, { startedAt: null, stoppedAt: null, state: "VALID", queued: false }]));
  generate(ids);
  const began = Date.now();
  let peak = 0;
  while (Date.now() - began < DEADLINE_S * 1000) {
    sleep(POLL_S);
    const now = Date.now();
    const rows = get(`${W}/builds`, "/projects/{project_id}/workflows/{workflow_id}/builds").sub_skills;
    const byId = Object.fromEntries(rows.map((r) => [r.sub_skill_id, r]));
    const started = (r) => r && !NOT_STARTED.has(r.state) && r.stage !== QUEUED;
    const active = ids.filter((id) => started(byId[id]) && !STOPPED.has(byId[id].state));
    peak = Math.max(peak, active.length);
    for (const id of ids) {
      const row = byId[id];
      if (!row) continue;
      const t = track[id];
      t.state = row.state;
      check(row, { [`correction attempts ≤ ${TARGETS.runner.maxCorrections}`]: (r) => (r.attempt || 0) <= TARGETS.runner.maxCorrections });
      if (row.stage === QUEUED) t.queued = true; // waiting for one of the max_parallel slots
      if (!started(row)) continue;
      if (t.startedAt === null) t.startedAt = now;
      if (STOPPED.has(row.state) && t.stoppedAt === null) t.stoppedAt = now;
    }
    if (ids.every((id) => track[id].stoppedAt !== null)) break;
  }
  running.add(peak);
  check(peak, { [`${Math.min(TARGETS.parallelBuilds, ids.length)} builds ran at once`]: (p) => p === Math.min(TARGETS.parallelBuilds, ids.length) });

  const times = timings(ids);
  const firstStop = Math.min(...ids.map((id) => track[id].stoppedAt || Infinity));
  for (const id of ids) {
    const t = track[id];
    check(t, { "build stopped before the deadline": (x) => x.stoppedAt !== null });
    const { gates, sandbox } = times[id] || { gates: [], sandbox: [] };
    check(gates, { "gate timings recorded": (g) => g.length > 0 });
    check(sandbox, { "sandbox timings recorded": (x) => x.length > 0 });
    for (const g of gates) gatesS.add(g, { sub_skill: id });
    for (const x of sandbox) {
      sandboxS.add(x, { sub_skill: id });
      check(x, { [`sandbox run within the ${TARGETS.runner.runnerCapSeconds} s runner cap`]: (v) => v <= TARGETS.runner.runnerCapSeconds });
    }
    notFailed.add(t.stoppedAt !== null && !FAILED.has(t.state), { sub_skill: id });
    certified.add(t.state === "CERTIFIED" || t.state === "FROZEN", { sub_skill: id });
    // T04: a queued build later started (after another build stopped) and did not fail.
    if (t.queued) queuedThenRan.add(t.startedAt !== null && t.startedAt >= firstStop && !FAILED.has(t.state), { sub_skill: id });
  }
  if (ids.length > TARGETS.parallelBuilds) {
    check(ids, { "a build beyond the limit was seen queued": () => ids.some((id) => track[id].queued) });
  }
  console.log(JSON.stringify({ track, times }));
}
