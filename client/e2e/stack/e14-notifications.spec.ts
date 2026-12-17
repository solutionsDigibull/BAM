import { expect, test } from "@playwright/test";

import {
  api,
  archive,
  guard,
  newProject,
  settled,
  signedIn,
  startProcessing,
  TENANTS,
  uploadDocuments,
  USERS,
} from "./stack";

// E14 (E-RB.4, #1573): in-app notifications for a real pipeline-state transition. Reuses E04's
// setup (upload -> settled -> start processing), but asserts on the notification itself, not just
// the pipeline state: a real notification is produced (not a mocked fixture), marking it read
// persists server-side, and it never leaks across tenants.
//
// The pipeline's first notification-worthy event (`project_pipeline.ingestion_completed`, see
// server/api/sbam_api/notifications/sink.py) fires right after the INGEST stage, before KNOWLEDGE
// starts (server/workers/sbam_workers/pipeline/project_pipeline.py `_stage_ingest`). It is mapped to
// `NotificationType.STAGE_COMPLETED` with the `{stage}` parameter "Document ingestion", which the
// template (server/api/sbam_api/notifications/service.py) renders as the title
// "Document ingestion completed" -- a concrete, stable string we assert on directly.

type Notif = {
  id: string;
  project_id: string | null;
  type: string;
  title: string;
  read_at: string | null;
};

const STAGE_TITLE = "Document ingestion completed";

test.beforeAll(({ baseURL }) => guard(baseURL));

/** Starts processing on a fresh project and polls the real `/notifications` endpoint (never a
 * mocked fixture) until the ingestion-completed notification for it appears. Returns the project
 * id, its generated name (unique per run: PREFIX + title + a random suffix, see `newProject` in
 * ./stack) and the notification row. The name is what disambiguates this test's own notification
 * from another project's "Document ingestion completed" row: the real FDE account is shared with
 * every other real-stack test running concurrently, so the title alone is never unique. */
async function pipelineStartedNotification(
  fde: Awaited<ReturnType<typeof signedIn>>,
  admin: Awaited<ReturnType<typeof signedIn>>,
  title: string,
): Promise<{ project: string; projectName: string; notif: Notif }> {
  const project = await newProject(admin, title, USERS.fdeA);
  const { name: projectName } = await api<{ name: string }>(
    admin,
    "GET",
    `/admin/projects/${project}`,
  );
  await uploadDocuments(fde, project, [
    {
      name: "e14-notes.txt",
      mimeType: "text/plain",
      buffer: Buffer.from("RFQ notes for E14 notifications.\n"),
    },
  ]);
  await settled(fde, project, ["e14-notes.txt"]);
  await startProcessing(fde, project);

  let notif: Notif | undefined;
  await expect
    .poll(
      async () => {
        const page = await api<{ items: Notif[] }>(fde, "GET", "/notifications?limit=50");
        notif = page.items.find((n) => n.project_id === project && n.title === STAGE_TITLE);
        return notif?.type ?? null;
      },
      { timeout: 3 * 60_000, intervals: [2_000, 5_000] },
    )
    .toBe("STAGE_COMPLETED");
  return { project, projectName, notif: notif! };
}

/** The notification drawer's own list row for the "Document ingestion completed" notification of
 * `projectName`. Neither the title nor the project name alone is unique in a real, shared inbox: the
 * title repeats across every other test's project (the real FDE account is shared with every other
 * concurrently-running real-stack test), and by the time this polls, the pipeline may already have
 * moved on and raised further STAGE_COMPLETED notifications *for the same project* (its body also
 * embeds the project's exact name, server/api/sbam_api/notifications/service.py `render`). Only the
 * row matching both the exact title and this project's name is guaranteed unique. */
function notificationRow(page: Awaited<ReturnType<typeof signedIn>>, projectName: string) {
  const drawer = page.getByRole("dialog", { name: "Notifications" });
  return drawer
    .locator("li")
    .filter({ has: drawer.getByRole("button", { name: STAGE_TITLE, exact: true }) })
    .filter({ hasText: projectName });
}

