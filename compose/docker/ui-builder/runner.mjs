// sbam-ui-builder job runner: compiles one Workflow UI bundle (React + Vite + TypeScript) with no network.
//
// The container has no network, a read-only root, a tmpfs scratch directory and no capabilities. The
// worker hands it work through a shared directory (`/jobs`) and nothing else, the same protocol as the
// sbam-toolchain container:
//
//   /jobs/<id>/request.json   {"tool": "vite-build"}
//   /jobs/<id>/files/<name>   the bundle's source files (the certified, drift-checked bundle)
//   /jobs/<id>/READY          written last: the job may be taken
//   /jobs/<id>/out/<name>     the compiled files (`dist/` flattened to its root), written before DONE
//   /jobs/<id>/result.json    {"ok", "error", "log", "files"}, then DONE
//
// The template's pinned packages are installed in the image (`/opt/ui/node_modules`), so a build needs
// nothing from outside; the bundle's own package.json is never installed from. Only a fixed command
// table runs (tsc, then vite build), each with a minimal environment and a timeout. No install hook
// runs: the packages were installed with --ignore-scripts at image build time.
import fs from "node:fs";
import path from "node:path";
import { spawnSync } from "node:child_process";

const JOBS = process.env.UI_BUILD_JOBS || "/jobs";
const SCRATCH = process.env.UI_BUILD_SCRATCH || "/work";
const MODULES = process.env.UI_BUILD_MODULES || "/opt/ui/node_modules";
const TIMEOUT_MS = Number(process.env.UI_BUILD_TIMEOUT || 240) * 1000;
const POLL_MS = Number(process.env.UI_BUILD_POLL_MS || 250);
const HEARTBEAT = process.env.UI_BUILD_HEARTBEAT || "/tmp/heartbeat";
const MAX_FILES = 500;
const MAX_IN_BYTES = 20 * 1024 * 1024;
const MAX_OUT_FILES = 500;
const MAX_OUT_BYTES = 40 * 1024 * 1024;
const MAX_LOG = 4000;
const NAME = /^[A-Za-z0-9_][A-Za-z0-9_./@-]{0,200}$/;

class Refused extends Error {}

function safeName(name) {
  const parts = name.split("/");
  if (!NAME.test(name) || name.startsWith("/") || parts.some((p) => p === "" || p === "." || p === "..")) {
    throw new Refused("a file name is not allowed");
  }
  return name;
}

function listFiles(root) {
  const found = [];
  const walk = (dir) => {
    for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
      const full = path.join(dir, entry.name);
      if (entry.isSymbolicLink()) continue; // a link is never followed or copied
      if (entry.isDirectory()) walk(full);
      else if (entry.isFile()) found.push(path.relative(root, full).split(path.sep).join("/"));
    }
  };
  walk(root);
  return found.sort();
}

function tail(text) {
  const s = String(text || "");
  return s.length > MAX_LOG ? s.slice(-MAX_LOG) : s;
}

// A fixed argv per step: the request names a tool, never a command line.
const STEPS = [
  ["tsc", [path.join(MODULES, "typescript", "bin", "tsc"), "-b"]],
  ["vite build", [path.join(MODULES, "vite", "bin", "vite.js"), "build"]],
];

