import { expect, test } from "@playwright/test";

import { guard, keycloakLogin, USERS } from "./stack";

// E01 (E15.1-T01): Admin and FDE log in through Keycloak; each lands in their own portal, and the
// wrong portal is refused without a session.
test.beforeAll(({ baseURL }) => guard(baseURL));

test("e15_1_t01 admin and FDE land in their own portals; the wrong portal is refused", async ({
  browser,
}) => {
  const admin = await (await browser.newContext()).newPage();
  await keycloakLogin(admin, "admin", USERS.adminA);
  await admin.waitForURL("**/admin/projects");

  const fde = await (await browser.newContext()).newPage();
  await keycloakLogin(fde, "fde", USERS.fdeA);
  await fde.waitForURL("**/projects");
  // an FDE session on an Admin route: the wrong-portal page, never admin data
  const res = await fde.goto("/admin/projects");
  expect(res?.status()).toBe(403);

  // an admin at the FDE login: never an authenticated FDE session. M8 (dde1ab5c, #719) replaced the
  // old flat `error=WrongPortal` refusal with a silent same-origin continuation through the correct
  // (admin) client (`/login/continue?workspace=admin`, no `prompt:"login"`) -- so this no longer
  // asserts that specific redirect shape, which M8 made stale. It asserts the actual security
  // property SF-06 cares about instead: whatever the app does in between, it must never leave this
  // browser with an authenticated FDE session / on the FDE `/projects` landing. (The continuation
  // itself is separately tracked as sometimes slow/incomplete -- docs/security/integration-status.md.)
  const wrong = await (await browser.newContext()).newPage();
  await keycloakLogin(wrong, "fde", USERS.adminA);
  // Generous: the M8 continuation this now runs through is known to be slow (and sometimes never
  // settles at all, tracked separately). Let it run its course either way rather than race it.
  await wrong.waitForLoadState("networkidle", { timeout: 150_000 }).catch(() => {});
  expect(new URL(wrong.url()).pathname).not.toBe("/projects");
  const guardRes = await wrong.request.get(
    `${new URL(wrong.url()).origin}/api/proxy/api/v1/projects?limit=1`,
  );
  expect(
    guardRes.status(),
    "no FDE session must have resulted from admin creds at the FDE login",
  ).not.toBe(200);
});
