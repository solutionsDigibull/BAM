import { expect, test } from "@playwright/test";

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

// E04 (E15.1-T04): the FDE uploads a document and starts processing (as the workbench does). The
// pipeline runs, and no Workflow exists (or can be created in the workbench) before the SOW is approved.
test.beforeAll(({ baseURL }) => guard(baseURL));

test("e15_1_t04 start processing runs the pipeline; no Workflow before SOW approval", async ({
  browser,
}) => {
  const fde = await signedIn(browser, "fde", USERS.fdeA);
  const admin = await signedIn(browser, "admin", USERS.adminA);
  const project = await newProject(admin, "E04 start processing", USERS.fdeA);
  try {
    await uploadDocuments(fde, project, [
      {
        name: "e04-notes.txt",
        mimeType: "text/plain",
        buffer: Buffer.from("RFQ notes for E04.\n"),
      },
    ]);
    await settled(fde, project, ["e04-notes.txt"]);
    // The live FDE action is Standardize's Approve button (renamed from "Start ingestion" in #1481, b0aadcf4;
    // it calls the same start path). It calls the same
    // pipeline/start command as the old helper, then moves the workbench to Parse.
    await openWorkbench(fde, project);
    await fde.goto(`/projects/${project}/workbench#/ingestion/standardize`);
    await expect(fde.getByRole("heading", { name: "Standardize files" })).toBeVisible();
    const start = fde.getByRole("button", { name: "Approve", exact: true });
    await expect(start).toBeEnabled();
    const [startRequest] = await Promise.all([
      fde.waitForRequest(
        (request) =>
          request.method() === "POST" &&
          new URL(request.url()).pathname.endsWith(`/projects/${project}/pipeline/start`),
      ),
      start.click(),
    ]);
    expect(startRequest.headers()["idempotency-key"]).toMatch(
      /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i,
    );
    await expect
      .poll(
        async () =>
          (await api<{ state: string }>(fde, "GET", `/projects/${project}/pipeline`)).state,
      )
      .not.toBe("IDLE");

    const workflows = await api<{ items: unknown[] }>(fde, "GET", `/projects/${project}/workflows`);
    expect(workflows.items).toEqual([]);
    await openWorkbench(fde, project);
    await expect(fde.getByRole("button", { name: /create|new workflow/i })).toHaveCount(0);
    await expect(fde.getByRole("link", { name: /create|new workflow/i })).toHaveCount(0);
  } finally {
    await archive(admin, project);
  }
});
