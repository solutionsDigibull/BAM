import { execFileSync } from "node:child_process";

import { expect, test, type Browser, type BrowserContext, type Page } from "@playwright/test";

import { keycloakLogin } from "./stack/stack";

// Tenant workspace selection against the REAL stack: real Keycloak (realm bullm, compose seed
// users + `ws-multi` / `ws-none`), real Auth.js, real sbam-api and PostgreSQL, a production Next
// build with WORKSPACE_SELECTION=on. Runs only in the "keycloak" project (E2E_KEYCLOAK=1).
//
//   fde-ab    FDE in tenants A and B (two organizations, two BAM membership rows)
//   ws-multi  carries BOTH portal roles in Keycloak; BAM grants admin in A and only FDE in B
//   ws-none   an account with a role and no BAM membership
//   fde-a1    a single membership

const PASSWORD = process.env.E2E_SEED_PASSWORD ?? "";
const TENANT_A = "6a1f3e2c-0b7d-4c55-9a51-1c2f0a7e4b11";
const TENANT_B = "8d2b9c4e-5f60-4a18-b3c7-2e9d4f1a6c22";

test.beforeAll(() => {
  if (!PASSWORD) throw new Error("set E2E_SEED_PASSWORD");
});

type Me = { tenant?: { id: string; name: string }; user?: { id: string }; roles?: string[] };

async function me(page: Page, expected?: string): Promise<{ status: number; body: Me }> {
  return page.evaluate(async (expectedTenant) => {
    const res = await fetch("/api/proxy/api/v1/me", {
      headers: expectedTenant ? { "x-bam-workspace-id": expectedTenant } : {},
    });
    return { status: res.status, body: res.ok ? await res.json() : {} };
  }, expected);
}

async function status(page: Page, path: string, expected?: string): Promise<number> {
  return page.evaluate(
    async ([p, e]) => {
      const res = await fetch(`/api/proxy/api/v1${p}`, {
        headers: e ? { "x-bam-workspace-id": e } : {},
      });
      return res.status;
    },
    [path, expected ?? ""] as const,
  );
}

async function login(
  browser: Browser,
  portal: "admin" | "fde",
  user: string,
): Promise<{ page: Page; context: BrowserContext }> {
  const context = await browser.newContext();
  const page = await context.newPage();
  await keycloakLogin(page, portal, user);
  return { page, context };
}

const open = (page: Page, name: string) =>
  page
    .getByRole("listitem")
    .filter({ hasText: name })
    .getByRole("button", { name: /Open|Current/ });

test("ws_e2e_01 several workspaces: the picker offers exactly the BAM memberships and each choice routes to its own tenant user", async ({
  browser,
}) => {
  const { page, context } = await login(browser, "fde", "fde-ab");
  await page.waitForURL("**/workspace");
  await expect(page.getByRole("heading", { name: "Choose a workspace" })).toBeVisible();
  await expect(page.getByText("Tenant A", { exact: true })).toBeVisible();
  await expect(page.getByText("Tenant B", { exact: true })).toBeVisible();

  await open(page, "Tenant B").click();
  await page.waitForURL("**/projects");
  const inB = await me(page);
  expect(inB.status).toBe(200);
  expect(inB.body.tenant?.id).toBe(TENANT_B);

  // switch: a full navigation back through the picker; the other tenant's user row answers now
  await page.goto("/workspace?switch=1");
  await expect(page.getByText("Tenant A", { exact: true })).toBeVisible();
  await open(page, "Tenant A").click();
  await page.waitForURL("**/projects");
  const inA = await me(page);
  expect(inA.body.tenant?.id).toBe(TENANT_A);
  expect(inA.body.user?.id).not.toBe(inB.body.user?.id); // two memberships, two tenant-local users
  await context.close();
});

