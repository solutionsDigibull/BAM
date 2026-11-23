import { expect, test } from "@playwright/test";

import {
  archive,
  guard,
  KNOWLEDGE_DOCS,
  knowledgeReady,
  newProject,
  openWorkbench,
  signedIn,
  USERS,
} from "./stack";

// E09 (E15.1-T08): parsed documents become a READY knowledge version that covers every one of them
// (100%): each is ADDED to the build and COVERED (or CHUNKS_ONLY: its full text is in the bundle).
const COVERED = new Set(["COVERED", "CHUNKS_ONLY"]);

test.beforeAll(({ baseURL }) => guard(baseURL));

test("E15.1-T08 E09 knowledge is READY with 100% coverage of the parsed documents", async ({
  browser,
}) => {
  test.setTimeout(20 * 60_000);
  const fde = await signedIn(browser, "fde", USERS.fdeA);
  const admin = await signedIn(browser, "admin", USERS.adminA);
  const project = await newProject(admin, "E09 knowledge", USERS.fdeA);
  try {
    const { version, docs } = await knowledgeReady(fde, project);
    const added = new Map(version.coverage.documents?.map((e) => [e.document_version_id, e]));
    const rows = version.documents ?? [];
    const covered = KNOWLEDGE_DOCS.filter((d) => {
      const row = rows.find((r) => r.document_id === docs[d.name]!.id);
      return (
        row !== undefined &&
        COVERED.has(row.status) &&
        added.get(row.document_version_id)?.status === "ADDED"
      );
    });
    expect(
      (100 * covered.length) / KNOWLEDGE_DOCS.length,
      `coverage rows: ${JSON.stringify(rows)}`,
    ).toBe(100);
    await openWorkbench(fde, project);
  } finally {
    await archive(admin, project);
  }
});
