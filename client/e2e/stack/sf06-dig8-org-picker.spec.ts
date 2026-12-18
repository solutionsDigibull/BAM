import { expect, test } from "@playwright/test";

import { guard, PASSWORD } from "./stack";

// SF-06 / DIG-8 (#719, #1540): a two-organisation FDE (fde-ab, seed.sh) must never be silently given
// one tenant or none -- it must be asked. #1540 first tried this by having the FDE portal request the
// `organization` scope and rendering Keycloak's own Organization Identity-First Login picker
// (`[name="kc.org"]`). That was superseded: ADR 0002's amendment and ADR 0053 ("Unified customer
// identity and session policy") moved tenant selection to the in-app workspace picker ONLY, so a
// member of two tenants chooses once, there, not twice. `client/src/lib/oidc-scope.ts` (asserted by
// `client/src/auth-scope-dig8.test.ts`, dig8_t02/t03) now deliberately omits `organization` from the
// FDE portal's requested scope, so Keycloak's own org-choice page can never appear for this client --
// confirmed here against the real local realm: `[name="kc.org"]` never renders, two-org or one-org,
// per #1540 -> ADR 0053. This file used to assert the pre-ADR-0053 behaviour (bucket (a) was
// investigated and ruled out for #1590: realm-bullm.json has organizationsEnabled: true, both tenants
// exist as Keycloak Organizations, fde-ab is a confirmed member of both, and the browser flow's
// Organization step is enabled (level 0, ALTERNATIVE) -- hitting Keycloak directly with
// `scope=organization` renders `[name="kc.org"]` correctly. The gap was only that the client no longer
// asks for that scope, by design, and this spec had not been updated to match).
//
// What is still asserted here, matching the FDE portal's real contract: no Keycloak-level org choice
// for either case (t01 and t02 converge on that point), and -- the part of "asked, not auto-selected,
// not skipped" that the app itself now owns -- a two-organisation FDE does NOT land straight on
// "Your projects" the way a one-organisation FDE does; it lands on the in-app workspace picker
// (`/workspace`), because its token's `tenant_id` claim is multivalued (both tenants), not a single
// tenant. (The workspace list itself coming back empty for fde-ab in the current local stack is a
// separate, pre-existing DB-membership-seeding gap -- `make seed` is a no-op today, see Makefile -- not
// a Keycloak/SF-06 one; tracked separately, not fixed here.)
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

test("test_dig8_t01 a two-organisation FDE is never shown Keycloak's own organisation choice, and is not auto-landed in a single tenant", async ({
  browser,
}) => {
  const page = await (await browser.newContext()).newPage();
  await signInWithOrgChoice(page, "fde-ab");

  // Superseded by ADR 0053: the FDE portal never requests the `organization` scope (dig8_t02 in
  // auth-scope-dig8.test.ts), so Keycloak's own org-choice page never renders for this client.
  await expect(page.locator(ORG_INPUT)).toHaveCount(0);

  await page.locator("#password").fill(PASSWORD);
  await page.locator("#kc-login").click();

  // Not auto-selected, not skipped: an ambiguous (two-tenant) token must not reach "Your projects"
  // directly. The app, not Keycloak, is where this FDE is asked -- the in-app workspace picker.
  await page.waitForURL(/\/workspace(\?|$)/);
  await expect(page.getByRole("heading", { name: "Choose a workspace" })).toBeVisible();
  await expect(page).not.toHaveURL(/\/projects/);
});

test("test_dig8_t02 a one-organisation FDE is never asked", async ({ browser }) => {
  const page = await (await browser.newContext()).newPage();
  await signInWithOrgChoice(page, "fde-a1");
  await expect(page.locator(ORG_INPUT)).toHaveCount(0);
  await page.locator("#password").fill(PASSWORD);
  await page.locator("#kc-login").click();
  await page.waitForURL("**/projects");
});
