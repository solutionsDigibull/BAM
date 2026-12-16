import { expect, test } from "@playwright/test";

import { guard, keycloakLogin, USERS } from "./stack";

// SF-06: the server-authoritative idle timeout actually ends a session, and the client warns first.
// session_policy.py's defaults(): ADMIN idle = 10 minutes, the shortest of the real portal roles
// (FDE is 30 minutes) — this test deliberately does nothing for that whole window. The warning
// (session-expiry-warning.tsx) is server-driven: WARN_SECONDS=60 before the idle horizon, polled
// every POLL_MS=30s; the poll itself is a GET and is never counted as activity, so it cannot mask
// the real idle expiry it is reporting on. No test-only fast-forward exists for this (confirmed: no
// env/dev override of session_policy.defaults() anywhere in the call chain) — this really does wait
// out the real window rather than simulate it. NOT a flake if this test takes ~10-11 minutes.
test.beforeAll(({ baseURL }) => guard(baseURL));

test("test_sf06_t03 an idle admin session warns, then really ends, after the real 10-minute idle window", async ({
  browser,
}) => {
  test.setTimeout(14 * 60_000);

  const page = await (await browser.newContext()).newPage();
  await keycloakLogin(page, "admin", USERS.adminA);
  await page.waitForURL("**/admin/projects");

  // Deliberately idle: no clicks, no navigation, nothing that counts as human activity. Only the
  // page's own background poll (a GET, not activity) runs while we wait.
  await expect(
    page.getByRole("alertdialog", { name: "Your session is about to end" }),
  ).toBeVisible({ timeout: 11 * 60_000 }); // up to ~9 min idle + the up-to-60s detection window

  // Still idle, deliberately: confirm the warning counts down and the session really ends, not just
  // the warning appearing. No "Continue working" click — that would be human activity and reset it.
  await page.waitForURL(/\/login-admin|\/api\/session\/end/, { timeout: 90_000 });
});