test("ws_e2e_02 the workspace context is httpOnly: page JavaScript can neither read nor forge it", async ({
  browser,
}) => {
  const { page, context } = await login(browser, "fde", "fde-ab");
  await page.waitForURL("**/workspace");
  await open(page, "Tenant A").click();
  await page.waitForURL("**/projects");
  const cookie = (await context.cookies()).find((c) => c.name === "bam-ws");
  expect(cookie?.httpOnly).toBe(true);
  expect(cookie?.sameSite).toBe("Lax");
  expect(await page.evaluate(() => document.cookie)).not.toContain("bam-ws");
  // a header the page sets itself is dropped by the proxy: the cookie alone decides
  const forged = await page.evaluate(async () => {
    const res = await fetch("/api/proxy/api/v1/me", {
      headers: { "x-bam-workspace": "forged.value" },
    });
    return res.status;
  });
  expect(forged).toBe(200); // ignored, not trusted: the real cookie context answered
  // a tampered cookie is refused by the API (the signature), never reinterpreted
  await context.addCookies([
    { name: "bam-ws", value: `${cookie?.value}x`, domain: "localhost", path: "/", httpOnly: true },
  ]);
  expect((await me(page)).status).toBe(401);
  await context.close();
});

test("ws_e2e_03 BAM, not Keycloak, grants roles per workspace: no escalation across tenants", async ({
  browser,
}) => {
  const { page, context } = await login(browser, "admin", "ws-multi");
  await page.waitForURL("**/workspace");
  await open(page, "Tenant A").click();
  await page.waitForURL("**/admin/**");
  expect(await status(page, "/admin/users")).toBe(200); // admin in A
  await page.goto("/workspace?switch=1");
  await open(page, "Tenant B").click();
  await page.waitForURL("**/projects"); // B grants only sbam-fde, whatever the token says
  expect(await status(page, "/admin/users")).toBe(403);
  await context.close();
});

test("ws_e2e_04 a stale page is refused by the page's own guard after another tab switched workspace", async ({
  browser,
}) => {
  const { page: tab1, context } = await login(browser, "fde", "fde-ab");
  await tab1.waitForURL("**/workspace");
  await open(tab1, "Tenant A").click();
  await tab1.waitForURL("**/projects");
  expect((await me(tab1)).body.tenant?.id).toBe(TENANT_A); // the guard adds the expected workspace

  const tab2 = await context.newPage();
  await tab2.goto("/workspace?switch=1");
  await open(tab2, "Tenant B").click();
  await tab2.waitForURL("**/projects");
  expect((await me(tab2)).body.tenant?.id).toBe(TENANT_B);

  // tab 1 still shows workspace A: its own API call (no header set by the test) is refused, never
  // answered from tenant B, and the page stops and asks for a reload
  expect((await me(tab1)).status).toBe(409);
  await expect(tab1.getByText("Reload to continue.")).toBeVisible();
  await tab1.getByRole("button", { name: "Reload" }).click();
  await tab1.waitForLoadState("load");
  expect((await me(tab1)).body.tenant?.id).toBe(TENANT_B); // after the reload it IS workspace B
  await context.close();
});

test("ws_e2e_05 an account with no membership is denied; a single membership is selected automatically", async ({
  browser,
}) => {
  const none = await login(browser, "fde", "ws-none");
  await none.page.waitForURL("**/workspace");
  await expect(none.page.getByText("No workspace is available")).toBeVisible();
  expect(await status(none.page, "/projects")).not.toBe(200); // no tenant: no customer data
  await none.context.close();

  const one = await login(browser, "fde", "fde-a1");
  await one.page.waitForURL("**/projects"); // through /workspace and straight on
  expect((await me(one.page)).body.tenant?.id).toBe(TENANT_A);
  expect(await one.page.evaluate(() => document.querySelector("h1")?.textContent)).not.toBe(
    "Choose a workspace",
  );
  await one.context.close();
});

