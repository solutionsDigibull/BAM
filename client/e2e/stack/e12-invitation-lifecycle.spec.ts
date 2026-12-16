import { execFileSync } from "node:child_process";
import { readFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

import { expect, test, type Page } from "@playwright/test";

import { api, guard, keycloakLogin, PASSWORD, PREFIX, signedIn, USERS } from "./stack";

// #1570 (epic #1560): the invitation lifecycle against the REAL stack (real `/admin/invitations`
// route, real outbox row, real `/invitations/accept` route, real Keycloak account). Every existing
// invitation e2e spec (frontend-invitations.spec.ts, frontend-approval.spec.ts) mocks the API at the
// proxy, which is exactly why DIG-40's route change (`/admin/users/invite` -> `/admin/invitations`)
// and the SF-13 approval-code step both shipped without an e2e catching them (docs/RELEASE-2026-12-15.md
// lines 96-97): the mocks kept pointing at the old route and never noticed it had moved. This spec
// exercises the real route and the real accept flow so that class of regression fails here first.
//
// No raw token is ever returned by the API (server/contracts/sbam_contracts/invitations.py): the
// recipient reads it from their email. There is no mail capture in this stack, so - exactly like the
// project's own pytest harness (server/tests/invitations_harness.py `token_of`) - this spec reads the
// token back from the queued `email_outbox` row instead of fabricating one.
//
//   ENV_FILE  the compose env file to read KEYCLOAK_ADMIN_PASSWORD from (default compose/.env, as
//             `make up` uses locally; CI already exports ENV_FILE=compose/.env.ci for this job)
//   E2E_PG_CONTAINER / E2E_PG_DB / E2E_PG_USER   default to the fixed compose project's own names
//             (compose/compose.yaml `name: sbam`): sbam-postgres-1 / sbam / sbam_app (read-only)
//   E2E_KC_CONTAINER   defaults to sbam-keycloak-1, same fixed compose project name

test.beforeAll(({ baseURL }) => guard(baseURL));

const REPO = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "../../..");
const PG_CONTAINER = process.env.E2E_PG_CONTAINER ?? "sbam-postgres-1";
const PG_DB = process.env.E2E_PG_DB ?? "sbam";
const PG_USER = process.env.E2E_PG_USER ?? "sbam_app";
const KC_CONTAINER = process.env.E2E_KC_CONTAINER ?? "sbam-keycloak-1";
const REALM = "bullm";

function psql(statement: string): string {
  return execFileSync(
    "docker",
    ["exec", PG_CONTAINER, "psql", "-U", PG_USER, "-d", PG_DB, "-tAc", statement],
    { encoding: "utf8" },
  ).trim();
}

/** The invitation accept URL as the recipient's email client would show it: read back from the
 * queued outbox row, same as `invitations_harness.token_of` does for the pytest suite. Context is
 * only nulled once the row reaches SENT/DEAD (server/api/sbam_api/email/models.py), and SMTP is not
 * configured on this stack, so it stays readable. */
function acceptUrlFor(email: string): string {
  const row = psql(
    `select context ->> 'accept_url' from sbam.email_outbox ` +
      `where to_email = '${email}' and kind = 'INVITATION' order by created_at desc limit 1`,
  );
  if (!row) throw new Error(`no queued invitation email for ${email}`);
  return row;
}

function tokenFrom(acceptUrl: string): string {
  const token = new URL(acceptUrl).searchParams.get("token");
  if (!token) throw new Error(`accept url carries no token: ${acceptUrl}`);
  return token;
}

function kcAdminPassword(): string {
  const envFile = path.resolve(REPO, process.env.ENV_FILE ?? "compose/.env");
  const match = readFileSync(envFile, "utf8").match(/^KEYCLOAK_ADMIN_PASSWORD=(.*)$/m);
  const value = match?.[1];
  if (!value) throw new Error(`KEYCLOAK_ADMIN_PASSWORD not set in ${envFile}`);
  return value;
}

function kcadm(...args: string[]): string {
  return execFileSync("docker", ["exec", KC_CONTAINER, "/opt/keycloak/bin/kcadm.sh", ...args], {
    encoding: "utf8",
  }).trim();
}

/** Sets the newly-provisioned account's password to the same seed password every other test user
 * uses, and clears the required actions invitation provisioning leaves pending (verify email, set
 * password): this stack has no outbound SMTP, so Keycloak's own setup email is unreachable, and this
 * is the same mechanism `compose/keycloak/seed.sh` already uses for every seeded account - not a
 * fabricated credential, just supplying the one the real account (created by the real accept flow)
 * is still waiting on. */
