import { test } from "@playwright/test";

import { api, guard, keycloakLogin, newProject, USERS } from "./stack";

// SCRATCH: SF-06 prerequisite. e01-portal-switch.spec.ts needs fde-a1 to have at least one assigned
// project (it moves from /projects into a real (fde)-grouped page to find the Account menu). Idempotent:
// does nothing if fde-a1 already has one.
test.beforeAll(({ baseURL }) => guard(baseURL));

test("setup: ensure fde-a1 has at least one assigned project (SF-06 portal-switch fixture)", async ({
  browser,
}) => {
  const admin = await (await browser.newContext()).newPage();
  await keycloakLogin(admin, "admin", USERS.adminA);
  await admin.waitForURL("**/admin/projects");

  const fde = await (await browser.newContext()).newPage();
  await keycloakLogin(fde, "fde", USERS.fdeA); // signing in once creates the user row newProject needs
  await fde.waitForURL("**/projects");

  const { items } = await api<{ items: { id: string }[] }>(fde, "GET", "/projects?limit=1");
  if (items.length > 0) {
    console.log("FDE_A1_PROJECT_ALREADY_EXISTS", items[0]!.id);
    return;
  }
  const id = await newProject(admin, "SF-06 portal-switch fixture", USERS.fdeA);
  console.log("FDE_A1_PROJECT_CREATED", id);
});
