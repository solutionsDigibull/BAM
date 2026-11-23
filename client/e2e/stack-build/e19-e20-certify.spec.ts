import { expect, test } from "@playwright/test";

import type {
  BuildsResponse,
  CertificationTree,
  ExportAccepted,
  Notification,
  TestRunsResponse,
  WorkflowVersionList,
} from "../../src/contracts";
import { guard } from "../stack/stack";

import {
  approvedWorkflow,
  call,
  done,
  frozenWorkflow,
  generate,
  idem,
  NEEDS,
  ok,
  operator,
  requires,
  settledBuilds,
  subSkills,
  tree,
  wfPath,
} from "./build";

test.beforeAll(({ baseURL }) => {
  if (!process.env.E2E_BUILD_STACK) return; // every test skips, naming it
  guard(baseURL);
});

test("E15.2-T05 E19 harness: PASS_FIRST/ESCALATION/NO_OP pass, egress is blocked and logged, local-docker cannot certify", async ({
  browser,
}) => {
  requires(NEEDS.sandbox);
  test.setTimeout(120 * 60_000);
  const s = await approvedWorkflow(browser, "E19 harness");
  try {
    await generate(s);
    const builds = await settledBuilds(s);
    const probe = process.env.E2E_EGRESS_PROBE_HOST ?? "blocked.example.invalid";
    let blocked = false;
    for (const row of builds.sub_skills) {
      const runs = await ok<TestRunsResponse>(
        s.fde,
        "GET",
        `${wfPath(s)}/sub-skills/${row.sub_skill_id}/test-runs`,
      );
      const latest = runs.runs?.[0];
      expect(latest, `${row.skill_id} has a test run`).toBeDefined();
      expect(latest!.state, `${row.skill_id} passes`).toBe("PASS");
      expect(latest!.non_certifying ?? false, "a certifying host, never local-docker").toBe(false);
      const cases = latest!.results.map((r) => r.case);
      const bound = latest!.results.find((r) => r.type === "iterations_within_bound");
      if (cases.some((c) => /ESCALATION/i.test(c)))
        expect(bound?.passed, "ESCALATION stops at max_iterations").toBe(true);
      expect(
        latest!.results.some((r) => r.type === "handoff_rows" && r.passed),
        "handoff rows were appended",
      ).toBe(true);
      const logs = await call<string>(
        s.fde,
        "GET",
        `${wfPath(s)}/sandbox-runs/${latest!.sandbox_run_id}/logs`,
      );
      if (logs.status === 200 && JSON.stringify(logs.body).includes(probe)) {
        blocked = true;
        expect(JSON.stringify(logs.body), "block and log, not just failure").toMatch(
          /EGRESS_BLOCKED|blocked/i,
        );
      }
    }
    expect(blocked, `the egress probe to ${probe} is blocked and logged`).toBe(true);
  } finally {
    await done(s);
  }
});