test("test_notif_t01_pipeline_started_notifies_fde", async ({ browser }) => {
  const fde = await signedIn(browser, "fde", USERS.fdeA);
  const admin = await signedIn(browser, "admin", USERS.adminA);
  let project: string | undefined;
  try {
    const started = await pipelineStartedNotification(fde, admin, "E14 pipeline started");
    project = started.project;
    const { notif, projectName } = started;
    expect(notif.project_id).toBe(project);
    expect(notif.read_at).toBeNull();

    // The real bell/drawer picks up the same real notification, not a mocked one.
    await fde.goto("/projects");
    const bell = fde.getByRole("button", { name: /^Notifications/ });
    await expect(bell).toBeVisible();
    await bell.click();
    const row = notificationRow(fde, projectName);
    await expect(row.getByRole("button", { name: STAGE_TITLE, exact: true })).toBeVisible();
    await expect(row.getByText("New", { exact: true })).toBeVisible();
  } finally {
    if (project) await archive(admin, project);
  }
});

test("test_notif_t02_mark_read_persists", async ({ browser }) => {
  const fde = await signedIn(browser, "fde", USERS.fdeA);
  const admin = await signedIn(browser, "admin", USERS.adminA);
  let project: string | undefined;
  try {
    const started = await pipelineStartedNotification(fde, admin, "E14 mark read persists");
    project = started.project;
    const { notif, projectName } = started;

    // Mark read through the real UI (the same path a user takes), not a direct API shortcut.
    await fde.goto("/projects");
    await fde.getByRole("button", { name: /^Notifications/ }).click();
    const row = notificationRow(fde, projectName);
    const item = row.getByRole("button", { name: STAGE_TITLE, exact: true });
    await expect(item).toBeVisible();
    await expect(row.getByText("New", { exact: true })).toBeVisible();
    await item.click();
    await expect(row.getByText("New", { exact: true })).toHaveCount(0);

    // The read state must be real backend state, not just the drawer's optimistic overlay: confirm
    // it directly against the API, then reload the whole page (dropping all client state) and
    // confirm the drawer still shows it as read.
    await expect
      .poll(async () => {
        const page = await api<{ items: Notif[] }>(fde, "GET", "/notifications?limit=50");
        return page.items.find((n) => n.id === notif.id)?.read_at ?? null;
      })
      .not.toBeNull();

    await fde.reload();
    await fde.getByRole("button", { name: /^Notifications/ }).click();
    const rowAfterReload = notificationRow(fde, projectName);
    await expect(
      rowAfterReload.getByRole("button", { name: STAGE_TITLE, exact: true }),
    ).toBeVisible();
    await expect(rowAfterReload.getByText("New", { exact: true })).toHaveCount(0);
  } finally {
    if (project) await archive(admin, project);
  }
});

test("test_notif_t03_not_visible_cross_tenant", async ({ browser }) => {
  const fdeA = await signedIn(browser, "fde", USERS.fdeA);
  const adminA = await signedIn(browser, "admin", USERS.adminA);
  let project: string | undefined;
  try {
    const started = await pipelineStartedNotification(fdeA, adminA, "E14 cross tenant");
    project = started.project;
    const { notif } = started;

    const fdeB = await signedIn(browser, "fde", USERS.fdeB);
    expect(TENANTS.a).not.toBe(TENANTS.b); // sanity: the seeded users really are in different tenants

    // Tenant B's FDE never sees tenant A's notification in their own list...
    const theirs = await api<{ items: Notif[] }>(fdeB, "GET", "/notifications?limit=100");
    expect(theirs.items.some((n) => n.id === notif.id)).toBe(false);

    // ...and acting on it directly by id is refused as 404, never 403 (golden rule: cross-tenant
    // or unassigned access never confirms the row exists).
    await api(fdeB, "POST", `/notifications/${notif.id}/read`, undefined, [404]);

    // The owning tenant's FDE still has it, unaffected by tenant B's attempt.
    const mine = await api<{ items: Notif[] }>(fdeA, "GET", "/notifications?limit=50");
    const stillMine = mine.items.find((n) => n.id === notif.id);
    expect(stillMine).toBeDefined();
    expect(stillMine!.read_at).toBeNull();
  } finally {
    if (project) await archive(adminA, project);
  }
});
