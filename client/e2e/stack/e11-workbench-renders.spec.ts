import { mkdirSync } from "node:fs";

import { expect, test, type Page } from "@playwright/test";

import {
  api,
  archive,
  guard,
  newProject,
  openWorkbench,
  settled,
  signedIn,
  uploadDocuments,
  USERS,
} from "./stack";

// #711: the workbench renders for a real project against the stack. Real Keycloak login, real API; the FDE opens
// /projects/{id}/workbench for a project of this run, with and without a document, and the page must show the
// workbench (not the loading text, an error page or a 404) without a page error or a failing API call. Screenshots
// go to E2E_SHOTS_DIR (default e2e-shots) for the issue.
const SHOTS = process.env.E2E_SHOTS_DIR ?? "e2e-shots";

test.beforeAll(({ baseURL }) => {
  guard(baseURL);
  mkdirSync(SHOTS, { recursive: true });
});

function watch(page: Page) {
  const problems: string[] = [];
  page.on("pageerror", (e) => problems.push(`pageerror ${e.message.slice(0, 200)}`));
  page.on("response", (r) => {
    if (r.url().includes("/api/proxy/") && r.status() >= 500)
      problems.push(`${r.status()} ${r.request().method()} ${r.url()}`);
  });
  return problems;
}

test("e711_t01 the workbench renders for a real project, empty and with an uploaded document", async ({
  browser,
}) => {
  const fde = await signedIn(browser, "fde", USERS.fdeA);
  const admin = await signedIn(browser, "admin", USERS.adminA);
  const project = await newProject(admin, "E11 workbench", USERS.fdeA);
  const problems = watch(fde);
  try {
    await openWorkbench(fde, project);
    const body = fde.locator("body");
    await expect(body).not.toContainText(/404|This page could not be found|Application error/i);
    await expect(fde.locator("main").first()).not.toBeEmpty();
    await fde.screenshot({ path: `${SHOTS}/711-workbench-empty.png`, fullPage: true });

    await uploadDocuments(fde, project, [
      { name: "e711-notes.txt", mimeType: "text/plain", buffer: Buffer.from("RFQ notes.\n") },
    ]);
    await settled(fde, project, ["e711-notes.txt"]);
    const docs = await api<{ items: { title: string }[] }>(
      fde,
      "GET",
      `/projects/${project}/documents?limit=100`,
    );
    expect(docs.items.map((d) => d.title)).toContain("e711-notes.txt");
    await openWorkbench(fde, project);
    await expect(fde.getByText("e711-notes.txt").first()).toBeVisible({ timeout: 30_000 });
    await fde.screenshot({ path: `${SHOTS}/711-workbench-with-document.png`, fullPage: true });
    expect(problems, "no page error and no 5xx from the API").toEqual([]);
  } finally {
    await archive(admin, project);
  }
});
