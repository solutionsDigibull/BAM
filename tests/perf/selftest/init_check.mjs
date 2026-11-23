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
export default { get: fn, post: fn, patch: fn, batch: () => [], CookieJar: class {},
  expectedStatuses: (...s) => s, randomBytes: () => new ArrayBuffer(8), sha256: () => "", hexEncode: () => "", b64encode: () => "",
  test: { abort() {} }, vu: {}, scenario: {} };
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

const t03 = await load("t03-t04-parallel-builds.js", ENV);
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
