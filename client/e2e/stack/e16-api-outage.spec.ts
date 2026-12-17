import { expect, test } from "@playwright/test";

import { startService, stopService, waitApiReady } from "./outage";
import { guard, signedIn, USERS } from "./stack";

// E-RB.6 (#1575), API-down half: sbam-api itself is stopped mid-request (not a 500/503 *from*
// sbam-api, but the backend genuinely unreachable at the socket level). Two real, distinct contracts
// cover it, confirmed by running this against the real stack rather than assumed from reading the code:
//
//   1. A fresh navigation while sbam-api is down never reaches the SPA shell at all: Next.js's
//      `serverAdmit` guard (client/src/proxy.ts) fails closed with a fixed plain-text 503 ("Service
//      temporarily unavailable.", Retry-After: 5) *before* any page renders — "never the shell", per
//      its own comment.
//   2. A client-side call made while already inside the app (e.g. a Refine query re-firing) goes
//      through client/src/app/api/proxy/[...path]/route.ts instead, whose `fetch` catch block answers
//      502 "Bad Gateway" / "API unreachable." problem+json — the one ApiErrorState's default branch
//      (ErrorPanel, role=alert) renders (.claude/rules/frontend.md: "every screen has ... error
//      (problem+json detail)").
//
// Split from the DB/Temporal half (e17-dependency-outage.spec.ts) per the issue's own sizing note:
// this is the fast, cheap-setup half (sign-in only, no project/pipeline state needed) and stays its
// own PR so neither half grows past the repo's ~400-line PR convention.
test.beforeAll(({ baseURL }) => guard(baseURL));

test.afterEach(async () => {
  // Safety net: if an assertion throws between `stopService` and the test's own restart, sbam-api
  // must not stay down for the rest of the shared stack. `docker start` on an already-running
  // container is a no-op, so this is safe to call unconditionally.
  startService("sbam-api");
  await waitApiReady();
});

test("test_fail_t01_api_dependency_outage_shows_error_state", async ({ browser }) => {
  test.setTimeout(3 * 60_000);
  const admin = await signedIn(browser, "admin", USERS.adminA);
  stopService("sbam-api");

  // 1. Fresh navigation: fails closed, never a blank page or an unhandled exception.
  const response = await admin.goto("/admin/projects");
  expect(response?.status()).toBe(503);
  expect(response?.headers()["content-type"]).toContain("text/plain");
  expect(response?.headers()["retry-after"]).toBeTruthy();
  const text = await admin.locator("body").innerText();
  expect(text).toContain("Service temporarily unavailable.");
  // No HTML shell, no stack trace, no leaked internals in the one line sent.
  expect(text).not.toMatch(
    /Unhandled Runtime Error|at Object\.<anonymous>|node_modules\/|Traceback/,
  );

  // 2. A client-side call made as if already inside the app: a real problem+json ApiErrorState
  // (role=alert ErrorPanel) would render from.
  const api = await admin.request.get("/api/proxy/api/v1/projects");
  expect(api.status()).toBe(502);
  const problem = await api.json();
  expect(problem.title).toBe("Bad Gateway");
  expect(problem.detail).toContain("API unreachable");
});

test("test_fail_t02_recovers_cleanly_after_restart", async ({ browser }) => {
  test.setTimeout(3 * 60_000);
  const admin = await signedIn(browser, "admin", USERS.adminA);
  stopService("sbam-api");
  const failed = await admin.goto("/admin/projects");
  expect(failed?.status()).toBe(503);

  startService("sbam-api");
  await waitApiReady();

  // Retrying the exact interrupted action (a GET, so there was nothing to leave half-written)
  // through the real screen: the fail-closed response is gone and the live screen comes back.
  const recovered = await admin.goto("/admin/projects");
  expect(recovered?.status()).toBe(200);
  await expect(admin.getByRole("button", { name: "New project" })).toBeVisible();
});
