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
// What is measured, and how accurately (polling every POLL_S, default 5 s):
//   - running / queued: GET W/builds (builds/router.py:55) every poll. A Sub-Skill still VALID after
//     the generate was accepted has not started: the API has no QUEUED state yet, so "queued" is
//     inferred (VALID while 4 others run). #1012 asks for a QUEUED stage; switch to it when it lands.
//   - gate time: the polls whose BuildRow.stage is one of ast_gate / static_gate / import_gate /
//     compliance_gates, summed. A passed gate leaves no timestamp on the API (builds/timeline.py
//     records failed gates only; #1012 asks for gate started/finished), so this is ± POLL_S.
//   - sandbox + Promptfoo: from GET W/timeline (builds/router.py:63), the TRANSITION steps into and
//     out of TESTING (server timestamps), summed over the build's cycles.
//   - runner loop limits (#138 update 2026-11-18; TARGETS.runner): BuildRow.attempt never above
//     MAX_CORRECTIONS (2); each Sub-Skill's max_iterations within 1-10 and its ADR 0023 case limit
//     within the 300 s policy; time in TESTING within the runner's 18 min cap.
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

const GATE_STAGES = new Set(["ast_gate", "static_gate", "import_gate", "compliance_gates"]);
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

/** Seconds in TESTING per Sub-Skill, from the timeline's TRANSITION steps (server timestamps). */
function testingSeconds(ids) {
  const timeline = get(`${W}/timeline`, "/projects/{project_id}/workflows/{workflow_id}/timeline");
  const out = {};
  for (const sub of timeline.sub_skills.filter((x) => ids.includes(x.sub_skill_id))) {
    let since = null;
    let total = 0;
    for (const step of (sub.steps || []).filter((x) => x.kind === "TRANSITION")) {
      const at = Date.parse(step.started_at);
      if (step.to_state === "TESTING" && since === null) since = at;
      else if (step.from_state === "TESTING" && since !== null) {
        total += (at - since) / 1000;
        since = null;
      }
    }
    out[sub.sub_skill_id] = total;
  }
  return out;
}

export default function (data) {
  const ids = data.ids;
  const track = Object.fromEntries(ids.map((id) => [id, { startedAt: null, stoppedAt: null, gates: 0, state: "VALID", queued: false }]));
  generate(ids);
  const began = Date.now();
  let last = began;
  let peak = 0;
  while (Date.now() - began < DEADLINE_S * 1000) {
    sleep(POLL_S);
    const now = Date.now();
    const rows = get(`${W}/builds`, "/projects/{project_id}/workflows/{workflow_id}/builds").sub_skills;
    const byId = Object.fromEntries(rows.map((r) => [r.sub_skill_id, r]));
    const active = ids.filter((id) => byId[id] && !NOT_STARTED.has(byId[id].state) && !STOPPED.has(byId[id].state));
    peak = Math.max(peak, active.length);
    for (const id of ids) {
      const row = byId[id];
      if (!row) continue;
      const t = track[id];
      t.state = row.state;
      check(row, { [`correction attempts ≤ ${TARGETS.runner.maxCorrections}`]: (r) => (r.attempt || 0) <= TARGETS.runner.maxCorrections });
      if (NOT_STARTED.has(row.state)) {
        if (active.length >= TARGETS.parallelBuilds) t.queued = true; // waiting for a slot
        continue;
      }
      if (t.startedAt === null) t.startedAt = now;
      if (GATE_STAGES.has(row.stage)) t.gates += (now - last) / 1000;
      if (STOPPED.has(row.state) && t.stoppedAt === null) t.stoppedAt = now;
    }
    last = now;
    if (ids.every((id) => track[id].stoppedAt !== null)) break;
  }
  running.add(peak);
  check(peak, { [`${Math.min(TARGETS.parallelBuilds, ids.length)} builds ran at once`]: (p) => p === Math.min(TARGETS.parallelBuilds, ids.length) });

  const testing = testingSeconds(ids);
  const firstStop = Math.min(...ids.map((id) => track[id].stoppedAt || Infinity));
  for (const id of ids) {
    const t = track[id];
    check(t, { "build stopped before the deadline": (x) => x.stoppedAt !== null });
    gatesS.add(t.gates, { sub_skill: id });
    sandboxS.add(testing[id] || 0, { sub_skill: id });
    check(testing[id] || 0, { [`time in TESTING within the ${TARGETS.runner.runnerCapSeconds} s runner cap`]: (s) => s <= TARGETS.runner.runnerCapSeconds });
    notFailed.add(t.stoppedAt !== null && !FAILED.has(t.state), { sub_skill: id });
    certified.add(t.state === "CERTIFIED" || t.state === "FROZEN", { sub_skill: id });
    // T04: a queued build later started (after another build stopped) and did not fail.
    if (t.queued) queuedThenRan.add(t.startedAt !== null && t.startedAt >= firstStop && !FAILED.has(t.state), { sub_skill: id });
  }
  if (ids.length > TARGETS.parallelBuilds) {
    check(ids, { "a build beyond the limit was seen queued": () => ids.some((id) => track[id].queued) });
  }
  console.log(JSON.stringify({ track, testing }));
}
