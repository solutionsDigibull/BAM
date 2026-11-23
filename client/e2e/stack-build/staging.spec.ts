import { expect, test, type Page } from "@playwright/test";

import type {
  CommitAccepted,
  CommitStatus,
  RegisteredWorkflow,
  StagingStatus,
} from "../../src/contracts";
import { guard, openWorkbench } from "../stack/stack";

import {
  approvedWorkflow,
  call,
  done,
  frozenWorkflow,
  idem,
  NEEDS,
  ok,
  requires,
  wfPath,
} from "./build";
import type { Seed } from "./build";

// ADR 0032 scenarios (#136 update 2026-11-18): Commit, the Staging toggle flips, the certified UI bundle
// shows, the FDE runs the workflow in Staging, SRIM's production key cannot see the Staging entry, the
// Staging container runs the certified digest, FDE mode shows no workflow UI. One committed workflow
// serves all of them (a commit freezes and registers, so it is done once, in the first test).
test.describe.configure({ mode: "serial" });
test.beforeAll(({ baseURL }) => {
  if (!process.env.E2E_BUILD_STACK) return; // every test skips, naming it
  guard(baseURL);
});

let seed: Seed | undefined;
const frame = (page: Page) => page.frameLocator('iframe[title="Workflow UI (Staging)"]');
const digest = (d: string) => d.replace(/^sha256:/, "");

test.afterAll(async () => {
  if (seed) await done(seed);
});

test("E15.2 ADR0032 Commit freezes, registers a Staging-only entry and starts the container", async ({
  browser,
}) => {
  requires(NEEDS.sandbox);
  test.setTimeout(180 * 60_000);
  seed = await approvedWorkflow(browser, "ADR0032 staging");
  await frozenWorkflow(seed);
  const status = await call<CommitStatus>(seed.fde, "GET", `${wfPath(seed)}/commit`);
  expect(status.body.ready, JSON.stringify(status.body.blockers)).toBe(true);
  const accepted = await ok<CommitAccepted>(seed.fde, "POST", `${wfPath(seed)}/commit`, undefined, {
    "Idempotency-Key": idem(),
    "If-Match": status.headers["etag"] ?? "",
  });
  expect(accepted.manifest_hash).toBe(status.body.manifest_hash);
  await expect
    .poll(async () => (await ok<CommitStatus>(seed!.fde, "GET", `${wfPath(seed!)}/commit`)).state, {
      timeout: 20 * 60_000,
      intervals: [5_000, 10_000],
    })
    .toBe("COMMITTED");
  await expect
    .poll(
      async () => (await ok<StagingStatus>(seed!.fde, "GET", `${wfPath(seed!)}/staging`)).state,
      {
        timeout: 10 * 60_000,
        intervals: [5_000, 10_000],
      },
    )
    .toBe("RUNNING");
});

test("E15.2 ADR0032 the Staging container runs the same certified digest; production lookup is 404", async () => {
  requires(NEEDS.sandbox);
  test.skip(!seed, "needs the Commit scenario before it");
  const s = seed!;
  const reg = await ok<RegisteredWorkflow>(s.fde, "GET", `${wfPath(s)}/registration?kind=staging`);
  expect(reg.kind).toBe("staging");
  const staging = await ok<StagingStatus>(s.fde, "GET", `${wfPath(s)}/staging`);
  expect(digest(staging.current!.image_digest), "no rebuild: the certified digest").toBe(
    digest(reg.image_digest),
  );
  const production = await call(s.fde, "GET", `${wfPath(s)}/registration?kind=production`);
  expect(production.status, "a Staging-only workflow has no production entry").toBe(404);
});

test("E15.2 ADR0032 the Staging toggle flips, the generated UI shows and the FDE runs it; FDE mode shows no workflow UI", async () => {
  requires(NEEDS.sandbox);
  test.skip(!seed, "needs the Commit scenario before it");
  const s = seed!;
  await openWorkbench(s.fde, s.project);
  await expect(s.fde.locator(".bam-wb")).toHaveAttribute("data-env", "Staging", {
    timeout: 60_000,
  });
  await expect(s.fde.locator("iframe")).toHaveCount(1);
  const ui = frame(s.fde);
  await expect(ui.locator("body")).not.toBeEmpty({ timeout: 60_000 });
  // the FDE runs the workflow end to end: the first step's primary control starts it and a result shows
  await ui
    .getByRole("button", { name: /run|start|submit/i })
    .first()
    .click();
  await expect(ui.getByText(/done|complete|passed|result/i).first()).toBeVisible({
    timeout: 5 * 60_000,
  });

  await s.fde.locator("label.eg-fde").click();
  await expect(s.fde.locator(".bam-wb")).toHaveAttribute("data-env", "FDE");
  await expect(s.fde.locator("iframe"), "FDE mode builds only").toHaveCount(0);
});

test("E15.2 ADR0032 SRIM's production key cannot see the Staging entry", async () => {
  requires(NEEDS.srim);
  test.skip(!seed, "needs the Commit scenario before it");
  const s = seed!;
  const reg = await ok<RegisteredWorkflow>(s.fde, "GET", `${wfPath(s)}/registration?kind=staging`);
  const res = await s.fde.request.post(`${process.env.E2E_BIFROST_URL}/mcp`, {
    headers: { Authorization: `Bearer ${process.env.E2E_SRIM_VIRTUAL_KEY}` },
    data: { jsonrpc: "2.0", id: 1, method: "tools/list" },
  });
  expect(res.status()).toBe(200);
  const listed = JSON.stringify(await res.json());
  for (const t of reg.tools) expect(listed, `${t.name} is hidden from SRIM`).not.toContain(t.name);
});
