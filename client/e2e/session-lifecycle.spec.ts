import { execFileSync } from "node:child_process";

import { expect, test } from "@playwright/test";

import { keycloakLogin } from "./stack/stack";

// Server-side idle expiry against the REAL stack (real Keycloak, Auth.js, API with session
// enforcement ON, PostgreSQL): DIG-19 (a Workbench left open is not kept alive) and DIG-20 (an idle
// page leaves for sign-in by itself). The idle clock is moved in the database instead of waiting 30
// minutes, which is exactly what real elapsed time does to the row. Needs E2E_PG_CONTAINER and
// E2E_PG_DB (scripts/e2e/real_stack.sh sets them) and runs only in the "keycloak" project.

const PG = process.env.E2E_PG_CONTAINER ?? "";
const DB = process.env.E2E_PG_DB ?? "";
const PROJECT = "0190f3a2-7b1c-7d4e-8f00-000000000001";

function sql(statement: string): string {
  return execFileSync(
    "docker",
    ["exec", PG, "psql", "-U", "harness_owner", "-d", DB, "-tAc", statement],
    { encoding: "utf8" },
  ).trim();
}

test.beforeAll(() => {
  if (!PG || !DB) throw new Error("set E2E_PG_CONTAINER and E2E_PG_DB");
  if (!process.env.E2E_SEED_PASSWORD) throw new Error("set E2E_SEED_PASSWORD");
});

test("sess_01 the server tracks the session, and an FDE session idle past its limit is ended even with the Workbench open (DIG-19)", async ({
  page,
}) => {
  await keycloakLogin(page, "fde", "fde-a1");
  await page.waitForURL("**/projects");
  await page.goto(`/projects/${PROJECT}/workbench`);
  const idle = Number(
    sql("select max(idle_seconds) from sbam.user_sessions where revoked_at is null"),
  );
  expect(idle, "the API must enforce sessions (SESSION_ENFORCEMENT=on)").toBeGreaterThan(0);
  // 120 s past the idle limit, as if the tab sat untouched: elapsed time moves the whole session
  // back, authentication and last activity together
  sql(
    "update sbam.user_sessions set authenticated_at = authenticated_at - make_interval(secs => idle_seconds + 120), last_activity_at = last_activity_at - make_interval(secs => idle_seconds + 120) where revoked_at is null",
  );
  await page.reload();
  await page.waitForURL(/\/login(\?|$)/, { timeout: 30_000 });
  await expect(page.getByRole("heading", { name: "Welcome back" })).toBeVisible();
});

test("sess_02 an idle page leaves for sign-in by itself when the server's idle horizon passes (DIG-20)", async ({
  page,
}) => {
  await keycloakLogin(page, "fde", "fde-a2");
  await page.waitForURL("**/projects");
  // 6 s of idle time left: the open page must notice and sign itself out without a reload
  sql(
    "update sbam.user_sessions set authenticated_at = authenticated_at - make_interval(secs => idle_seconds - 6), last_activity_at = last_activity_at - make_interval(secs => idle_seconds - 6) where revoked_at is null",
  );
  await page.reload();
  await page.waitForURL(/\/login(\?|$)/, { timeout: 60_000 });
  // and the session is really gone: protected pages send an anonymous browser to sign-in
  await page.goto("/projects");
  await page.waitForURL(/\/login(\?|$)/);
});

test("sess_03 logout-everywhere ends the account's OTHER browser session at the next request", async ({
  browser,
}) => {
  const first = await (await browser.newContext()).newPage();
  const second = await (await browser.newContext()).newPage();
  await keycloakLogin(first, "fde", "fde-a1");
  await first.waitForURL("**/projects");
  await keycloakLogin(second, "fde", "fde-a1");
  await second.waitForURL("**/projects");
  const call = (page: typeof first, method: string, path: string) =>
    page.evaluate(
      async ([m, p]) =>
        (await fetch(`/api/proxy/api/v1${p}`, { method: m, headers: { origin: location.origin } }))
          .status,
      [method, path] as const,
    );
  expect(await call(second, "GET", "/me")).toBe(200);
  expect(await call(first, "POST", "/auth/logout-all")).toBe(204);
  // the OTHER session is refused by the server on its very next request
  expect(await call(second, "GET", "/me")).toBe(401);
  await second.reload();
  await second.waitForURL(/\/login(\?|$)/, { timeout: 30_000 });
  // `auth_time` has whole-second resolution, so a sign-in within the SAME second as the horizon is
  // refused (the safe choice). A person cannot sign in again that fast; automation must wait.
  await first.waitForTimeout(1500);
  // and the account can sign in again afterwards: a fresh sign-in always re-authenticates, so its
  // authentication time is newer than the logout-everywhere horizon (which only ends OLDER sessions)
  const again = await (await browser.newContext()).newPage();
  await keycloakLogin(again, "fde", "fde-a1");
  await again.waitForURL("**/projects");
  expect(await call(again, "GET", "/me")).toBe(200);
});

test("sess_04 the projects page's Sign out everywhere ends this browser AND the other one, and Keycloak asks for credentials again", async ({
  browser,
}) => {
  const here = await (await browser.newContext()).newPage();
  const there = await (await browser.newContext()).newPage();
  await keycloakLogin(here, "fde", "fde-a2");
  await here.waitForURL("**/projects");
  await keycloakLogin(there, "fde", "fde-a2");
  await there.waitForURL("**/projects");
  await here.getByRole("button", { name: "Sign out everywhere" }).click();
  await here.waitForURL(/\/login(\?|$)/, { timeout: 30_000 });
  // the other browser is refused at its next request, and its page leaves for sign-in
  const status = await there.evaluate(async () => (await fetch("/api/proxy/api/v1/me")).status);
  expect(status).toBe(401);
  await there.reload();
  await there.waitForURL(/\/login(\?|$)/, { timeout: 30_000 });
  // Keycloak itself no longer holds a session: the next sign-in asks for credentials
  await here.getByLabel("Username or email").fill("fde-a2");
  await here.getByRole("button", { name: "Sign in", exact: true }).click();
  await expect(here.locator("#username")).toBeVisible();
});
