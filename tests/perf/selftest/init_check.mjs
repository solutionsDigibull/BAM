// k6-free check of the scenarios' init context (#138), for machines without k6:
//   node tests/perf/selftest/init_check.mjs
// It stubs the k6/* modules, imports every scenario with test env, and asserts that
//   - each module graph resolves and its init code runs,
//   - options.thresholds carries the encoded targets (so a real k6 run would fail on breach),
//   - the production guard refuses BASE_URL values containing "prod".
// It does NOT run load or evaluate thresholds; only `k6 run` (see run_t06.sh) proves the exit code.
import assert from "node:assert/strict";
import { register } from "node:module";
import { pathToFileURL } from "node:url";

const stub = `
const fn = () => ({});
export default { get: (url) => (globalThis.__GET ? globalThis.__GET(url) : {}), post: (url) => { (globalThis.__POSTS ||= []).push(url); return { status: 202 }; }, patch: fn, batch: () => [], CookieJar: class {},
  expectedStatuses: (...s) => s, randomBytes: () => new ArrayBuffer(8), sha256: () => "", hexEncode: () => "", b64encode: () => "",
  test: { abort(msg) { throw new Error("aborted: " + msg); } }, vu: {}, scenario: {} };
export const check = () => true, sleep = () => {};
export class Counter { add() {} } export class Trend { add() {} } export class Rate { add() {} }
export class Gauge { add() {} }
`;
const hooks = `
export async function resolve(spec, ctx, next) {
  if (spec === "k6" || spec.startsWith("k6/")) return { url: "data:text/javascript," + encodeURIComponent(${JSON.stringify(stub)}), shortCircuit: true };
  return next(spec, ctx);
}`;
register("data:text/javascript," + encodeURIComponent(hooks));

const here = new URL(".", import.meta.url);
const load = async (file, env) => {
  globalThis.__ENV = env;
  return import(new URL(`../scenarios/${file}`, here).href + `?${Math.random()}`);
};
const ENV = {
  BASE_URL: "http://127.0.0.1:8765",
  TOKEN: "selftest",
  PROJECT_ID: "00000000-0000-4000-8000-000000000001",
  WORKFLOW_ID: "00000000-0000-4000-8000-000000000002",
};

const t01 = await load("t01-interactive.js", ENV);
assert.deepEqual(t01.options.thresholds["http_req_duration{scenario:interactive}"], ["p(95)<500"]);
assert.deepEqual(t01.options.thresholds.http_req_failed, ["rate<0.01"]);
assert.equal(t01.options.scenarios.interactive.vus, 10);
assert.equal(t01.options.scenarios.interactive.duration, "15m");
// #138 update 2026-11-18: workbench screen calls, PROVISIONAL 500 ms (TARGETS.workbenchScreenP95Ms)
assert.deepEqual(t01.options.thresholds["http_req_duration{screen:workbench}"], ["p(95)<500"]);
assert.ok(t01.ENDPOINTS.some(([path, , , screen]) => screen && path.includes("include_deleted=true")));
// /registry 404s while no runtime registry is active (registry/router.py): 200 or 404, that route only
assert.deepEqual(t01.ENDPOINTS.filter((e) => e[4]).map((e) => [e[0], e[4]]), [["/registry", [200, 404]]]);
console.log("init_check: OK t01-interactive.js", JSON.stringify(t01.options.thresholds));

const t02 = await load("t02-grid.js", ENV);
assert.deepEqual(t02.options.thresholds.grid_load_ms, ["p(95)<2000"]);
assert.deepEqual(t02.options.thresholds["http_req_duration{scenario:grid}"], ["p(95)<2000"]);
console.log("init_check: OK t02-grid.js", JSON.stringify(t02.options.thresholds));

const t05 = await load("t05-ingestion.js", ENV);
assert.deepEqual(t05.options.thresholds.ingest_documents_parsed, ["rate==1"]);
assert.equal(t05.options.scenarios.upload.vus, 20);
console.log("init_check: OK t05-ingestion.js", JSON.stringify(t05.options.thresholds));

// T05 bug (2026-11-23 laptop run, 3/20 "parsed"): file names must not depend on per-VU init. k6 runs
// module code once per VU; setup() runs once and hands its result to every VU. Two module instances
// loaded apart (an upload VU and the settle VU) must name the same files from setup's data.
const project = (body) => (url) => ({ status: 200, json: () => body(url) });
globalThis.__GET = project(() => ({ items: [], versions: [] }));
const uploadVu = await load("t05-ingestion.js", ENV);
await new Promise((r) => setTimeout(r, 5));
const settleVu = await load("t05-ingestion.js", ENV);
const data = uploadVu.setup();
const names = (vu) => Array.from({ length: 20 }, (_, i) => vu.nameOf(data.run, i));
assert.deepEqual(names(uploadVu), names(settleVu));
assert.equal(new Set(names(uploadVu)).size, 20);
// ...and it needs a fresh project: no knowledge version (else uploads start no new build), no workflow
globalThis.__GET = project((url) => ({ items: [], versions: url.endsWith("/knowledge") ? [{ status: "READY" }] : [] }));
assert.throws(() => settleVu.setup(), /already has knowledge/);
globalThis.__GET = project((url) => ({ items: url.endsWith("/workflows") ? [{}] : [], versions: [] }));
assert.throws(() => settleVu.setup(), /already has a workflow/);

