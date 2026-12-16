import { execFileSync } from "node:child_process";

import { expect, test } from "@playwright/test";

import {
  api,
  archive,
  fixture,
  guard,
  newProject,
  settled,
  signedIn,
  uploadDocuments,
  USERS,
  type Doc,
} from "./stack";

// #1571 (epic #1560): completes TD §19.2's E08 scenario ("Delete -> restore -> purge - restorable
// for 90 days; purged after"). e07-ocr-recycle.spec.ts (E15.1-T07) already proves delete + restore;
// it never proves the other half, named in the design doc itself: once a document's purge window
// has passed, the real `/restore` route must refuse it (410 GONE), not quietly succeed. That half
// was unverified at the acceptance level even though the server-side purge mechanism is live
// (docs/RELEASE-2026-12-15.md: `PurgeDeleted`, a daily Temporal Schedule).
//
// The purge window is advanced the same way session-lifecycle.spec.ts advances the idle clock:
// moved directly in the database, exactly what real elapsed time does to the row - not a fabricated
// outcome, a real precondition for the real code path in
// server/api/sbam_api/ingest/retention.py (`restore_document`'s `expired` check and `_gone()`).
// Checked on the API, with the calls the workbench makes: same choice e07 makes, for the same
// reason (the old Documents page is gone with #716).
//
//   E2E_PG_CONTAINER / E2E_PG_DB / E2E_PG_USER   default to the fixed compose project's own names
//             (compose/compose.yaml `name: sbam`): sbam-postgres-1 / sbam / sbam_app

test.beforeAll(({ baseURL }) => guard(baseURL));

const SAMPLE = fixture("documents/sample.txt", "text/plain");
const PG_CONTAINER = process.env.E2E_PG_CONTAINER ?? "sbam-postgres-1";
const PG_DB = process.env.E2E_PG_DB ?? "sbam";
const PG_USER = process.env.E2E_PG_USER ?? "sbam_app";

function psql(statement: string): string {
  return execFileSync(
    "docker",
    ["exec", PG_CONTAINER, "psql", "-U", PG_USER, "-d", PG_DB, "-tAc", statement],
    { encoding: "utf8" },
  ).trim();
}

type Problem = { status: number; detail: string; code?: string };

test("test_e08_t01_restore_after_the_purge_window_is_refused_410_not_silently_restored", async ({
  browser,
}) => {
  const fde = await signedIn(browser, "fde", USERS.fdeA);
  const admin = await signedIn(browser, "admin", USERS.adminA);
  const project = await newProject(admin, "E08 purge window", USERS.fdeA);
  const docsPath = `/projects/${project}/documents`;
  try {
    await uploadDocuments(fde, project, [SAMPLE]);
    const docs = await settled(fde, project, [SAMPLE.name]);
    const doc = docs[SAMPLE.name]!;

    await api(fde, "DELETE", `${docsPath}/${doc.id}`);
    const bin = await api<{ items: Doc[] }>(fde, "GET", `${docsPath}?include_deleted=true`);
    const deleted = bin.items.find((d) => d.id === doc.id);
    expect(deleted?.deleted_at, "90-day retention window is set on delete").toBeTruthy();

    // real elapsed time, moved directly in the row (same technique session-lifecycle.spec.ts uses
    // for the idle clock): the window is now in the past, as it would be 90+ days after a real delete
    psql(`update sbam.documents set purge_after = now() - interval '1 day' where id = '${doc.id}'`);

    const refused = await api<Problem>(
      fde,
      "POST",
      `${docsPath}/${doc.id}/restore`,
      undefined,
      [410],
    );
    expect(refused.code).toBe("GONE");
    expect(refused.detail).toContain("90 days");

    // no mutation: still deleted, still absent from the active list, never silently brought back
    const after = await api<{ items: Doc[] }>(fde, "GET", `${docsPath}?include_deleted=true`);
    const stillDeleted = after.items.find((d) => d.id === doc.id);
    expect(stillDeleted?.state).toBe("DELETED");
    expect(stillDeleted?.deleted_at).toBeTruthy();
    const active = await api<{ items: Doc[] }>(fde, "GET", docsPath);
    expect(active.items.map((d) => d.id)).not.toContain(doc.id);
  } finally {
    await archive(admin, project);
  }
});

test("test_e08_t02_restore_of_an_already_purged_version_is_refused_410_even_if_the_clock_disagrees", async ({
  browser,
}) => {
  // The real `PurgeDeleted` activity leaves the version PURGED; `restore_document` refuses on that
  // state directly (server/api/sbam_api/ingest/retention.py), not only on the purge_after date - a
  // defensive check worth proving independently, since a clock or scheduling edge case must never
  // let a restore slip through once the content is actually gone.
  const fde = await signedIn(browser, "fde", USERS.fdeA);
  const admin = await signedIn(browser, "admin", USERS.adminA);
  const project = await newProject(admin, "E08 already purged", USERS.fdeA);
  const docsPath = `/projects/${project}/documents`;
  try {
    await uploadDocuments(fde, project, [SAMPLE]);
    const docs = await settled(fde, project, [SAMPLE.name]);
    const doc = docs[SAMPLE.name]!;
    await api(fde, "DELETE", `${docsPath}/${doc.id}`);

    // as if PurgeDeleted had already run for this version, with the purge_after clock untouched
    psql(
      `update sbam.document_versions set state = 'PURGED' ` +
        `where document_id = '${doc.id}' and state = 'DELETED'`,
    );

    const refused = await api<Problem>(
      fde,
      "POST",
      `${docsPath}/${doc.id}/restore`,
      undefined,
      [410],
    );
    expect(refused.code).toBe("GONE");
  } finally {
    await archive(admin, project);
  }
});
