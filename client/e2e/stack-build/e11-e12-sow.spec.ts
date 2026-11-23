import { expect, test } from "@playwright/test";

import type {
  SowOverview,
  SowVersionDetail,
  SowVersionSummary,
  WorkflowSummary,
} from "../../src/contracts";
import { archive, guard, knowledgeReady, newProject, signedIn, USERS } from "../stack/stack";

import { call, NEEDS, ok, requires } from "./build";

// E11 SOW edit + export: an edit saves a new version; PDF, DOCX and Markdown open.
// E12 Approval gate: no Workflow (so no breakdown) before approval, one after it.
test.beforeAll(({ baseURL }) => {
  if (!process.env.E2E_BUILD_STACK) return; // every test skips, naming it
  guard(baseURL);
});

type Tiptap = { type: string; content?: Tiptap[]; text?: string };

test("E15.2 E11 a SOW edit is a new version; PDF, DOCX and MD export open", async ({ browser }) => {
  requires(NEEDS.build);
  test.setTimeout(30 * 60_000);
  const fde = await signedIn(browser, "fde", USERS.fdeA);
  const admin = await signedIn(browser, "admin", USERS.adminA);
  const project = await newProject(admin, "E11 SOW edit", USERS.fdeA);
  try {
    await knowledgeReady(fde, project);
    let overview: SowOverview | undefined;
    await expect
      .poll(
        async () => {
          overview = await ok<SowOverview>(fde, "GET", `/projects/${project}/sow`);
          return overview.current?.status ?? "NONE";
        },
        { timeout: 10 * 60_000, intervals: [5_000, 10_000] },
      )
      .toMatch(/^(GENERATED|IN_REVIEW)$/);
    const base = overview!.current!.version;
    const first = await call<SowVersionDetail>(
      fde,
      "GET",
      `/projects/${project}/sow/versions/${base}`,
    );
    const doc = structuredClone(first.body.content_tiptap) as Tiptap;
    doc.content = [
      ...(doc.content ?? []),
      {
        type: "paragraph",
        content: [{ type: "text", text: "E2E edit: the FDE added a sentence." }],
      },
    ];
    const saved = await ok<SowVersionSummary>(
      fde,
      "POST",
      `/projects/${project}/sow/versions`,
      { content_tiptap: doc, base_version: base },
      { "If-Match": first.headers["etag"] ?? "" },
    );
    expect(saved.version, "an edit is a new version").toBe(base + 1);
    expect(saved.parent_version).toBe(base);
    expect(saved.source).toBe("EDITED");

    const origin = new URL(fde.url()).origin;
    const opens: Record<string, (b: Buffer) => boolean> = {
      pdf: (b) => b.subarray(0, 5).toString() === "%PDF-",
      docx: (b) => b.subarray(0, 2).toString() === "PK",
      md: (b) => b.toString("utf-8").includes("E2E edit: the FDE added a sentence."),
    };
    for (const [format, opensAs] of Object.entries(opens)) {
      const r = await call(
        fde,
        "GET",
        `/projects/${project}/sow/versions/${saved.version}/export?format=${format}`,
      );
      expect(r.status, `${format} export redirects to a signed URL`).toBe(302);
      const file = await fde.request.get(new URL(r.headers["location"]!, origin).toString());
      expect(file.status(), `${format} download`).toBe(200);
      expect(opensAs(await file.body()), `${format} opens`).toBe(true);
    }
  } finally {
    await archive(admin, project);
  }
});

test("E15.2 E12 no Workflow before the SOW is approved; one starts after it", async ({
  browser,
}) => {
  requires(NEEDS.build);
  test.setTimeout(30 * 60_000);
  const fde = await signedIn(browser, "fde", USERS.fdeA);
  const admin = await signedIn(browser, "admin", USERS.adminA);
  const project = await newProject(admin, "E12 approval gate", USERS.fdeA);
  try {
    await knowledgeReady(fde, project);
    let overview: SowOverview | undefined;
    await expect
      .poll(
        async () => {
          overview = await ok<SowOverview>(fde, "GET", `/projects/${project}/sow`);
          return overview.current?.status ?? "NONE";
        },
        { timeout: 10 * 60_000, intervals: [5_000, 10_000] },
      )
      .toMatch(/^(GENERATED|IN_REVIEW)$/);
    const version = overview!.current!.version;
    const before = await ok<{ items: WorkflowSummary[] }>(
      fde,
      "GET",
      `/projects/${project}/workflows`,
    );
    expect(before.items, "breakdown is blocked before approval").toEqual([]);

    const detail = await ok<SowVersionDetail>(
      fde,
      "GET",
      `/projects/${project}/sow/versions/${version}`,
    );
    const wrong = await call(fde, "POST", `/projects/${project}/sow/versions/${version}/approve`, {
      sha256: "0".repeat(64),
    });
    expect(
      wrong.status,
      "approving a hash the FDE did not review is refused",
    ).toBeGreaterThanOrEqual(400);
    expect(
      (await ok<{ items: WorkflowSummary[] }>(fde, "GET", `/projects/${project}/workflows`)).items,
      "a refused approval starts nothing",
    ).toEqual([]);

    await ok(fde, "POST", `/projects/${project}/sow/versions/${version}/approve`, {
      sha256: detail.sha256,
    });
    await expect
      .poll(
        async () =>
          (await ok<{ items: WorkflowSummary[] }>(fde, "GET", `/projects/${project}/workflows`))
            .items.length,
        { timeout: 10 * 60_000, intervals: [5_000, 10_000] },
      )
      .toBeGreaterThan(0);
  } finally {
    await archive(admin, project);
  }
});