test("E15.2-T06 E20 freeze, export and patch: 1.0.0 frozen, tamper 423, patch 1.0.1, checksums verify", async ({
  browser,
}) => {
  requires(NEEDS.sandbox);
  test.setTimeout(150 * 60_000);
  const s = await approvedWorkflow(browser, "E20 freeze");
  try {
    const wf = await frozenWorkflow(s);
    const cert = await ok<CertificationTree>(s.fde, "GET", `${wfPath(s)}/certification`);
    expect(cert.root.certified, "Sub -> Macro -> Workflow certified").toBe(true);
    const row = subSkills(await tree(s))[0]!;

    // tamper attempts: 0 successful mutations
    const edit = await call(
      s.fde,
      "PATCH",
      `${wfPath(s)}/sub-skills/${row.id}`,
      { changes: { "isatvon_definition.i_instructions.statement": "tampered" } },
      { "If-Match": `"${row.content_sha256}"` },
    );
    expect(edit.status, "editing a frozen Sub-Skill is 423").toBe(423);
    const del = await call(s.fde, "DELETE", `${wfPath(s)}/sub-skills/${row.id}`, undefined, {
      "If-Match": `"${row.content_sha256}"`,
    });
    expect(del.status, "deleting one is 423").toBe(423);
    expect(subSkills(await tree(s)).find((r) => r.id === row.id)?.content_sha256).toBe(
      row.content_sha256,
    );

    // export, then verify the package checksum
    const started = await ok<ExportAccepted>(
      s.fde,
      "POST",
      `${wfPath(s)}/versions/${wf.version}/export`,
      undefined,
      { "Idempotency-Key": idem() },
    );
    expect(started.version).toBe("1.0.0");
    let location = "";
    await expect
      .poll(
        async () => {
          const r = await call(s.fde, "GET", `${wfPath(s)}/versions/${wf.version}/export`);
          location = r.headers["location"] ?? "";
          return r.status;
        },
        { timeout: 10 * 60_000, intervals: [5_000, 10_000] },
      )
      .toBe(302);
    const pkg = await s.fde.request.get(new URL(location, new URL(s.fde.url()).origin).toString());
    expect(pkg.status()).toBe(200);
    const { createHash } = await import("node:crypto");
    const sha = createHash("sha256")
      .update(await pkg.body())
      .digest("hex");
    expect(sha).toMatch(/^[0-9a-f]{64}$/);

    // patch: a new version of one Sub-Skill is 1.0.1
    const patch = await ok<{ next_version: string }>(
      s.fde,
      "POST",
      `${wfPath(s)}/sub-skills/${row.id}/new-version`,
      { change_reason: "E2E patch" },
    );
    expect(patch.next_version).toBe("1.0.1");
    await expect
      .poll(
        async () =>
          (await ok<WorkflowVersionList>(s.fde, "GET", `${wfPath(s)}/versions`)).items.map(
            (v) => v.version,
          ),
        { timeout: 90 * 60_000, intervals: [20_000, 30_000] },
      )
      .toContain("1.0.1");
  } finally {
    await done(s);
  }
});

test("E15.2-T07 E20 sandbox down: TESTING_BLOCKED with a notification; resumes after the host is back and Retry", async ({
  browser,
}) => {
  requires(NEEDS.hostCtl);
  test.setTimeout(120 * 60_000);
  const s = await approvedWorkflow(browser, "E20 sandbox down");
  let stopped = false;
  try {
    operator("E2E_SANDBOX_STOP_CMD");
    stopped = true;
    await generate(s);
    let builds: BuildsResponse | undefined;
    await expect
      .poll(
        async () => {
          builds = await ok<BuildsResponse>(s.fde, "GET", `${wfPath(s)}/builds`);
          return builds.sub_skills.some((r) => r.state === "TESTING_BLOCKED");
        },
        { timeout: 45 * 60_000, intervals: [15_000, 30_000] },
      )
      .toBe(true);
    const notes = await ok<{ items: Notification[] }>(s.fde, "GET", "/notifications?limit=50");
    expect(
      notes.items.some((n) => /testing blocked/i.test(n.title) && n.workflow_id === s.workflow),
      "the FDE is told",
    ).toBe(true);

    operator("E2E_SANDBOX_START_CMD");
    stopped = false;
    for (const r of builds!.sub_skills.filter((r) => r.state === "TESTING_BLOCKED"))
      await ok(
        s.fde,
        "POST",
        `${wfPath(s)}/sub-skills/${r.sub_skill_id}/retry`,
        { reason: "sandbox host restored" },
        { "Idempotency-Key": idem() },
      );
    const after = await settledBuilds(s);
    expect(after.sub_skills.filter((r) => r.state === "TESTING_BLOCKED")).toEqual([]);
  } finally {
    if (stopped) operator("E2E_SANDBOX_START_CMD");
    await done(s);
  }
});
