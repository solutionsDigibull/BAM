import { randomBytes } from "node:crypto";

import { expect, test, type Page } from "@playwright/test";

import { api, archive, guard, newProject, signedIn, USERS } from "./stack";

// #1303 follow-up: the BuLLM Assistant thread follows the account across devices (PR #1305). Two "devices" are two
// browser contexts with their own Keycloak sessions for the same FDE. Real login, real API through the web proxy.
test.beforeAll(({ baseURL }) => guard(baseURL));

const THREAD = (project: string) => `/projects/${project}/assistant-thread`;

/** One proxy call that keeps the status and ETag (the stack helper `api` only returns the body). */
async function call(
  page: Page,
  method: "GET" | "PUT",
  path: string,
  body?: unknown,
  ifMatch?: string,
) {
  const origin = new URL(page.url()).origin;
  const res = await page.request.fetch(`${origin}/api/proxy/api/v1${path}`, {
    method,
    headers: {
      origin,
      ...(body === undefined ? {} : { "content-type": "application/json" }),
      ...(ifMatch ? { "if-match": ifMatch } : {}),
    },
    data: body === undefined ? undefined : JSON.stringify(body),
  });
  const text = await res.text();
  const out = {
    status: res.status(),
    etag: res.headers()["etag"],
    body: text ? JSON.parse(text) : undefined,
  };
  console.log(
    `${method} ${path} If-Match=${ifMatch ?? "-"} -> ${out.status} ETag=${out.etag ?? "-"}`,
  );
  return out;
}

/** The workbench's assistant pane (the shared openWorkbench waits on a <main> this screen keeps hidden). */
async function assistantPane(page: Page, project: string) {
  await page.goto(`/projects/${project}/workbench`);
  const pane = page.getByRole("complementary", { name: "BuLLM Assistant" });
  await expect(pane).toBeVisible({ timeout: 60_000 });
  return pane;
}

const texts = (body: { messages?: { text: string }[] }) => (body.messages ?? []).map((m) => m.text);

test("test_memsync_t05 same FDE on two devices shares one thread; stale ETag 412; other user empty; other tenant 404", async ({
  browser,
}) => {
  const a = await signedIn(browser, "fde", USERS.fdeA);
  const b = await signedIn(browser, "fde", USERS.fdeA); // a second device: its own context and session
  const other = await signedIn(browser, "fde", process.env.E2E_USER_FDE_A2 ?? "fde-a2");
  const tenantB = await signedIn(browser, "fde", USERS.fdeB);
  const admin = await signedIn(browser, "admin", USERS.adminA);
  const project = await newProject(admin, "memsync api", USERS.fdeA);
  try {
    const users = await api<{ items: { id: string; email: string | null }[] }>(
      admin,
      "GET",
      "/admin/users?limit=100",
    );
    const ids = users.items.filter((u) => /^fde-a[12]@/.test(u.email ?? "")).map((u) => u.id);
    expect(ids).toHaveLength(2);
    await api(admin, "PUT", `/admin/projects/${project}/members`, { user_ids: ids });

    const msg = `memsync ${randomBytes(3).toString("hex")}`;
    const messages = [{ id: "m1", role: "user", text: msg, created_at: new Date().toISOString() }];
    const put = await call(a, "PUT", THREAD(project), { messages }, '"0"');
    expect(put.status).toBe(200);

    const seen = await call(b, "GET", THREAD(project));
    expect(seen.status).toBe(200);
    expect(texts(seen.body)).toEqual([msg]);
    expect(seen.etag).toBe(put.etag);

    const next = await call(
      a,
      "PUT",
      THREAD(project),
      { messages: [...messages, { ...messages[0], id: "m2", text: "second" }] },
      put.etag,
    );
    expect(next.status).toBe(200);
    expect(next.etag).not.toBe(put.etag);
    const stale = await call(b, "PUT", THREAD(project), { messages }, seen.etag);
    expect(stale.status).toBe(412);

    const theirs = await call(other, "GET", THREAD(project));
    expect(theirs.status).toBe(200);
    expect(theirs.body.messages).toEqual([]);
    expect(theirs.etag).toBe('"0"');

    expect((await call(tenantB, "GET", THREAD(project))).status).toBe(404);
  } finally {
    await archive(admin, project);
  }
});

test("test_memsync_t06 a message typed in the assistant on device A shows in the assistant on device B", async ({
  browser,
}) => {
  const a = await signedIn(browser, "fde", USERS.fdeA);
  const admin = await signedIn(browser, "admin", USERS.adminA);
  const project = await newProject(admin, "memsync ui", USERS.fdeA);
  try {
    // A fresh project shows the goal box in the pane instead of the composer: save a goal first, as the FDE would.
    const goal = await a.request.get(`/api/proxy/api/v1/projects/${project}/goal`);
    const saved = await a.request.put(`/api/proxy/api/v1/projects/${project}/goal`, {
      headers: { origin: new URL(a.url()).origin, "if-match": goal.headers()["etag"] ?? '"0"' },
      data: { goal: "What: torque check. Who: line FDE. Where: plant A." },
    });
    expect(saved.status(), await saved.text()).toBe(200);
    const msg = `remember the torque spec ${randomBytes(3).toString("hex")}`;
    const paneA = await assistantPane(a, project);
    await paneA.getByPlaceholder("ask BuLLM").fill(msg);
    await paneA.getByRole("button", { name: "Send message" }).click();
    await expect(paneA.getByText(msg)).toBeVisible();
    // The pane saves a moment after the reply finishes streaming; wait for the server to hold it.
    await expect
      .poll(async () => texts((await call(a, "GET", THREAD(project))).body), { timeout: 30_000 })
      .toContain(msg);

    const b = await signedIn(browser, "fde", USERS.fdeA); // device B: a fresh context, its own login
    await expect((await assistantPane(b, project)).getByText(msg)).toBeVisible({
      timeout: 30_000,
    });
  } finally {
    await archive(admin, project);
  }
});
