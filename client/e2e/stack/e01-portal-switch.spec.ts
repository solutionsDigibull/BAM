import { expect, test, type Frame, type Page } from "@playwright/test";

import { api, guard, keycloakLogin, USERS } from "./stack";

// SF-06 / #927: a dual-role (FDE + Admin) user switches portals without ever being shown a fresh
// Keycloak login form. actions.ts::switchPortal calls signIn() WITHOUT prompt:"login" (unlike the
// explicit sign-in card, which always forces one, #1471) -- it relies entirely on the existing
// Keycloak SSO session to go through silently.
test.beforeAll(({ baseURL }) => guard(baseURL));

// The real Keycloak login form's submit endpoint. A silent SSO redirect through /auth never visits
// this URL; only a rendered, user-filled login form does.
const LOGIN_FORM = /\/realms\/bullm\/login-actions\//;

/** Opens the account menu, clicks the portal-switch menuitem, and returns every URL the main frame
 * navigated to in between -- so the caller can prove no Keycloak login form was shown. */
async function switchTo(page: Page, label: RegExp): Promise<string[]> {
  const seen: string[] = [];
  const onNav = (frame: Frame) => {
    if (frame === page.mainFrame()) seen.push(frame.url());
  };
  page.on("framenavigated", onNav);
  try {
    await page.getByRole("button", { name: "Account menu" }).click();
    await page.getByRole("menuitem", { name: label }).click();
  } finally {
    page.off("framenavigated", onNav);
  }
  return seen;
}

test("test_sf06_t01 a dual-role user's portal switch never shows a Keycloak login page", async ({
  browser,
}) => {
  const page = await (await browser.newContext()).newPage();
  await keycloakLogin(page, "fde", USERS.fdeA);
  await page.waitForURL("**/projects");

  // The bare /projects landing page ((workbench) group) has its own simple header with no "Account
  // menu" dropdown -- that only renders inside portal-shell.tsx, which wraps (fde)/projects/[id]/knowledge
  // and (admin)/**, never the landing page itself (confirmed against the live rendered DOM). Move onto
  // a real (fde)-grouped page first so the account menu this test needs is actually on the page.
  const { items } = await api<{ items: { id: string }[] }>(page, "GET", "/projects?limit=1");
  const project = items[0];
  expect(project, "fdeA needs at least one assigned project for this test").toBeDefined();
  await page.goto(`/projects/${project!.id}/knowledge`);

  const toAdmin = await switchTo(page, /Admin portal/);
  await page.waitForURL("**/admin/projects");
  expect(
    toAdmin.some((u) => LOGIN_FORM.test(u)),
    `navigation chain switching to admin showed a login form: ${toAdmin.join(" -> ")}`,
  ).toBe(false);

  const toFde = await switchTo(page, /FDE portal/);
  await page.waitForURL("**/projects");
  expect(
    toFde.some((u) => LOGIN_FORM.test(u)),
    `navigation chain switching back to fde showed a login form: ${toFde.join(" -> ")}`,
  ).toBe(false);
});