export function runJob(job, scratch = SCRATCH, timeoutMs = TIMEOUT_MS) {
  let names;
  try {
    const request = JSON.parse(fs.readFileSync(path.join(job, "request.json"), "utf8"));
    if (request.tool !== "vite-build") throw new Refused("unknown tool");
    names = listFiles(path.join(job, "files"));
    if (names.length === 0 || names.length > MAX_FILES) throw new Refused("no files, or too many");
    names.forEach(safeName);
    const total = names.reduce((n, f) => n + fs.statSync(path.join(job, "files", f)).size, 0);
    if (total > MAX_IN_BYTES) throw new Refused("the files are too large");
    for (const required of ["package.json", "index.html", "vite.config.ts"]) {
      if (!names.includes(required)) throw new Refused(`${required} is missing`);
    }
  } catch (err) {
    const why = err instanceof Refused ? err.message : "unreadable job";
    return { ok: false, error: `refused: ${why}`, log: "", files: [] };
  }
  const work = fs.mkdtempSync(path.join(scratch, "build-"));
  const app = path.join(work, "app");
  try {
    for (const name of names) {
      const target = path.join(app, name);
      fs.mkdirSync(path.dirname(target), { recursive: true });
      fs.copyFileSync(path.join(job, "files", name), target);
    }
    // A real node_modules whose entries link to the image's packages: Vite writes its temp files and cache
    // inside node_modules, and the image's own copy is read-only.
    const modules = path.join(app, "node_modules");
    fs.mkdirSync(modules);
    for (const entry of fs.readdirSync(MODULES)) fs.symlinkSync(path.join(MODULES, entry), path.join(modules, entry));
    const env = { PATH: process.env.PATH || "/usr/local/bin:/usr/bin:/bin", HOME: work, NODE_ENV: "production" };
    let log = "";
    for (const [label, argv] of STEPS) {
      const done = spawnSync(process.execPath, argv, { cwd: app, env, encoding: "utf8", timeout: timeoutMs });
      log += `== ${label}\n${tail(done.stdout)}${tail(done.stderr)}\n`;
      if (done.error && done.error.code === "ETIMEDOUT") return { ok: false, error: `${label}: timeout`, log: tail(log), files: [] };
      if (done.status !== 0) return { ok: false, error: `${label} failed`, log: tail(log), files: [] };
    }
    const dist = path.join(app, "dist");
    if (!fs.existsSync(dist)) return { ok: false, error: "the build wrote no dist directory", log: tail(log), files: [] };
    const out = listFiles(dist);
    if (out.length === 0 || out.length > MAX_OUT_FILES) return { ok: false, error: "the build output is empty or too large", log: tail(log), files: [] };
    out.forEach(safeName);
    const bytes = out.reduce((n, f) => n + fs.statSync(path.join(dist, f)).size, 0);
    if (bytes > MAX_OUT_BYTES) return { ok: false, error: "the build output is too large", log: tail(log), files: [] };
    fs.rmSync(path.join(job, "out"), { recursive: true, force: true });
    for (const name of out) {
      const target = path.join(job, "out", name);
      fs.mkdirSync(path.dirname(target), { recursive: true });
      fs.copyFileSync(path.join(dist, name), target);
    }
    return { ok: true, error: null, log: tail(log), files: out };
  } catch (err) {
    return { ok: false, error: `could not build: ${err && err.code ? err.code : "error"}`, log: "", files: [] };
  } finally {
    fs.rmSync(work, { recursive: true, force: true });
  }
}

export function finish(job, result) {
  const tmp = path.join(job, "result.json.tmp");
  fs.writeFileSync(tmp, JSON.stringify(result));
  fs.renameSync(tmp, path.join(job, "result.json")); // the result is whole before DONE exists
  fs.closeSync(fs.openSync(path.join(job, "DONE"), "w"));
}

export function pending(jobs) {
  return fs
    .readdirSync(jobs, { withFileTypes: true })
    .filter((e) => e.isDirectory())
    .map((e) => path.join(jobs, e.name))
    .filter((j) => fs.existsSync(path.join(j, "READY")) && !fs.existsSync(path.join(j, "DONE")))
    .sort();
}

export async function serve(jobs = JOBS, once = false) {
  for (;;) {
    fs.closeSync(fs.openSync(HEARTBEAT, "w")); // the container health check reads its age
    try {
      for (const job of pending(jobs)) finish(job, runJob(job));
    } catch {
      // a job directory removed mid-scan (the worker gave up): the next pass is fine
    }
    if (once) return;
    await new Promise((resolve) => setTimeout(resolve, POLL_MS));
  }
}

if (process.argv[1] && path.resolve(process.argv[1]) === path.resolve(new URL(import.meta.url).pathname)) {
  await serve();
}
