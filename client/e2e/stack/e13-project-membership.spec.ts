import { expect, test, type Page } from "@playwright/test";

import { api, archive, guard, newProject, openWorkbench, signedIn, USERS } from "./stack";

// E-RB.3 (#1572): a real-stack scenario for project membership management, closing the gap noted
// on the issue -- the only prior real-stack touch was an incidental "invite + assign" step inside
// zz-business-flow.spec.ts (a debug probe, not part of the numbered/CI-counted suite). Ties to the
// golden rule (AGENTS.md): cross-tenant/unassigned access returns 404, never 403 -- a removed FDE is
// functionally "unassigned" and must be denied the same way, on their *existing* session, with no
// re-login (the membership write invalidates the auth state cache, A-12 in projects/router.py).
test.beforeAll(({ baseURL }) => guard(baseURL));

/** Raw call through the proxy: status only, never throws (for the negative/status checks). */
async function raw(page: Page, method: string, path: string): Promise<number> {
  const origin = new URL(page.url()).origin;
  const res = await page.request.fetch(`${origin}/api/proxy/api/v1${path}`, {
    method,
    headers: { origin },
  });
  return res.status();
}

/** This tenant's user id for an already-seeded, already-signed-in username. */
async function userId(admin: Page, username: string): Promise<string> {
  const users = await api<{ items: { id: string; email: string | null }[] }>(
    admin,
    "GET",
    "/admin/users?limit=100",
  );
  const user = users.items.find((u) => u.email?.startsWith(`${username}@`));
  if (!user) throw new Error(`${username} has no user row yet: sign them in first`);
  return user.id;
}

async function myProjectIds(fde: Page): Promise<string[]> {
  const page = await api<{ items: { id: string }[] }>(fde, "GET", "/projects?limit=100");
  return page.items.map((p) => p.id);
}

test("test_mem_t01_assign_grants_access", async ({ browser }) => {
  const admin = await signedIn(browser, "admin", USERS.adminA);
  const fdeA = await signedIn(browser, "fde", USERS.fdeA);
  // newProject (stack.ts) creates the project, then PUTs fde-a1 as its only member -- the same
  // admin action under test ("1. Admin creates a project, assigns FDE-A").
  const project = await newProject(admin, "E13 membership assign", USERS.fdeA);
  try {
    expect(await myProjectIds(fdeA), "FDE-A sees the newly-assigned project").toContain(project);
    expect(await raw(fdeA, "GET", `/projects/${project}/documents`)).toBe(200);
    await openWorkbench(fdeA, project); // "...and can open the project"
  } finally {
    await archive(admin, project);
  }
});

test("test_mem_t02_removal_revokes_access_404", async ({ browser }) => {
  const admin = await signedIn(browser, "admin", USERS.adminA);
  const fdeA = await signedIn(browser, "fde", USERS.fdeA);
  const project = await newProject(admin, "E13 membership removal", USERS.fdeA);
  try {
    expect(await raw(fdeA, "GET", `/projects/${project}/documents`)).toBe(200);

    // Admin removes FDE-A (an empty member set).
    await api(admin, "PUT", `/admin/projects/${project}/members`, { user_ids: [] });

    // FDE-A's *existing, still-logged-in* session: the very next request is denied -- 404, per the
    // golden rule, never 403 -- with no page reload or re-login needed.
    expect(await raw(fdeA, "GET", `/projects/${project}/documents`)).toBe(404);
    expect(
      await myProjectIds(fdeA),
      "the project disappears from FDE-A's list on the next fetch",
    ).not.toContain(project);
  } finally {
    await archive(admin, project);
  }
});

test("test_mem_t03_reassign_transfers_access", async ({ browser }) => {
  const admin = await signedIn(browser, "admin", USERS.adminA);
  const fdeA = await signedIn(browser, "fde", USERS.fdeA);
  // fde-a2: tenant A's second seeded FDE (compose/keycloak/seed.sh); sign in once to create its
  // user row, same as fde-a1 does for newProject.
  const fdeA2 = await signedIn(browser, "fde", "fde-a2");
  const project = await newProject(admin, "E13 membership reassign", USERS.fdeA);
  try {
    expect(await raw(fdeA, "GET", `/projects/${project}/documents`)).toBe(200);

    const fdeA2Id = await userId(admin, "fde-a2");
    await api(admin, "PUT", `/admin/projects/${project}/members`, { user_ids: [fdeA2Id] });

    // FDE-A lost it, on the existing session, immediately.
    expect(await raw(fdeA, "GET", `/projects/${project}/documents`)).toBe(404);
    expect(await myProjectIds(fdeA)).not.toContain(project);

    // FDE-A2 gained exactly that access, no more: the member list is FDE-A2 alone (not FDE-A2
    // *and* FDE-A), and the new member's own session can reach it.
    const members = await api<{ members: { id: string }[] }>(
      admin,
      "GET",
      `/admin/projects/${project}/members`,
    );
    expect(members.members.map((m) => m.id)).toEqual([fdeA2Id]);
    expect(await raw(fdeA2, "GET", `/projects/${project}/documents`)).toBe(200);
    expect(await myProjectIds(fdeA2)).toContain(project);
  } finally {
    await archive(admin, project);
  }
});
