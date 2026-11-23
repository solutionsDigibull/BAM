import { randomBytes } from "node:crypto";
import { execFileSync } from "node:child_process";
import { readFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

import { expect, test, type Browser, type Page } from "@playwright/test";

import type {
  BuildsResponse,
  GateName,
  SowOverview,
  SowVersionDetail,
  WorkbenchSubSkill,
  WorkbenchTree,
  WorkflowSummary,
} from "../../src/contracts";
import { archive, knowledgeReady, newProject, signedIn, USERS } from "../stack/stack";

// E15.2: helpers for the build-side scenarios E11-E20 and the Staging scenarios (ADR 0032). They run on
// a real stack like E01-E10 (see ../stack/stack.ts), in the "stack-build" project only, because they
// need what CI's mock stack cannot give: a model that can write an ISATVON breakdown and code
// (recorded fixtures or a real profile), and for E19/E20/T07 a certifying CubeSandbox host.
//
// Prerequisites, each named in the skip message of every test that needs it:
//   E2E_BUILD_STACK=1            the stack answers sbam-isatvon / sbam-codegen / sbam-testgen (not CI's mock)
//   E2E_CERTIFYING_SANDBOX=1     SANDBOX_MODE=CUBESANDBOX on a healthy KVM host (never LOCAL_DOCKER_NONCERT)
//   E2E_FAULT_URL                the fault arming endpoint (see armFault)
//   E2E_SANDBOX_STOP_CMD / E2E_SANDBOX_START_CMD   commands (no shell) that stop and start the host API
//   E2E_BIFROST_URL, E2E_SRIM_VIRTUAL_KEY          to read the registry as SRIM's production key does

export const NEEDS = {
  build: ["E2E_BUILD_STACK"],
  sandbox: ["E2E_BUILD_STACK", "E2E_CERTIFYING_SANDBOX"],
  faults: ["E2E_BUILD_STACK", "E2E_FAULT_URL"],
  hostCtl: [
    "E2E_BUILD_STACK",
    "E2E_CERTIFYING_SANDBOX",
    "E2E_SANDBOX_STOP_CMD",
    "E2E_SANDBOX_START_CMD",
  ],
  srim: ["E2E_BUILD_STACK", "E2E_CERTIFYING_SANDBOX", "E2E_BIFROST_URL", "E2E_SRIM_VIRTUAL_KEY"],
} as const;

/** The variables of `names` that are not set. */
export const missing = (names: readonly string[]): string[] => names.filter((n) => !process.env[n]);

/** Skips the running test, naming exactly what is missing, unless every variable is set. */
export function requires(names: readonly string[]): void {
  const gone = missing(names);
  test.skip(gone.length > 0, `needs ${gone.join(", ")}`);
}

export const idem = () => randomBytes(16).toString("hex");

/** A call through the proxy that never throws: the status, the JSON body and the headers. */
export async function call<T = unknown>(
  page: Page,
  method: string,
  path: string,
  body?: unknown,
  headers: Record<string, string> = {},
): Promise<{ status: number; body: T; headers: Record<string, string> }> {
  const origin = new URL(page.url()).origin;
  const res = await page.request.fetch(`${origin}/api/proxy/api/v1${path}`, {
    method,
    maxRedirects: 0,
    headers: {
      origin,
      ...(body === undefined ? {} : { "content-type": "application/json" }),
      ...headers,
    },
    data: body === undefined ? undefined : JSON.stringify(body),
  });
  const text = await res.text();
  let parsed: unknown;
  try {
    parsed = text ? JSON.parse(text) : undefined;
  } catch {
    parsed = text;
  }
  return { status: res.status(), body: parsed as T, headers: res.headers() };
}

/** `call` that expects one of `accepted` (default 200/201/202/204) and returns the body. */
export async function ok<T = unknown>(
  page: Page,
  method: string,
  path: string,
  body?: unknown,
  headers: Record<string, string> = {},
  accepted: number[] = [200, 201, 202, 204],
): Promise<T> {
  const r = await call<T>(page, method, path, body, headers);
  expect(accepted, `${method} ${path} -> ${r.status} ${JSON.stringify(r.body)}`).toContain(
    r.status,
  );
  return r.body;
}

export type Seed = { admin: Page; fde: Page; project: string; workflow: string };

/** A project whose SOW is approved and whose Workflow is in ISATVON_REVIEW: the "approved-SOW
 * baseline" of E15.2. The caller archives the project with `done` in its `finally`. */
export async function approvedWorkflow(browser: Browser, title: string): Promise<Seed> {
  const fde = await signedIn(browser, "fde", USERS.fdeA);
  const admin = await signedIn(browser, "admin", USERS.adminA);
  const project = await newProject(admin, title, USERS.fdeA);
  await knowledgeReady(fde, project);
  let sow: SowOverview | undefined;
  await expect
    .poll(
      async () => {
        sow = await ok<SowOverview>(fde, "GET", `/projects/${project}/sow`);
        return sow.current?.status ?? "NONE";
      },
      { timeout: 10 * 60_000, intervals: [5_000, 10_000] },
    )
    .toMatch(/^(GENERATED|IN_REVIEW)$/);
  const version = sow!.current!.version;
  const detail = await ok<SowVersionDetail>(
    fde,
    "GET",
    `/projects/${project}/sow/versions/${version}`,
  );
  await ok(fde, "POST", `/projects/${project}/sow/versions/${version}/approve`, {
    sha256: detail.sha256,
  });
  let workflow = "";
  await expect
    .poll(
      async () => {
        const list = await ok<{ items: WorkflowSummary[] }>(
          fde,
          "GET",
          `/projects/${project}/workflows`,
        );
        workflow = list.items[0]?.id ?? "";
        return list.items[0]?.state ?? "NONE";
      },
      { timeout: 15 * 60_000, intervals: [5_000, 10_000] },
    )
    .toBe("ISATVON_REVIEW");
  return { admin, fde, project, workflow };
}

export const wfPath = (s: Pick<Seed, "project" | "workflow">) =>
  `/projects/${s.project}/workflows/${s.workflow}`;

export const done = (s: Seed) => archive(s.admin, s.project);

/** The Workflow's Macro Skill / Sub-Skill tree, and its Sub-Skill rows flattened. */
export const tree = (s: Seed) => ok<WorkbenchTree>(s.fde, "GET", `${wfPath(s)}/macro-skills`);
export const subSkills = (t: WorkbenchTree): WorkbenchSubSkill[] =>
  t.macros.flatMap((m) => m.sub_skills);

/** Starts the build the way the workbench's Generate button does. */
export async function generate(s: Seed): Promise<void> {
  await ok(s.fde, "POST", `${wfPath(s)}/generate`, {}, { "Idempotency-Key": idem() });
}

const ACTIVE = new Set(["BUILDING", "CORRECTING", "TESTING"]);

/** Polls the builds until no Sub-Skill is being built, corrected or tested. */
export async function settledBuilds(s: Seed, timeout = 45 * 60_000): Promise<BuildsResponse> {
  let last: BuildsResponse | undefined;
  await expect
    .poll(
      async () => {
        last = await ok<BuildsResponse>(s.fde, "GET", `${wfPath(s)}/builds`);
        return last.sub_skills.filter((r) => ACTIVE.has(r.state)).length;
      },
      { timeout, intervals: [10_000, 20_000] },
    )
    .toBe(0);
  return last!;
}

export type Fault = { id: string; gate: GateName; edit: string };
const HERE = path.dirname(fileURLToPath(import.meta.url));
/** Known-bad edits (syntax, skeleton edit, forbidden import, MyPy, check imports action, manual
 * loop, missing handoff append), versioned in e2e/fixtures/faults. */
export const FAULTS: Fault[] = JSON.parse(
  readFileSync(path.join(HERE, "../fixtures/faults/faults.json"), "utf-8"),
) as Fault[];

/** Arms a fault for the next `times` codegen answers: `PUT E2E_FAULT_URL` with
 * `{alias: "sbam-codegen", scenario: "fault:<id>:<times>"}`; `times` 0 disarms it. The scenario is
 * a fixed bad answer, never a model's luck, so the correction path is deterministic. */
export async function armFault(page: Page, id: string, times: number): Promise<void> {
  const res = await page.request.put(process.env.E2E_FAULT_URL!, {
    data: { alias: "sbam-codegen", scenario: times > 0 ? `fault:${id}:${times}` : "ok" },
  });
  expect(res.status(), `arm ${id}: ${await res.text()}`).toBe(200);
}

/** Runs an operator command (no shell), such as stopping or starting the sandbox host API. */
export function operator(cmdVar: "E2E_SANDBOX_STOP_CMD" | "E2E_SANDBOX_START_CMD"): void {
  const [bin, ...args] = process.env[cmdVar]!.split(/\s+/);
  execFileSync(bin!, args, { stdio: "inherit", timeout: 120_000 });
}

/** Builds, tests, certifies and freezes the seeded Workflow (needs the certifying sandbox host).
 * Returns it in the FROZEN state, version 1.0.0. */
export async function frozenWorkflow(s: Seed): Promise<WorkflowSummary> {
  await generate(s);
  await settledBuilds(s);
  let wf: WorkflowSummary | undefined;
  await expect
    .poll(
      async () => {
        const list = await ok<{ items: WorkflowSummary[] }>(
          s.fde,
          "GET",
          `/projects/${s.project}/workflows`,
        );
        wf = list.items.find((w) => w.id === s.workflow);
        return wf?.state ?? "NONE";
      },
      { timeout: 45 * 60_000, intervals: [10_000, 20_000] },
    )
    .toBe("FROZEN");
  expect(wf!.version).toBe("1.0.0");
  return wf!;
}
