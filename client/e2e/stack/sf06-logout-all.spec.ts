import { expect, test } from "@playwright/test";

import { api, guard, keycloakLogin, USERS } from "./stack";

// SF-06: "Sign out everywhere" (M6, #458/A-32) ends every session of the account, not just this
// browser. A second, independent browser context signed in as the same user must lose access too —
// not just this tab's cookie. auth.ts's withAdmit() caches the revocation check "a few seconds"
// (S6c), so the second context is polled rather than asserted on the very next request.
test.beforeAll(({ baseURL }) => guard(baseURL));

test("test_sf06_t02 signing out everywhere revokes every session of the account, not just this one", async ({
  browser,
}) => {
  const here = await (await browser.newContext()).newPage();
  await keycloakLogin(here, "fde", USERS.fdeA);
  await here.waitForURL("**/projects");

  const elsewhere = await (await browser.newContext()).newPage();
  await keycloakLogin(elsewhere, "fde", USERS.fdeA);
  await elsewhere.waitForURL("**/projects");
  // confirm the second context is genuinely live before revoking anything
  await api(elsewhere, "GET", "/projects?limit=1");

  // The /projects landing page (projects-landing.tsx) renders its own simple header -- plain
  // "Sign out"/"Sign out everywhere" buttons next to the email, not portal-shell.tsx's "Account
  // menu" dropdown (that one only appears once inside a project/the admin shell).
  await here.getByRole("button", { name: "Sign out everywhere" }).click();
  await here.waitForURL(/\/login-fde/);

  // the second context's EXISTING session (never re-logged-in) must now be refused
  await expect
    .poll(
      async () => {
        const res = await elsewhere.request.get(
          `${new URL(elsewhere.url()).origin}/api/proxy/api/v1/projects?limit=1`,
          { headers: { origin: new URL(elsewhere.url()).origin } },
        );
        return res.status();
      },
      { timeout: 15_000, intervals: [1_000, 2_000] },
    )
    .toBe(401);

  // the page itself ends up at the sign-in screen on its next navigation, not just the API call
  await elsewhere.goto("/projects");
  await elsewhere.waitForURL(/\/login-fde|\/api\/session\/end/);
});
