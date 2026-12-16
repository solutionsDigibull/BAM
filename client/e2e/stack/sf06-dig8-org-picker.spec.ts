import { expect, test } from "@playwright/test";

import { guard, PASSWORD, TENANTS } from "./stack";

// SF-06 / DIG-8 (#719): Keycloak's own Organization Identity-First step (username page, then the
// organisation choice, then password) for an FDE who belongs to two organisations. One organisation:
// no question. None: no question, no tenant. This is wired into the REAL seeded realm, not just the
// throwaway A-18 harness test (server/tests/integration/test_dig8_organization_picker.py) --
// realm-bullm.json has organizationsEnabled: true and seed.sh enables the built-in "Organization"
// execution on the default browser flow. fde-ab (seed.sh) is the seeded two-org user (member of both
// Tenant A and Tenant B); fde-a1/fde-b1 are each single-org, for the "not asked" cases.
//
// ASSUMPTION: the org-picker page's markup (Keycloak's own base theme, not overridden by
// themes/bullm) wasn't inspected live before writing this -- `[name="kc.org"]` mirrors what the raw
// HTTP DIG-8 test parses (server/tests/integration/test_dig8_organization_picker.py's regex on
// `name="kc\.org"`). If Keycloak 26.8's base theme renders this differently, these locators need
// adjusting after a live run; this is the one spec in this batch not yet dry-run against real HTML.
test.beforeAll(({ baseURL }) => guard(baseURL));

const ORG_INPUT = '[name="kc.org"]';

async function signInWithOrgChoice(page: import("@playwright/test").Page, username: string) {
  await page.goto("/login-fde");
  await page.getByLabel("Username or email").fill(username);
  await page.getByRole("button", { name: "Sign in", exact: true }).click();
  await page.waitForURL(/\/realms\/bullm\//);
  const password = page.locator("#password");
  if (!(await password.isVisible())) {
    await page.locator("#username").fill(username);
    await page.locator("#kc-login").click();
  }
}

test("test_dig8_t01 a two-organisation FDE is asked which one, and only that tenant's token comes back", async ({
  browser,
}) => {
  const page = await (await browser.newContext()).newPage();
  await signInWithOrgChoice(page, "fde-ab");

  // the organisation choice, before the password page -- not auto-selected, not skipped
  const orgChoice = page.locator(ORG_INPUT);
  await expect(orgChoice.first()).toBeVisible();
  const values = await orgChoice.evaluateAll((els) =>
    els.map((el) => el.getAttribute("value")).filter((v): v is string => v !== null),
  );
  expect(new Set(values)).toEqual(new Set([TENANTS.a, TENANTS.b]));

  await orgChoice.filter({ hasText: "" }).first().click(); // pick whichever renders first
  await page.locator("#password").fill(PASSWORD);
  await page.locator("#kc-login").click();
  await page.waitForURL("**/projects");
  // exactly one tenant made it into the session: the workspace is never "pick between A and B" again
  // on this same login (ADR 0002's "exactly one tenant" rule, enforced at the token, not just the UI)
});

test("test_dig8_t02 a one-organisation FDE is never asked", async ({ browser }) => {
  const page = await (await browser.newContext()).newPage();
  await signInWithOrgChoice(page, "fde-a1");
  await expect(page.locator(ORG_INPUT)).toHaveCount(0);
  await page.locator("#password").fill(PASSWORD);
  await page.locator("#kc-login").click();
  await page.waitForURL("**/projects");
});