// KNOWLEDGE gate (2026-11-23 re-run: a real knowledge build of 300 MB had to be cancelled to cap the
// LLM spend): without -e KNOWLEDGE=1, T05 stops once all 20 are PARSED and never calls pipeline/start.
const settled = (run) => (url) => ({
  status: 200,
  json: () =>
    url.endsWith("/knowledge")
      ? { versions: [{ status: "READY" }] }
      : { items: Array.from({ length: 20 }, (_, i) => ({ title: settleVu.nameOf(run, i), state: "PARSED" })) },
});
globalThis.__GET = settled(data.run);
globalThis.__POSTS = [];
assert.equal(settleVu.KNOWLEDGE, false);
settleVu.settle(Date.now(), data.run);
assert.deepEqual(globalThis.__POSTS, []);
const withKnowledge = await load("t05-ingestion.js", { ...ENV, KNOWLEDGE: "1" });
assert.equal(withKnowledge.KNOWLEDGE, true);
withKnowledge.settle(Date.now(), data.run);
assert.ok(globalThis.__POSTS.some((u) => u.endsWith("/pipeline/start")));
delete globalThis.__POSTS;
delete globalThis.__GET;
console.log("init_check: OK t05 starts the knowledge build only with KNOWLEDGE=1");
console.log("init_check: OK t05 names come from setup(); setup refuses a project with knowledge or a workflow");

const t03 = await load("t03-t04-parallel-builds.js", ENV);
// #1020 fields: gate time per build attempt and each sandbox run, from the timeline's `stages`
const { readFileSync } = await import("node:fs");
const recorded = JSON.parse(readFileSync(new URL("t03_builds.json", import.meta.url), "utf-8"));
const one = recorded.timeline.sub_skills[0].stages;
assert.deepEqual(t03.stageTimes(one, 0), { gates: [40], sandbox: [120] });
const t0 = Date.parse(one[0].started_at);
const retried = [
  ...one,
  { stage: "ast_gate", cycle: 0, attempt: 1, started_at: new Date(t0 + 200_000).toISOString(), finished_at: new Date(t0 + 230_000).toISOString(), status: "OK" },
  { stage: "static_gate", cycle: 0, attempt: 1, started_at: new Date(t0 + 230_000).toISOString(), finished_at: null, status: "RUNNING" },
];
assert.deepEqual(t03.stageTimes(retried, t0 + 250_000), { gates: [40, 50], sandbox: [120] }); // open stage counts to now
assert.deepEqual(t03.stageTimes(undefined, 0), { gates: [], sandbox: [] });
assert.ok(recorded.polls[0].sub_skills.some((r) => r.stage === "queued"));
console.log("init_check: OK t03 stageTimes (#1020 stages) and the recorded queued poll");
assert.deepEqual(t03.options.thresholds.build_gates_s, ["max<300"]);
assert.deepEqual(t03.options.thresholds.build_sandbox_promptfoo_s, ["max<600"]);
assert.deepEqual(t03.options.thresholds.builds_running_max, ["value<=4"]);
assert.deepEqual(t03.options.thresholds.build_queued_then_ran, ["rate==1"]);
assert.deepEqual(t03.options.thresholds.build_not_failed, ["rate==1"]);
console.log("init_check: OK t03-t04-parallel-builds.js", JSON.stringify(t03.options.thresholds));

// #138 update 2026-11-18: the runner's loop limits and the ADR 0023 case limit
const { TARGETS, caseLimitSeconds } = await import(new URL("../lib/targets.js", here).href);
assert.deepEqual(
  [TARGETS.runner.maxCorrections, TARGETS.runner.maxIterationsMin, TARGETS.runner.maxIterationsMax],
  [2, 1, 10],
);
assert.equal(caseLimitSeconds(3, "5000ms timeout per validation cycle"), 60); // floor 60 s
assert.equal(caseLimitSeconds(10, "20s"), 400); // over the 300 s policy
assert.equal(caseLimitSeconds(3, "soon"), null);
console.log("init_check: OK runner bounds and caseLimitSeconds");

for (const BASE_URL of ["https://bam-prod.example.com", "https://PROD.example.com"]) {
  await assert.rejects(load("t01-interactive.js", { ...ENV, BASE_URL }), /looks like production/);
}
await assert.rejects(load("t02-grid.js", { ...ENV, BASE_URL: "" }), /BASE_URL is required/);
await assert.rejects(load("t01-interactive.js", { ...ENV, TOKEN: "" }), /Set TOKEN/);
console.log("init_check: OK guard refuses prod-looking BASE_URL, missing BASE_URL, missing auth");