function provisionLogin(username: string): void {
  kcadm(
    "config",
    "credentials",
    "--server",
    "http://localhost:8080",
    "--realm",
    "master",
    "--user",
    "admin",
    "--password",
    kcAdminPassword(),
  );
  kcadm("set-password", "-r", REALM, "--username", username, "--new-password", PASSWORD);
  const id = kcadm(
    "get",
    "users",
    "-r",
    REALM,
    "-q",
    `username=${username}`,
    "--fields",
    "id",
  ).match(/"id"\s*:\s*"([^"]+)"/)?.[1];
  if (!id) throw new Error(`no Keycloak user ${username} in realm ${REALM}`);
  kcadm("update", `users/${id}`, "-r", REALM, "-s", "requiredActions=[]");
}

async function waitForProvisionedUser(admin: Page, email: string): Promise<void> {
  await expect
    .poll(
      async () => {
        const list = await api<{ items: { email: string | null }[] }>(
          admin,
          "GET",
          "/admin/users?limit=200",
        );
        return list.items.some((u) => u.email === email);
      },
      {
        message: `${email} never appeared under /admin/users`,
        timeout: 60_000,
        intervals: [2_000],
      },
    )
    .toBe(true);
}

test("test_inv_t01_admin_invite_through_real_route_lists_pending", async ({ browser }) => {
  const email = `${PREFIX}-t01@sbam.test`;
  const admin = await signedIn(browser, "admin", USERS.adminA);

  await admin.goto("/admin/users");
  await admin.getByRole("button", { name: "Invite user" }).click();
  const dialog = admin.getByRole("dialog");
  await dialog.getByLabel("Email", { exact: true }).fill(email);
  await dialog.getByRole("button", { name: "Send invite" }).click();

  // the real backend created it through /admin/invitations (DIG-40's route), not a mock
  await expect(admin.getByText(`Invite sent to ${email}`)).toBeVisible();
  const row = admin.locator(".adm-invitations tr", { hasText: email });
  await expect(row.getByText("Pending")).toBeVisible();

  const list = await api<{
    invitations: { email: string; state: string; roles: string[] }[];
  }>(admin, "GET", "/admin/invitations");
  const created = list.invitations.find((i) => i.email === email);
  expect(created?.state).toBe("PENDING");
  expect(created?.roles).toEqual(["sbam-fde"]);
});

test("test_inv_t02_accept_real_route_provisions_a_working_fde_login", async ({ browser }) => {
  const email = `${PREFIX}-t02@sbam.test`;
  const admin = await signedIn(browser, "admin", USERS.adminA);
  const created = await api<{ id: string }>(admin, "POST", "/admin/invitations", {
    email,
    roles: ["sbam-fde"],
  });

  const token = tokenFrom(acceptUrlFor(email));
  const invitee = await (await browser.newContext()).newPage();
  await invitee.goto(`/accept-invitation?token=${token}`);
  await expect(invitee.getByText("Invitation accepted")).toBeVisible({ timeout: 30_000 });

  // backend ground truth, not just the UI's word for it
  await expect
    .poll(
      async () =>
        (await api<{ state: string }>(admin, "GET", `/admin/invitations/${created.id}`)).state,
      { timeout: 30_000 },
    )
    .toBe("ACCEPTED");

  await waitForProvisionedUser(admin, email);
  provisionLogin(email);

  const fde = await (await browser.newContext()).newPage();
  await keycloakLogin(fde, "fde", email);
  await fde.waitForURL("**/projects");
  expect(new URL(fde.url()).pathname).toBe("/projects");
});

test("test_inv_t03_reused_token_is_refused_not_a_crash", async ({ browser }) => {
  const email = `${PREFIX}-t03@sbam.test`;
  const admin = await signedIn(browser, "admin", USERS.adminA);
  await api(admin, "POST", "/admin/invitations", { email, roles: ["sbam-fde"] });
  const token = tokenFrom(acceptUrlFor(email));

  const first = await (await browser.newContext()).newPage();
  await first.goto(`/accept-invitation?token=${token}`);
  await expect(first.getByText("Invitation accepted")).toBeVisible({ timeout: 30_000 });

  // single-use: the same link again is refused cleanly, never a 500 or a second acceptance
  const second = await (await browser.newContext()).newPage();
  await second.goto(`/accept-invitation?token=${token}`);
  await expect(second.getByText("This invitation cannot be used")).toBeVisible({
    timeout: 30_000,
  });
});
