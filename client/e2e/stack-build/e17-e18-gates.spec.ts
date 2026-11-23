import { expect, test } from "@playwright/test";

import type { BuildsResponse, GatesResponse } from "../../src/contracts";
import { guard } from "../stack/stack";

import {
  approvedWorkflow,
  armFault,
  call,
  done,
  FAULTS,
  generate,
  idem,
  NEEDS,
  ok,
  requires,
  settledBuilds,
  wfPath,
} from "./build";

test.beforeAll(({ baseURL }) => {
  if (!process.env.E2E_BUILD_STACK) return; // every test skips, naming it
  guard(baseURL);
});

// E17: every fault fixture is caught by its named gate on attempt 1 and triggers a correction.
for (const fault of FAULTS) {
  test(`E15.2-T03 E17 gate failure ${fault.id}: caught by ${fault.gate}, correction triggered`, async ({
    browser,
  }) => {
    requires(NEEDS.faults);
    test.setTimeout(90 * 60_000);
    const s = await approvedWorkflow(browser, `E17 ${fault.id}`);
    try {
      await armFault(s.fde, fault.id, 1);
      await generate(s);
      const builds = await settledBuilds(s);
      const hit = builds.sub_skills.filter((r) => (r.attempt ?? 1) >= 2);
      expect(hit.length, "a correction ran for the faulted Sub-Skill").toBeGreaterThan(0);
      const gates = await ok<GatesResponse>(
        s.fde,
        "GET",
        `${wfPath(s)}/sub-skills/${hit[0]!.sub_skill_id}/gates?attempt=1`,
      );
      const named = gates.gates.find((g) => g.gate === fault.gate);
      expect(named?.status, `${fault.gate} failed on attempt 1`).toBe("FAILED");
      expect((named?.findings ?? []).length, "with a finding").toBeGreaterThan(0);
    } finally {
      await armFault(s.fde, fault.id, 0);
      await done(s);
    }
  });
}

test("E15.2-T04 E18 correction exhaustion: NEEDS_FDE_REVIEW after 2 corrections; the FDE fix + Retry passes", async ({
  browser,
}) => {
  requires(NEEDS.faults);
  test.setTimeout(90 * 60_000);
  const fault = FAULTS.find((f) => f.id === "syntax")!;
  const s = await approvedWorkflow(browser, "E18 exhaustion");
  try {
    // attempt 1 plus two corrections all come back faulty: the budget is spent
    await armFault(s.fde, fault.id, 3);
    await generate(s);
    let builds: BuildsResponse = await settledBuilds(s);
    const stuck = builds.sub_skills.filter((r) => r.state === "NEEDS_FDE_REVIEW");
    expect(stuck.length, "an unfixable fault needs the FDE").toBeGreaterThan(0);
    expect(stuck[0]!.attempt, "after 2 correction attempts").toBe(3);

    // the FDE fixes the cause (the fault is disarmed), then Retry rebuilds only that Sub-Skill
    await armFault(s.fde, fault.id, 0);
    const retry = await call(
      s.fde,
      "POST",
      `${wfPath(s)}/sub-skills/${stuck[0]!.sub_skill_id}/retry`,
      { reason: "FDE fixed the cause" },
      { "Idempotency-Key": idem() },
    );
    expect(retry.status).toBe(202);
    builds = await settledBuilds(s);
    const row = builds.sub_skills.find((r) => r.sub_skill_id === stuck[0]!.sub_skill_id)!;
    expect(row.state, "the retry passes").not.toBe("NEEDS_FDE_REVIEW");
  } finally {
    await armFault(s.fde, fault.id, 0);
    await done(s);
  }
});
