import { randomBytes } from "node:crypto";

import { expect, test } from "@playwright/test";

import { startService, stopService, waitApiReady } from "./outage";
import {
  api,
  archive,
  guard,
  newProject,
  settled,
  signedIn,
  uploadDocuments,
  USERS,
} from "./stack";

// E-RB.6 (#1575), DB/Temporal-down half: sbam-api itself stays up; one of its own dependencies goes
// down mid-request. Split from the sbam-api half (e16-api-outage.spec.ts) per the issue's own sizing
// note and the repo's ~400-line PR convention.
//
// Postgres down: a fresh navigation fails exactly the same way as sbam-api being down (admit()'s own
// `GET /api/v1/me` also needs the database, so it answers the same "unavailable" the middleware
// fails closed on — see e16's comment). The half that differs is a client-side call already inside
// the app: sbam-api is reachable, but its own DB call raises an *unmapped* DBAPIError (a genuine
// connection failure, not one of the known SQLSTATE timeouts in server/api/sbam_api/core/errors.py),
// so CorrelationIdMiddleware turns it into a generic 500 with a fixed, safe detail — never the SQL
// error, the connection string or a stack trace (server/api/sbam_api/core/errors.py: INTERNAL_ERROR).
//
// Temporal down: proven on "start processing" (the project's very first Temporal-touching command,
// E15.1-T04, same call client/e2e/stack/stack.ts's `startProcessing` makes), through the proxy/data
// layer rather than the Standardize screen's own click-through: that screen's `useAction` hook logs a
// failed command to the console and shows nothing to the user (client/src/workbench/lib/data.ts) — a
// separate, real gap, filed as #1585 rather than fixed here (out of scope for a test-coverage story).
// This also sidesteps a SOW-generation wait entirely, unlike going through an already-approvable SOW
// (ApproveDialog, which does render ORCHESTRATOR_UNAVAILABLE correctly): confirmed against the real
// stack that this repo's `build_knowledge` activity is currently failing stack-wide for every project
// (every session's, not just this test's) — a separate, pre-existing defect, filed as #1588 — so any
// scenario needing a knowledge build to finish cannot be relied on to pass right now regardless of
// this issue's own changes.
test.beforeAll(({ baseURL }) => guard(baseURL));

test.afterEach(async () => {
  // Safety net, same reasoning as e16: an assertion that throws mid-test must never leave a shared
  // dependency down for the rest of the stack.
  startService("postgres");
  startService("temporal");
  await waitApiReady();
});

test("test_fail_t03_db_dependency_outage_shows_safe_error_state", async ({ browser }) => {
  test.setTimeout(3 * 60_000);
  const admin = await signedIn(browser, "admin", USERS.adminA);
  stopService("postgres");

  // Fresh navigation: the same universal fail-closed 503 as sbam-api being down (admit() needs the
  // database too), never a blank page or a raw DB error.
  const response = await admin.goto("/admin/projects");
  expect(response?.status()).toBe(503);
  expect(await admin.locator("body").innerText()).toContain("Service temporarily unavailable.");

  // A client-side call made as if already inside the app: sbam-api answers (it is up), but its own
  // DB call fails. The safe generic 500 ApiErrorState's default ErrorPanel would render — and
  // specifically NOT the database's own error text.
  const res = await admin.request.get("/api/proxy/api/v1/projects");
  expect(res.status()).toBe(500);
  const problem = await res.json();
  expect(problem.title).toBe("Internal server error");
  expect(problem.detail).toContain("correlation id");
  const leaked = JSON.stringify(problem).match(
    /psycopg|sqlalchemy|OperationalError|Traceback|password=|host=|: *\d+\.\d+\.\d+\.\d+/i,
  );
  expect(leaked, `leaked DB internals: ${leaked?.[0]}`).toBeNull();

  startService("postgres");
  await waitApiReady();
  const recovered = await admin.goto("/admin/projects");
  expect(recovered?.status()).toBe(200);
});

test("test_fail_t04_temporal_dependency_outage_shows_error_state_and_recovers", async ({
  browser,
}) => {
  // Two real logins plus two document-processing round trips (TD §19.3's own margin on a shared,
  // possibly contended stack — see #1177).
  test.setTimeout(6 * 60_000);
  const fde = await signedIn(browser, "fde", USERS.fdeA);
  const admin = await signedIn(browser, "admin", USERS.adminA);
  const project = await newProject(admin, "E-RB.6 Temporal outage", USERS.fdeA);
  try {
    await uploadDocuments(fde, project, [
      { name: "e-rb6-temporal.txt", mimeType: "text/plain", buffer: Buffer.from("RFQ notes.\n") },
    ]);
    await settled(fde, project, ["e-rb6-temporal.txt"]);
    const origin = new URL(fde.url()).origin;
    const start = (key: string) =>
      fde.request.post(`${origin}/api/proxy/api/v1/projects/${project}/pipeline/start`, {
        headers: { origin, "Idempotency-Key": key },
        data: {},
      });

    stopService("temporal");
    const failed = await start(randomBytes(16).toString("hex"));
    // The same problem+json ApiErrorState's default ErrorPanel renders from elsewhere in the app
    // (e.g. ApproveDialog's ORCHESTRATOR_UNAVAILABLE mapping) — not a raw 503, not a hang.
    expect(failed.status()).toBe(503);
    const problem = await failed.json();
    // "Start processing" raises the pipeline module's own TemporalUnavailable (ErrorCode
    // TEMPORAL_UNAVAILABLE, server/api/sbam_api/pipeline/service.py) — a second, separate 503 class
    // from ApproveDialog/signal_pipeline's ORCHESTRATOR_UNAVAILABLE (temporal/client.py); same title
    // and detail text, different `code`, each wired to its own screen's error-message table
    // (client/src/app/(fde)/projects/[projectId]/sow/sow-api.ts's REGENERATE_MESSAGES/APPROVE_MESSAGES).
    expect(problem.code).toBe("TEMPORAL_UNAVAILABLE");
    expect(problem.title).toBe("Orchestrator unavailable");
    expect(problem.detail).toContain("nothing was changed");
    // Failures never advance state (docs/design/18-error-handling-matrix.md): still IDLE.
    expect((await api<{ state: string }>(fde, "GET", `/projects/${project}/pipeline`)).state).toBe(
      "IDLE",
    );

    startService("temporal");
    await waitApiReady();

    // Retrying the exact interrupted write (a fresh Idempotency-Key, exactly as a real retry through
    // the UI would send — see client/e2e/stack/stack.ts's own `startProcessing`): starts cleanly, and
    // only once.
    const recovered = await start(randomBytes(16).toString("hex"));
    expect([200, 202]).toContain(recovered.status());
    await expect
      .poll(
        async () =>
          (await api<{ state: string }>(fde, "GET", `/projects/${project}/pipeline`)).state,
      )
      .not.toBe("IDLE");
  } finally {
    await archive(admin, project);
  }
});