test("ws_e2e_06 a context copied into another session is useless; signing out drops the context", async ({
  browser,
}) => {
  const first = await login(browser, "fde", "fde-ab");
  await first.page.waitForURL("**/workspace");
  await open(first.page, "Tenant A").click();
  await first.page.waitForURL("**/projects");
  const stolen = (await first.context.cookies()).find((c) => c.name === "bam-ws")!;

  const second = await login(browser, "fde", "fde-ab"); // same account, a different Keycloak session
  await second.page.waitForURL("**/workspace");
  await second.context.addCookies([{ ...stolen, domain: "localhost", path: "/" }]);
  expect((await me(second.page)).status).toBe(401); // bound to the first session's id
  await second.context.close();

  await first.page.getByRole("button", { name: "Sign out", exact: true }).click();
  await first.page.waitForURL(/\/login|\/realms\//);
  expect((await first.context.cookies()).find((c) => c.name === "bam-ws")?.value ?? "").toBe("");
  await first.context.close();
});

// --- an EXISTING account joins a second tenant (real Keycloak, real accept route) -------------------

function inviteToken(email: string): string {
  // The invitation email is queued in the outbox (no SMTP here); read the link the recipient would get.
  const sql =
    "select context->>'accept_url' from sbam.email_outbox " +
    `where to_email='${email}' order by created_at desc limit 1`;
  const out = execFileSync(
    "docker",
    [
      "exec",
      process.env.E2E_PG_CONTAINER ?? "bam-impl-pg",
      "psql",
      "-U",
      "harness_owner",
      process.env.E2E_DB ?? "e2e_ws",
      "-qAt",
      "-c",
      sql,
    ],
    { encoding: "utf8" },
  ).trim();
  return new URL(out).searchParams.get("token") ?? "";
}

test("ws_e2e_07 an existing account is invited to a second tenant, accepts once, and then holds two independent memberships", async ({
  browser,
}) => {
  // tenant A's admin invites fde-b1 (an account that already lives in tenant B) as an FDE
  const admin = await login(browser, "admin", "admin-a");
  await admin.page.waitForURL("**/admin/**");
  const created = await admin.page.evaluate(async () => {
    const res = await fetch("/api/proxy/api/v1/admin/memberships/invitations", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ email: "fde-b1@sbam.test", roles: ["sbam-fde"] }),
    });
    return res.status;
  });
  expect(created).toBe(201);
  const token = inviteToken("fde-b1@sbam.test");
  expect(token.length).toBeGreaterThan(20);
  await admin.context.close();

  // a DIFFERENT account opens the link: it is refused and the invitation survives
  const stranger = await login(browser, "fde", "fde-a2");
  await stranger.page.waitForURL("**/projects");
  await stranger.page.goto(`/accept-membership?token=${token}`);
  await expect(stranger.page.getByText("This invitation cannot be used")).toBeVisible();
  expect(stranger.page.url()).not.toContain("token="); // the token left the address bar
  await stranger.context.close();

  // the invited account accepts, once
  const member = await login(browser, "fde", "fde-b1");
  await member.page.waitForURL("**/projects"); // its only workspace so far: tenant B, selected automatically
  expect((await me(member.page)).body.tenant?.id).toBe(TENANT_B);
  await member.page.goto(`/accept-membership?token=${token}`);
  await expect(member.page.getByText("You joined Tenant A")).toBeVisible();
  await member.page.goto(`/accept-membership?token=${token}`);
  await expect(member.page.getByText("This invitation cannot be used")).toBeVisible(); // single use

  // now there are two workspaces, each with its own roles; the new one grants only what was invited
  await member.page.goto("/workspace?switch=1");
  await expect(member.page.getByText("Tenant A", { exact: true })).toBeVisible();
  await expect(member.page.getByText("Tenant B", { exact: true })).toBeVisible();
  await open(member.page, "Tenant A").click();
  await member.page.waitForURL("**/projects");
  const inA = await me(member.page);
  expect(inA.body.tenant?.id).toBe(TENANT_A);
  expect(await status(member.page, "/admin/users")).toBe(403); // an FDE in A, no admin anywhere
  await member.context.close();
});
