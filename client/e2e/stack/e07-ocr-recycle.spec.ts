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

// E07-E08 (E15.1-T07): a scanned PDF is read by OCR (its pages are in the parse report), and a
// deleted document goes to the recycle bin and comes back on Restore. Checked on the API, with the
// calls the workbench makes: the old Documents page goes away with #716.
const SCANNED = fixture("documents/scanned_full.pdf", "application/pdf");

test.beforeAll(({ baseURL }) => guard(baseURL));

test("e15_1_t07 a scanned PDF is OCR'd; delete then restore brings it back", async ({
  browser,
}) => {
  const fde = await signedIn(browser, "fde", USERS.fdeA);
  const admin = await signedIn(browser, "admin", USERS.adminA);
  const project = await newProject(admin, "E07 OCR and recycle", USERS.fdeA);
  const docsPath = `/projects/${project}/documents`;
  try {
    await uploadDocuments(fde, project, [SCANNED]);
    const docs = await settled(fde, project, [SCANNED.name]);
    const scanned = docs[SCANNED.name]!;
    expect(scanned.state).toBe("PARSED");
    expect(scanned.parse_report?.ocr_pages?.length ?? 0).toBeGreaterThan(0); // OCR text exists

    // E08: delete it, find it in the recycle bin, restore it
    await api(fde, "DELETE", `${docsPath}/${scanned.id}`);
    const listed = await api<{ items: Doc[] }>(fde, "GET", docsPath);
    expect(listed.items.map((d) => d.id)).not.toContain(scanned.id);
    const bin = await api<{ items: Doc[] }>(fde, "GET", `${docsPath}?include_deleted=true`);
    expect(bin.items.find((d) => d.id === scanned.id)?.deleted_at).toBeTruthy();
    await api(fde, "POST", `${docsPath}/${scanned.id}/restore`);
    await expect
      .poll(async () => {
        const all = await api<{ items: Doc[] }>(fde, "GET", docsPath);
        const doc = all.items.find((d) => d.id === scanned.id);
        return doc ? [doc.state === "DELETED", doc.deleted_at ?? null] : null;
      })
      .toEqual([false, null]); // back, and scanned and parsed again (it restarts at UPLOADED)
  } finally {
    await archive(admin, project);
  }
});
