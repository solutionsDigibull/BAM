import { expect, test, type Page, type Request, type Route } from "@playwright/test";

import sample from "./fixtures/sow-ms01.json" with { type: "json" };

// SOW screen (E6.5), hosted by the workbench Scope screen (#716). The SOW API is faked at the proxy by one stateful handler; the editor (TipTap),
// panels and dialogs are real. The document is the server's own TipTap for the MS01.1 fixture.
const PROJECT = "0190f3a2-7b1c-7d4e-8f00-000000000001";
const API = "**/api/proxy/api/v1";
const SOW_ID = "0190f3a2-7b1c-7d4e-8f00-00000000a0a1";
const KV = "0190f3a2-7b1c-7d4e-8f00-00000000c0a1";
const json = (route: Route, body: unknown, status = 200, headers: Record<string, string> = {}) =>
  route.fulfill({ status, contentType: "application/json", body: JSON.stringify(body), headers });
const problem = (route: Route, status: number, code: string, detail = "") =>
  route.fulfill({
    status,
    contentType: "application/problem+json",
    body: JSON.stringify({ title: code, status, code, detail, errors: [], correlation_id: "c" }),
  });

const project = (pipeline_state = "SOW_REVIEW") => ({
  id: PROJECT,
  tenant_id: "0190f3a2-7b1c-7d4e-8f00-0000000000aa",
  name: "EMS RFQ costing",
  client_name: null,
  description: null,
  context_notes: null,
  status: "ACTIVE",
  pipeline_state,
  row_version: 1,
  created_at: "2026-10-01T10:00:00Z",
  updated_at: "2026-10-02T10:00:00Z",
});

type Version = {
  id: string;
  version: number;
  status: string;
  source: string;
  sha256: string | null;
  parent_version: number | null;
  knowledge_version_id: string;
  error_reason: string | null;
  author: string | null;
  created_at: string;
};

const summary = (n: number, status = "IN_REVIEW", extra: Partial<Version> = {}): Version => ({
  id: `0190f3a2-7b1c-7d4e-8f00-0000000001${String(n).padStart(2, "0")}`,
  version: n,
  status,
  source: n === 1 ? "GENERATED" : "EDITED",
  sha256: status === "GENERATION_FAILED" ? null : `${n}`.repeat(64).slice(0, 64),
  parent_version: n > 1 ? n - 1 : null,
  knowledge_version_id: KV,
  error_reason: null,
  author: n > 1 ? "fde" : null,
  created_at: `2026-10-2${n % 10}T10:00:00Z`,
  ...extra,
});

type Fake = {
  versions: Version[];
  etag: number;
  pipeline: string;
  save: "ok" | "conflict" | "locked" | "expired";
  saves: { body: Record<string, unknown>; ifMatch: string | null }[];
  regenerates: Record<string, unknown>[];
  diff?: unknown;
  afterRegenerate?: () => void;
  sourceDeleted?: boolean;
  // E7.3: how POST /versions/{v}/approve answers, and what it was sent
  approve: "ok" | "stale" | "down" | "not_waiting";
  approvals: { version: number; body: Record<string, unknown> }[];
  approveDelayMs?: number;
  // E7.3 scope change: POST /new-version {reason} and GET /versions/{v}/impact
  newVersions: Record<string, unknown>[];
  impact?: unknown;
  impactAsked: number[];
};

const fake = (versions: Version[], more: Partial<Fake> = {}): Fake => ({
  versions,
  etag: 1,
  pipeline: "SOW_REVIEW",
  save: "ok",
  saves: [],
  regenerates: [],
  approve: "ok",
  approvals: [],
  newVersions: [],
  impactAsked: [],
  ...more,
});

const current = (f: Fake) => [...f.versions].sort((a, b) => b.version - a.version)[0]!;

async function serve(page: Page, f: Fake) {
  // Shared shell reads (including the inbox) stay in the fixture boundary too.
  await page.route(`${API}/**`, (route) =>
    route.request().method() === "GET"
      ? json(route, { items: [], next_cursor: null })
      : problem(route, 404, "UNEXPECTED_MUTATION"),
  );
  await page.route(`${API}/projects`, (r) => json(r, { items: [project(f.pipeline)] }));
  // The Scope screen of the workbench hosts the SOW screen (#716); the workbench reads these to open.
  await page.route(`${API}/projects/${PROJECT}/documents**`, (r) =>
    json(r, { items: [], next_cursor: null }),
  );
  await page.route(`${API}/projects/${PROJECT}/pipeline`, (r) =>
    json(r, {
      state: f.pipeline,
      steps: [],
      counts: { uploaded: 1, parsed: 1, rejected: 0, failed: 0 },
    }),
  );
  await page.route(`${API}/projects/${PROJECT}/knowledge`, (r) => json(r, { versions: [] }));
  await page.route(`${API}/projects/${PROJECT}/workflows`, (r) => json(r, { items: [] }));
  await page.route(`${API}/projects/${PROJECT}/sow**`, async (route) => {
    const req = route.request();
    const path = new URL(req.url()).pathname.split(`/projects/${PROJECT}/sow`)[1] ?? "";
    if (path === "" && req.method() === "GET") {
      const c = current(f);
      return json(route, {
        sow_id: SOW_ID,
        current: c,
        approved: f.versions.find((v) => v.status === "APPROVED") ?? null,
        etag: `"${f.etag}"`,
      });
    }
    if (path === "/versions" && req.method() === "GET")
      return json(route, { items: [...f.versions].sort((a, b) => b.version - a.version) });
    if (path === "/versions" && req.method() === "POST") {
      f.saves.push({ body: req.postDataJSON(), ifMatch: req.headers()["if-match"] ?? null });
      if (f.save === "locked") return problem(route, 423, "SOW_LOCKED", "approved");
      if (f.save === "expired") return problem(route, 401, "UNAUTHENTICATED", "session expired");
      if (f.save === "conflict") {
        f.versions.push(summary(current(f).version + 1));
        f.etag += 1;
        return problem(route, 409, "SOW_VERSION_CONFLICT", "newer version");
      }
      const next = summary(current(f).version + 1);
      f.versions.push(next);
      f.etag += 1;
      return json(route, next, 201, { etag: `"${f.etag}"` });
    }
    if (path === "/regenerate" && req.method() === "POST") {
      f.regenerates.push(req.postDataJSON() ?? {});
      f.afterRegenerate?.();
      return json(route, { run: { id: "run-1", type: "SowRegenerate", state: "RUNNING" } }, 202);
    }
    const approve = /^\/versions\/(\d+)\/approve$/.exec(path);
    if (approve && req.method() === "POST") {
      const n = Number(approve[1]);
      f.approvals.push({ version: n, body: req.postDataJSON() });
      if (f.approveDelayMs) await new Promise((r) => setTimeout(r, f.approveDelayMs));
      if (f.approve === "down")
        return problem(route, 503, "ORCHESTRATOR_UNAVAILABLE", "Temporal is unavailable");
      if (f.approve === "not_waiting")
        return problem(route, 409, "PIPELINE_NOT_WAITING", "not waiting for an approval");
      if (f.approve === "stale") {
        f.versions.push(summary(current(f).version + 1)); // another session saved first
        return problem(route, 409, "SOW_STALE", "the SOW changed");
      }
      const v = f.versions.find((x) => x.version === n)!;
      v.status = "APPROVED";
      f.pipeline = "SOW_APPROVED";
      return json(route, {
        version: n,
        status: "APPROVED",
        is_locked: true,
        approved_at: "2026-10-23T09:30:00Z",
        approved_by: "fde",
        sha256: v.sha256,
      });
    }
    if (path === "/new-version" && req.method() === "POST") {
      f.newVersions.push(req.postDataJSON());
      const approved = f.versions.find((v) => v.status === "APPROVED");
      if (!approved) return problem(route, 409, "NO_APPROVED_SOW", "nothing approved");
      if (current(f) !== approved) return problem(route, 409, "DRAFT_EXISTS", "a draft is open");
      const draft = summary(approved.version + 1, "IN_REVIEW", {
        sha256: approved.sha256,
        parent_version: approved.version,
      });
      f.versions.push(draft);
      f.pipeline = "SOW_REVIEW";
      f.etag += 1;
      return json(route, draft, 201, { etag: `"${f.etag}"` });
    }
    const impact = /^\/versions\/(\d+)\/impact$/.exec(path);
    if (impact) {
      f.impactAsked.push(Number(impact[1]));
      return json(route, f.impact);
    }
    const diff = /^\/versions\/(\d+)\/diff\/(\d+)$/.exec(path);
    if (diff) return json(route, f.diff ?? { version: 1, other: 2, sections: [] });
    const cite = /^\/versions\/(\d+)\/citations\/([^/]+)$/.exec(path);
    if (cite)
      return json(route, {
        okf_ref_id: decodeURIComponent(cite[2]!),
        kind: "chunk",
        document_version_id: "0190f3a2-7b1c-7d4e-8f00-00000000d0c1",
        title: f.sourceDeleted ? null : "RFQ cables.pdf",
        location: { page: 3, line: 12 },
        passage: "The Planner approves every quote above 5000 EUR.",
        truncated: false,
        source_available: !f.sourceDeleted,
      });
    const one = /^\/versions\/(\d+)$/.exec(path);
    if (one) {
      const v = f.versions.find((x) => x.version === Number(one[1]));
      if (!v) return problem(route, 404, "NOT_FOUND");
      const failed = v.status === "GENERATION_FAILED";
      return json(route, {
        ...v,
        content_tiptap: failed ? null : sample.content_tiptap,
        structured: failed ? null : sample.structured,
        citations: [],
      });
    }
    return problem(route, 404, "NOT_FOUND");
  });
}

async function open(page: Page, baseURL: string, f: Fake) {
  await page.addInitScript(() => localStorage.setItem("bam-pane-hint-v1", "done"));
  await page.context().addCookies([{ name: "sbam_dev_roles", value: "sbam-fde", url: baseURL }]);
  await serve(page, f);
  await page.goto("about:blank"); // a second open() in one test must reload, not just change the hash
  await page.goto(`/projects/${PROJECT}/workbench#/workbench/sow`);
  await expect(page.getByTestId("sow-screen")).toBeVisible({ timeout: 30_000 }); // first compile
}

const editor = (page: Page) => page.getByTestId("sow-editor");
const mutations = (requests: Request[]) =>
  requests.filter((r) => r.url().includes("/api/proxy/") && r.method() !== "GET");

test("e6_5_t716 the old /sow#feature link lands on the workbench Scope screen at that feature", async ({
  page,
  baseURL,
}) => {
  await open(page, baseURL!, fake([summary(1)])); // the first compile of the workbench page happens here
  await page.goto(`/projects/${PROJECT}/sow#M-ACCESS`);
  await expect(page.getByTestId("sow-screen")).toBeVisible({ timeout: 30_000 });
  expect(page.url()).toContain(`/projects/${PROJECT}/workbench?cite=M-ACCESS#/workbench/sow`);
  await expect(page.getByTestId("sow-screen")).toHaveAttribute("data-focused-feature", "M-ACCESS", {
    timeout: 15_000,
  });
  await expect(page.locator('article[data-item="M-ACCESS"]')).toBeInViewport();
});

test("e6_5_t01 save creates a new version shown in the list", async ({ page, baseURL }) => {
  const f = fake([summary(1)]);
  await open(page, baseURL!, f);
  await expect(page.getByRole("heading", { name: "SOW v1" })).toBeVisible();
  await page.getByText("OTP sign-in with device limits").click();
  await page.keyboard.press("End");
  await page.keyboard.type(" for every investor");
  await expect(page.getByText("Unsaved changes")).toBeVisible();
  await page.getByRole("button", { name: "Save" }).click();
  await expect(page.getByText("Saved as v2")).toBeVisible();
  await expect(page.getByRole("heading", { name: "SOW v2" })).toBeVisible();
  await expect(page.getByRole("tab", { name: "Versions (2)" })).toBeVisible();
  const [sent] = f.saves;
  expect(sent?.ifMatch).toBe('"1"');
  expect(sent?.body.base_version).toBe(1);
  expect(JSON.stringify(sent?.body.content_tiptap)).toContain("for every investor");
});

test("e6_5_t02 an approved version is read-only; a 423 on save locks the editor", async ({
  page,
  baseURL,
}) => {
  await open(page, baseURL!, fake([summary(1, "APPROVED")]));
  await expect(page.getByTestId("sow-locked")).toContainText("Approved");
  await expect(editor(page)).toHaveAttribute("contenteditable", "false");
  await expect(page.getByRole("button", { name: "Save" })).toBeDisabled();
  await expect(page.getByRole("button", { name: "Create new version" })).toBeVisible();

  await page.unrouteAll({ behavior: "ignoreErrors" });
  const f = fake([summary(1)], { save: "locked" });
  await open(page, baseURL!, f);
  await page.getByText("OTP sign-in with device limits").click();
  await page.keyboard.type("x");
  await page.getByRole("button", { name: "Save" }).click();
  await expect(page.getByTestId("sow-locked")).toBeVisible();
  await expect(editor(page)).toHaveAttribute("contenteditable", "false");
  await expect(page.getByRole("button", { name: "Create new version" })).toBeVisible();
});

test("e6_5_t03 a concurrent save shows the conflict with its diff and loses nothing", async ({
  page,
  baseURL,
}) => {
  const f = fake([summary(1)], {
    save: "conflict",
    diff: {
      version: 1,
      other: 2,
      sections: [
        {
          section_id: "scope",
          change: "MODIFIED",
          items: [{ id: "in_scope", change: "MODIFIED" }],
        },
      ],
    },
  });
  await open(page, baseURL!, f);
  await page.getByText("OTP sign-in with device limits").click();
  await page.keyboard.press("End");
  await page.keyboard.type(" mine");
  await page.getByRole("button", { name: "Save" }).click();
  const dialog = page.getByRole("dialog", { name: "Someone saved a newer version" });
  await expect(dialog).toBeVisible();
  await expect(dialog.locator('[data-change="MODIFIED"]')).toBeVisible();
  await expect(editor(page)).toContainText("mine"); // the draft is still there
  await expect(dialog.getByRole("button", { name: "Copy my edits" })).toBeVisible();
  await dialog.getByRole("button", { name: "Reload v2" }).click();
  await expect(page.getByRole("heading", { name: "SOW v2" })).toBeVisible();
  expect(f.versions).toHaveLength(2); // nothing was overwritten
});

test("e6_5_t04 a template heading cannot be deleted; its content stays editable", async ({
  page,
  baseURL,
}) => {
  await open(page, baseURL!, fake([summary(1)]));
  const heading = editor(page).locator('section[data-section="scope"] > h2');
  await heading.click({ clickCount: 3 });
  await page.keyboard.press("Delete");
  await page.keyboard.press("Backspace");
  await expect(heading).toHaveText("Scope");
  await expect(page.getByText("Unsaved changes")).toHaveCount(0);
  await page.getByText("OTP sign-in with device limits").click();
  await page.keyboard.press("End");
  await page.keyboard.type(" edited");
  await expect(editor(page)).toContainText("OTP sign-in with device limits edited");
});

test("e6_5_t05 a citation opens its source in the side panel", async ({ page, baseURL }) => {
  await open(page, baseURL!, fake([summary(1)]));
  await editor(page).locator(".sow-cite").nth(2).click();
  const panel = page.getByTestId("citation-detail");
  await expect(panel).toContainText("[3]");
  await expect(panel).toContainText("RFQ cables.pdf");
  await expect(panel).toContainText("page 3, line 12");
  await expect(page.getByTestId("citation-passage")).toContainText("approves every quote");
  const source = panel.getByRole("link", { name: "Open source" });
  await expect(source).toHaveAttribute("href", /\/sow\/versions\/1\/citations\/.+\/source$/);
});

test("e6_5_t06 a failed generation offers Regenerate with a hint, then shows progress", async ({
  page,
  baseURL,
}) => {
  const f = fake([summary(1, "GENERATION_FAILED", { error_reason: "SCHEMA_INVALID" })]);
  f.afterRegenerate = () => {
    f.pipeline = "SOW_GENERATING";
    setTimeout(() => {
      f.versions.push(summary(2, "GENERATED"));
      f.pipeline = "SOW_REVIEW";
    }, 1500);
  };
  await open(page, baseURL!, f);
  await expect(page.getByTestId("sow-failed")).toContainText("SCHEMA_INVALID");
  await page.getByTestId("sow-failed").getByRole("button", { name: "Regenerate" }).click();
  await page.getByLabel("Hint").fill("Add a QA module");
  await page.getByRole("dialog").getByRole("button", { name: "Regenerate" }).click();
  await expect(page.getByTestId("sow-generating").first()).toBeVisible();
  expect(f.regenerates).toEqual([{ hint: "Add a QA module" }]);
  await expect(page.getByText("v2 is ready.")).toBeVisible({ timeout: 15_000 });
  await expect(page.getByRole("heading", { name: "SOW v2" })).toBeVisible();
});

test("e6_5_t07 pasted HTML with script and img is stripped before saving", async ({
  page,
  baseURL,
}) => {
  const f = fake([summary(1)]);
  await open(page, baseURL!, f);
  const errors: string[] = [];
  page.on("dialog", (d) => {
    errors.push(d.message());
    void d.dismiss();
  });
  await page.getByText("OTP sign-in with device limits").click();
  await page.keyboard.press("End");
  await editor(page).evaluate((el) => {
    const data = new DataTransfer();
    data.setData(
      "text/html",
      '<img src=x onerror="alert(1)"><script>alert(2)</script><iframe src="http://evil"></iframe> pasted',
    );
    el.dispatchEvent(new ClipboardEvent("paste", { clipboardData: data, bubbles: true }));
  });
  await expect(editor(page)).toContainText("pasted");
  await page.getByRole("button", { name: "Save" }).click();
  await expect(page.getByText("Saved as v2")).toBeVisible();
  const saved = JSON.stringify(f.saves[0]?.body.content_tiptap);
  for (const bad of ["script", "iframe", "onerror", "alert(", "evil", '"image"']) {
    expect(saved).not.toContain(bad);
  }
  expect(errors).toEqual([]); // nothing executed
});

test("e6_5_t08 compare shows section badges from the API diff", async ({ page, baseURL }) => {
  const f = fake([summary(1, "SUPERSEDED"), summary(2), summary(3)], {
    diff: {
      version: 1,
      other: 3,
      sections: [
        { section_id: "overview", change: "UNCHANGED", items: [] },
        {
          section_id: "features",
          change: "MODIFIED",
          items: [{ id: "F-ACCESS-1", change: "MODIFIED" }],
        },
      ],
    },
  });
  const requests: Request[] = [];
  page.on("request", (r) => requests.push(r));
  await open(page, baseURL!, f);
  await page.getByRole("button", { name: "Compare" }).click();
  const drawer = page.getByTestId("sow-diff");
  await expect(drawer.locator('[data-section="features"] [data-change="MODIFIED"]')).toBeVisible();
  await expect(drawer.locator('[data-item="F-ACCESS-1"]')).toContainText("MODIFIED");
  await expect(drawer.locator('[data-section="overview"] [data-change="UNCHANGED"]')).toBeVisible();
  expect(requests.some((r) => r.url().endsWith("/sow/versions/1/diff/3"))).toBe(true);
  expect(mutations(requests)).toEqual([]);
});

test("e6_5 an expired session keeps the draft: sign in again, restore, save", async ({
  page,
  baseURL,
}) => {
  const f = fake([summary(1)], { save: "expired" });
  await open(page, baseURL!, f);
  await page.getByText("OTP sign-in with device limits").click();
  await page.keyboard.press("End");
  await page.keyboard.type(" kept across sign-in");
  page.once("dialog", (d) => void d.accept()); // the browser's leave-page prompt, if any
  await page.getByRole("button", { name: "Save" }).click();
  await expect(page).toHaveURL(/\/login(\?|$)/); // the unified login (M8)
  f.save = "ok";
  await page.context().addCookies([{ name: "sbam_dev_roles", value: "sbam-fde", url: baseURL! }]);
  await page.goto(`/projects/${PROJECT}/workbench#/workbench/sow`); // signed in again
  const banner = page.getByTestId("sow-restore");
  await expect(banner).toContainText("unsaved edits to v1");
  await banner.getByRole("button", { name: "Restore my edits" }).click();
  await expect(editor(page)).toContainText("kept across sign-in");
  await page.getByRole("button", { name: "Save" }).click();
  await expect(page.getByText("Saved as v2")).toBeVisible();
  expect(JSON.stringify(f.saves.at(-1)?.body.content_tiptap)).toContain("kept across sign-in");
});

test("sow_ownership restores the same actor's draft and removes it when another context signs in", async ({
  page,
  baseURL,
}, info) => {
  const f = fake([summary(1)]);
  await open(page, baseURL!, f);
  await page.getByText("OTP sign-in with device limits").click();
  await page.keyboard.press("End");
  await page.keyboard.type(" private unsaved note");
  await expect(page.getByText("Unsaved changes")).toBeVisible();
  await expect
    .poll(() =>
      page.evaluate(
        () =>
          Object.keys(sessionStorage).filter(
            (key) => key.startsWith("sbam.private-draft.v1.") && key.includes(":sow:"),
          ).length,
      ),
    )
    .toBe(1);
  page.on("dialog", (dialog) => void dialog.accept());
  await page.reload();
  const restore = page.getByTestId("sow-restore");
  await expect(restore).toBeVisible();
  await restore.getByRole("button", { name: "Restore my edits", exact: true }).click();
  await expect(editor(page)).toContainText("private unsaved note");
  const restoredSave = page
    .getByTestId("sow-screen")
    .getByRole("button", { name: "Save", exact: true });
  await expect(restoredSave).toBeEnabled();
  await restoredSave.evaluate((element) =>
    Promise.all(element.getAnimations().map((animation) => animation.finished)),
  );
  const assertSaveContrast = async () => {
    await restoredSave.evaluate((element) =>
      Promise.all(element.getAnimations().map((animation) => animation.finished)),
    );
    const ratio = await restoredSave.evaluate((element) => {
      const luminance = (color: string) => {
        const [r, g, b] = color
          .match(/[\d.]+/g)!
          .slice(0, 3)
          .map(Number)
          .map((value) => {
            const c = value / 255;
            return c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
          }) as [number, number, number];
        return r * 0.2126 + g * 0.7152 + b * 0.0722;
      };
      const style = getComputedStyle(element);
      const text = luminance(style.color),
        background = luminance(style.backgroundColor);
      return (Math.max(text, background) + 0.05) / (Math.min(text, background) + 0.05);
    });
    expect(ratio).toBeGreaterThanOrEqual(4.5);
  };
  await assertSaveContrast();
  await page.screenshot({ path: info.outputPath("sow-same-owner-restored.png"), fullPage: false });
  await page.getByRole("button", { name: "Switch to dark theme", exact: true }).click();
  await assertSaveContrast();
  await expect(page.getByRole("button", { name: /^Notifications/ })).toHaveCSS(
    "color",
    "rgb(230, 237, 247)",
  );
  await page.screenshot({
    path: info.outputPath("sow-same-owner-restored-dark.png"),
    fullPage: false,
  });
  await restoredSave.click();
  await expect(page.getByRole("heading", { name: "SOW v2", exact: true })).toBeVisible();
  expect(f.saves).toHaveLength(1);
  expect(JSON.stringify(f.saves[0]!.body.content_tiptap)).toContain("private unsaved note");
  await page.getByText("OTP sign-in with device limits").click();
  await page.keyboard.press("End");
  await page.keyboard.type(" second private draft");
  await expect(page.getByText("Unsaved changes")).toBeVisible();
  await expect
    .poll(() =>
      page.evaluate(
        () =>
          Object.keys(sessionStorage).filter(
            (key) => key.startsWith("sbam.private-draft.v1.") && key.includes(":sow:"),
          ).length,
      ),
    )
    .toBe(1);
  // This local-only role switch changes the server's development owner. Real actor/tenant derivation is unit-tested.
  await page.context().addCookies([{ name: "sbam_dev_roles", value: "sbam-admin", url: baseURL! }]);
  await page.goto("/admin/projects");
  await expect
    .poll(() =>
      page.evaluate(
        () =>
          Object.keys(sessionStorage).filter(
            (key) => key.startsWith("sbam.private-draft.v1.") && key.includes(":sow:"),
          ).length,
      ),
    )
    .toBe(0);
  await page.context().addCookies([{ name: "sbam_dev_roles", value: "sbam-fde", url: baseURL! }]);
  await page.goto(`/projects/${PROJECT}/workbench#/workbench/sow`);
  await expect(page.getByTestId("sow-screen")).toBeVisible();
  await expect(page.getByRole("heading", { name: "SOW v2", exact: true })).toBeVisible();
  await expect(restore).toHaveCount(0);
  await expect(editor(page)).not.toContainText("second private draft");
  expect(f.saves).toHaveLength(1);
  await page.screenshot({
    path: info.outputPath("sow-foreign-owner-not-restored.png"),
    fullPage: false,
  });
});

test("sow_private_boot removes unowned workbench data while keeping visual preferences", async ({
  page,
  baseURL,
}, info) => {
  await page.setViewportSize({ width: 390, height: 900 });
  await page.addInitScript(() => {
    localStorage.setItem("bam-fde-goals", "unowned private goal");
    localStorage.setItem(
      "bam-improvement-notes",
      JSON.stringify([{ id: "legacy", text: "unowned private note", at: "2026-12-13" }]),
    );
    localStorage.setItem("bam-template-runs", "[]");
    localStorage.setItem("bullm-bam.tracker16.v1", "{}");
    localStorage.setItem("bam-theme", "light");
  });
  await open(page, baseURL!, fake([summary(1)]));
  await expect(page.getByRole("heading", { name: "SOW v1", exact: true })).toBeVisible();
  expect(
    await page.evaluate(() =>
      ["bam-fde-goals", "bam-improvement-notes", "bam-template-runs", "bullm-bam.tracker16.v1"].map(
        (key) => localStorage.getItem(key),
      ),
    ),
  ).toEqual([null, null, null, null]);
  expect(await page.evaluate(() => localStorage.getItem("bam-theme"))).toBe("light");
  await expect(page.getByText("unowned private goal", { exact: true })).toHaveCount(0);
  await expect(page.getByText("unowned private note", { exact: true })).toHaveCount(0);
  await page.screenshot({
    path: info.outputPath("workbench-private-context-390.png"),
    fullPage: false,
  });
});

test("e6_5 a list of 150 versions is virtualized", async ({ page, baseURL }) => {
  const many = Array.from({ length: 150 }, (_, i) =>
    summary(i + 1, i === 149 ? "IN_REVIEW" : "SUPERSEDED"),
  );
  await open(page, baseURL!, fake(many));
  await page.getByRole("tab", { name: "Versions (150)" }).click();
  const rows = page.getByTestId("sow-versions").locator(".ant-table-row");
  await expect(rows.first()).toBeVisible();
  expect(await rows.count()).toBeLessThan(60); // only what fits on screen is rendered
  await rows.nth(1).click();
  await expect(page.getByRole("heading", { name: "SOW v149" })).toBeVisible();
});

test("e6_5 a citation whose document was deleted says so", async ({ page, baseURL }) => {
  await open(page, baseURL!, fake([summary(1)], { sourceDeleted: true }));
  await editor(page).locator(".sow-cite").first().click();
  const panel = page.getByTestId("citation-detail");
  await expect(panel).toContainText("Source deleted");
  await expect(page.getByTestId("citation-passage")).toContainText("approves every quote");
  await expect(panel.getByRole("link", { name: "Open source" })).toHaveCount(0);
});

// ---- E7.3 approval: POST /versions/{v}/approve {sha256} (E7.1) -------------------------------------

const approveButton = (page: Page) => page.getByRole("button", { name: "Approve", exact: true });
const confirmButton = (page: Page) => page.getByRole("button", { name: "Confirm approval" });

test("e7_3_t01 approve: the dialog shows the hash, then the banner and a locked editor", async ({
  page,
  baseURL,
}) => {
  const f = fake([summary(1)]);
  await open(page, baseURL!, f);
  await approveButton(page).click();
  const dialog = page.getByRole("dialog", { name: "Approve SOW v1?" });
  await expect(dialog).toBeVisible();
  await expect(dialog.getByText("11111111")).toBeVisible(); // the short hash, with a copy button
  await confirmButton(page).click();
  await expect(page.getByText("SOW v1 approved.")).toBeVisible();
  await expect(page.getByTestId("sow-locked")).toContainText("Approved");
  await expect(page.getByTestId("sow-approval")).toContainText("v1 approved by fde");
  await expect(page.getByTestId("sow-screen").locator('[data-status="APPROVED"]')).toHaveText(
    "Approved",
  );
  await expect(editor(page)).toHaveAttribute("contenteditable", "false");
  await expect(approveButton(page)).toHaveCount(0);
  expect(f.approvals).toEqual([{ version: 1, body: { sha256: "1".repeat(64) } }]);
  expect(f.pipeline).toBe("SOW_APPROVED");
});

test("e7_3_t02 a stale approval asks to reload and approves nothing", async ({ page, baseURL }) => {
  const f = fake([summary(1)], { approve: "stale" });
  await open(page, baseURL!, f);
  await approveButton(page).click();
  await confirmButton(page).click();
  const stale = page.getByRole("dialog", { name: "A newer version exists" });
  await expect(stale).toContainText("v1 was not approved");
  expect(f.approvals).toHaveLength(1); // never retried with another hash
  await stale.getByRole("button", { name: "Reload" }).click();
  await expect(page.getByRole("heading", { name: "SOW v2" })).toBeVisible();
  await expect(page.getByTestId("sow-locked")).toHaveCount(0);
  expect(f.approvals).toHaveLength(1);
});

test("e7_3_t04 cancel sends nothing", async ({ page, baseURL }) => {
  const f = fake([summary(1)]);
  const requests: Request[] = [];
  page.on("request", (r) => requests.push(r));
  await open(page, baseURL!, f);
  await approveButton(page).click();
  const dialog = page.getByRole("dialog", { name: "Approve SOW v1?" });
  await dialog.getByRole("button", { name: "Cancel" }).click();
  await expect(dialog).toHaveCount(0);
  expect(mutations(requests)).toEqual([]);
  await expect(approveButton(page)).toBeEnabled();
});

test("e7_3_t05 a double click on confirm sends one approval", async ({ page, baseURL }) => {
  const f = fake([summary(1)], { approveDelayMs: 600 });
  await open(page, baseURL!, f);
  await approveButton(page).click();
  await confirmButton(page).dblclick();
  // the answer is delayed 600 ms; the rest of the budget is the runner's, not the page's
  await expect(page.getByText("SOW v1 approved.")).toBeVisible({ timeout: 20_000 });
  expect(f.approvals).toHaveLength(1);
});

test("e7_3_t06 orchestrator down: a toast, the version stays in review, Approve comes back", async ({
  page,
  baseURL,
}) => {
  const f = fake([summary(1)], { approve: "down" });
  await open(page, baseURL!, f);
  await approveButton(page).click();
  await confirmButton(page).click();
  await expect(page.getByText("Orchestrator unavailable, try again.")).toBeVisible();
  await expect(page.getByTestId("sow-locked")).toHaveCount(0);
  await expect(approveButton(page)).toBeEnabled();
  expect(f.versions[0]!.status).toBe("IN_REVIEW");
});

test("e7_3_t07 an admin on the FDE route gets the forbidden screen and no Approve", async ({
  page,
  baseURL,
}) => {
  await page.context().addCookies([{ name: "sbam_dev_roles", value: "sbam-admin", url: baseURL! }]);
  await serve(page, fake([summary(1)]));
  await page.goto(`/projects/${PROJECT}/workbench#/workbench/sow`);
  await expect(page.getByText(/not allowed|forbidden|403/i).first()).toBeVisible({
    timeout: 30_000,
  });
  await expect(approveButton(page)).toHaveCount(0);
});

test("e7_3 unsaved edits: Approve asks to save first", async ({ page, baseURL }) => {
  const f = fake([summary(1)]);
  await open(page, baseURL!, f);
  await page.getByText("OTP sign-in with device limits").click();
  await page.keyboard.type(" x");
  await approveButton(page).click();
  await expect(
    page.getByText("Save your edits first: approval signs off a saved version."),
  ).toBeVisible();
  await page.getByRole("button", { name: "Save now" }).click();
  await expect(page.getByText("Saved as v2")).toBeVisible();
  expect(f.approvals).toEqual([]);
});

test("e7_3 only the latest version in review can be approved", async ({ page, baseURL }) => {
  const f = fake([summary(1), summary(2)]);
  await open(page, baseURL!, f);
  await expect(approveButton(page)).toBeEnabled(); // v2, the latest
  await page.getByRole("tab", { name: "Versions (2)" }).click();
  await page
    .getByTestId("sow-versions")
    .locator(".ant-table-row")
    .filter({ hasText: "v1" })
    .click();
  await expect(page.getByRole("heading", { name: "SOW v1" })).toBeVisible();
  await expect(approveButton(page)).toBeDisabled();
});

test("e7_3 a pipeline that isn't waiting says so", async ({ page, baseURL }) => {
  await open(page, baseURL!, fake([summary(1)], { approve: "not_waiting" }));
  await approveButton(page).click();
  await confirmButton(page).click();
  await expect(
    page.getByText("The pipeline is not waiting for an SOW approval right now."),
  ).toBeVisible();
});

// ---- E7.3 scope change: POST /new-version {reason}, GET /versions/{v}/impact (E7.2) ------------------

const approvedV3 = () => [
  summary(1, "SUPERSEDED"),
  summary(2, "SUPERSEDED"),
  summary(3, "APPROVED"),
];
const draftV4 = () => [...approvedV3(), summary(4, "IN_REVIEW", { parent_version: 3 })];
const impactOf = (subSkills: { skill_id: string; reason: string }[], more = {}) => ({
  version: 4,
  base_version: 3,
  changed_sections: [
    {
      section_id: "features",
      change: "MODIFIED",
      items: [{ id: "F-OTP", change: "MODIFIED" }],
    },
    { section_id: "overview", change: "UNCHANGED", items: [] },
  ],
  affected_macro_skills: [{ macro_category: "MS01", reason: "cites F-OTP" }],
  affected_sub_skills: subSkills,
  added_modules: [],
  reused_sub_skills_count: 12,
  ...more,
});
const twoAffected = [
  { skill_id: "MS01.2", reason: "cites F-OTP (MODIFIED)" },
  { skill_id: "MS01.4", reason: "cites F-OTP (MODIFIED)" },
];

test("e7_3_t03 the impact preview lists the API's affected Sub-Skills", async ({
  page,
  baseURL,
}) => {
  const f = fake(draftV4(), { impact: impactOf(twoAffected) });
  await open(page, baseURL!, f);
  await page.getByRole("tab", { name: "Impact" }).click();
  const panel = page.getByTestId("sow-impact");
  await expect(panel).toContainText("v4 against approved v3");
  await expect(panel).toContainText("2 Sub-Skills to rebuild, 1 Macro Skill affected, 12 reused");
  const ids = panel
    .getByTestId("impact-sub-skills")
    .locator(".ant-table-row .ant-table-cell:first-child"); // virtual rows are divs
  await expect(ids).toHaveText(["MS01.2", "MS01.4"]); // the same skill_ids as the API answer
  await expect(panel.locator('[data-item="F-OTP"]')).toBeVisible();
  await expect(panel.locator('[data-section="overview"]')).toHaveCount(0); // unchanged: not listed
  await expect(page.getByTestId("impact-macros")).toContainText("MS01");
  expect(f.impactAsked).toContain(4);
  // and the confirmation names the scope change before anything is signed
  await approveButton(page).click();
  await expect(page.getByTestId("approve-impact")).toContainText(
    "Scope change from v3: 2 Sub-Skills to rebuild",
  );
});

test("e7_3_t08 create new version: a reason, then v4 opens in the editor with its impact", async ({
  page,
  baseURL,
}) => {
  const f = fake(approvedV3(), { pipeline: "SOW_APPROVED", impact: impactOf([]) });
  await open(page, baseURL!, f);
  await expect(page.getByTestId("sow-locked")).toBeVisible();
  await page.getByRole("button", { name: "Create new version" }).click();
  const dialog = page.getByRole("dialog", { name: "Create a new version" });
  const create = dialog.getByRole("button", { name: "Create" });
  await expect(create).toBeEnabled();
  await create.click();
  await expect(dialog.getByLabel("Reason for the scope change")).toBeFocused();
  expect(f.newVersions).toEqual([]);
  const reason = dialog.getByLabel("Reason for the scope change");
  await reason.fill("x".repeat(501));
  await reason.blur();
  await expect(dialog.getByTestId("reason-problem")).toHaveText("At most 500 characters");
  await expect(create).toBeEnabled();
  await create.click();
  await expect(reason).toBeFocused();
  expect(f.newVersions).toEqual([]);
  await reason.fill("Add OTP device limits");
  await create.click();
  await expect(page.getByText("v4 created: edit it, then approve it.")).toBeVisible();
  expect(f.newVersions).toEqual([{ reason: "Add OTP device limits" }]);
  await expect(page.getByRole("heading", { name: "SOW v4" })).toBeVisible();
  await expect(page.getByTestId("sow-screen").locator('[data-status="IN_REVIEW"]')).toBeVisible();
  await expect(page.getByTestId("sow-locked")).toHaveCount(0);
  await expect(editor(page)).toHaveAttribute("contenteditable", "true");
  await expect(page.getByTestId("impact-none")).toHaveText("No Sub-Skills need rebuild");
});

for (const width of [1280, 390]) {
  test(`sow_recovery keeps scope-change reason and retry intent at ${width}px`, async ({
    page,
    baseURL,
  }, info) => {
    await page.setViewportSize({ width, height: 900 });
    const f = fake(approvedV3(), { pipeline: "SOW_APPROVED", impact: impactOf([]) });
    await open(page, baseURL!, f);
    const keys: (string | undefined)[] = [];
    let release: () => void = () => {};
    const gate = new Promise<void>((resolve) => {
      release = resolve;
    });
    await page.route(`${API}/projects/${PROJECT}/sow/new-version`, async (route) => {
      keys.push(route.request().headers()["idempotency-key"]);
      if (keys.length === 1) {
        await gate;
        return problem(route, 503, "TEMPORARY", "Scope service temporarily unavailable");
      }
      return route.fallback();
    });
    await page.getByRole("button", { name: "Create new version", exact: true }).click();
    const dialog = page.getByRole("dialog", { name: "Create a new version" });
    const reason = dialog.getByLabel("Reason for the scope change");
    await reason.fill("Add OTP device limits");
    const create = dialog.getByRole("button", { name: "Create", exact: true });
    await create.click();
    await expect(create).toBeDisabled();
    await expect(dialog.getByRole("button", { name: "Cancel", exact: true })).toBeDisabled();
    await expect(reason).toBeDisabled();
    await page.keyboard.press("Escape");
    await expect(dialog).toBeVisible();
    release();
    await expect(dialog.getByRole("alert")).toBeVisible();
    await expect(dialog.locator(".sow-action-error")).toBeFocused();
    const countBounds = await dialog.locator(".ant-input-data-count").boundingBox();
    const errorBounds = await dialog.getByRole("alert").boundingBox();
    expect(countBounds!.y + countBounds!.height).toBeLessThanOrEqual(errorBounds!.y);
    await expect(reason).toHaveValue("Add OTP device limits");
    await expect(create).toBeEnabled();
    expect(await dialog.evaluate((element) => getComputedStyle(element).fontFamily)).toMatch(
      /Inter|sans-serif/,
    );
    expect(
      await reason.evaluate((element) => parseFloat(getComputedStyle(element).fontSize)),
    ).toBeGreaterThanOrEqual(16);
    await page.screenshot({
      path: info.outputPath(`sow-reason-recovery-${width}.png`),
      fullPage: false,
      animations: "disabled",
    });
    await create.focus();
    await page.keyboard.press("Enter");
    await expect(dialog).not.toBeVisible();
    await expect(page.getByRole("heading", { name: "SOW v4" })).toBeVisible();
    expect(keys).toHaveLength(2);
    expect(keys[0]).toBeTruthy();
    expect(keys[1]).toBe(keys[0]);
    expect(f.newVersions).toEqual([{ reason: "Add OTP device limits" }]);
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(
      true,
    );
  });
}

test("sow_recovery retains the reviewed approval hash and key after an unavailable response", async ({
  page,
  baseURL,
}) => {
  const f = fake([summary(1)], { approve: "down" });
  await open(page, baseURL!, f);
  const keys: (string | undefined)[] = [];
  page.on("request", (request) => {
    if (request.method() === "POST" && request.url().endsWith("/approve"))
      keys.push(request.headers()["idempotency-key"]);
  });
  await approveButton(page).click();
  await confirmButton(page).click();
  const dialog = page.getByRole("dialog", { name: "Approve SOW v1?" });
  await expect(dialog.getByRole("alert")).toContainText("Orchestrator unavailable");
  await expect(confirmButton(page)).toBeEnabled();
  f.approve = "ok";
  await confirmButton(page).click();
  await expect(dialog).not.toBeVisible();
  expect(keys).toHaveLength(2);
  expect(keys[0]).toBeTruthy();
  expect(keys[1]).toBe(keys[0]);
  expect(f.approvals.map((approval) => approval.body)).toEqual([
    { sha256: summary(1).sha256 },
    { sha256: summary(1).sha256 },
  ]);
});

test("sow_recovery preserves a regeneration hint across an ambiguous failure", async ({
  page,
  baseURL,
}) => {
  const f = fake([summary(1)]);
  await open(page, baseURL!, f);
  const keys: (string | undefined)[] = [];
  await page.route(`${API}/projects/${PROJECT}/sow/regenerate`, (route) => {
    keys.push(route.request().headers()["idempotency-key"]);
    return keys.length <= 2
      ? problem(route, 503, "TEMPORARY", "Generation temporarily unavailable")
      : route.fallback();
  });
  await page.getByRole("button", { name: "Regenerate", exact: true }).first().click();
  const dialog = page.getByRole("dialog", { name: "Regenerate the SOW" });
  const hint = dialog.getByRole("textbox", { name: "Hint", exact: true });
  await hint.fill("Add inspection guidance");
  await dialog.getByRole("button", { name: "Regenerate", exact: true }).click();
  await expect(dialog.getByRole("alert")).toBeVisible();
  await expect(hint).toHaveValue("Add inspection guidance");
  await expect(dialog.getByRole("button", { name: "Regenerate", exact: true })).toBeEnabled();
  await dialog.getByRole("button", { name: "Regenerate", exact: true }).click();
  await expect(dialog.getByRole("alert")).toBeVisible();
  await expect(dialog.getByRole("button", { name: "Regenerate", exact: true })).toBeEnabled();
  await hint.fill("Add inspection and acceptance guidance");
  await dialog.getByRole("button", { name: "Regenerate", exact: true }).click();
  await expect(dialog).not.toBeVisible();
  expect(keys).toHaveLength(3);
  expect(keys[0]).toBeTruthy();
  expect(keys[1]).toBe(keys[0]);
  expect(keys[2]).not.toBe(keys[1]);
  expect(f.regenerates).toEqual([{ hint: "Add inspection and acceptance guidance" }]);
});

test("sow_recovery keeps a failed revert confirmation and reuses the same intent", async ({
  page,
  baseURL,
}) => {
  const f = fake(draftV4(), { impact: impactOf([]) });
  await open(page, baseURL!, f);
  const keys: (string | undefined)[] = [];
  let release: () => void = () => {};
  const gate = new Promise<void>((resolve) => {
    release = resolve;
  });
  await page.route(`${API}/projects/${PROJECT}/sow/revert`, async (route) => {
    keys.push(route.request().headers()["idempotency-key"]);
    if (keys.length === 1) {
      await gate;
      return problem(route, 503, "TEMPORARY", "Revert temporarily unavailable");
    }
    f.versions = f.versions.filter((version) => version.version < 4);
    f.pipeline = "SOW_APPROVED";
    f.etag++;
    return json(route, current(f));
  });
  await page.getByTestId("sow-revert").click();
  const dialog = page.getByRole("dialog", { name: "Revert to the approved version?" });
  await dialog.getByRole("button", { name: "Revert", exact: true }).click();
  await expect(dialog.getByRole("button", { name: "Cancel", exact: true })).toBeDisabled();
  await page.keyboard.press("Escape");
  await expect(dialog).toBeVisible();
  release();
  await expect(page.getByText("Revert temporarily unavailable", { exact: true })).toBeVisible();
  await expect(dialog.getByRole("button", { name: "Cancel", exact: true })).toBeEnabled();
  await dialog.getByRole("button", { name: "Revert", exact: true }).click();
  await expect(dialog).not.toBeVisible();
  await expect(page.getByRole("heading", { name: "SOW v3", exact: true })).toBeVisible();
  expect(keys).toHaveLength(2);
  expect(keys[0]).toBeTruthy();
  expect(keys[1]).toBe(keys[0]);
});

test("e7_3 a draft already open: Create new version is off", async ({ page, baseURL }) => {
  const f = fake(draftV4(), { impact: impactOf([]) });
  await open(page, baseURL!, f);
  await page.getByRole("tab", { name: "Versions (4)" }).click();
  await page
    .getByTestId("sow-versions")
    .locator(".ant-table-row")
    .filter({ hasText: "v3" })
    .click();
  await expect(page.getByTestId("sow-locked")).toBeVisible();
  await expect(page.getByRole("button", { name: "Create new version" })).toBeDisabled();
  expect(f.newVersions).toEqual([]);
});

test("e7_3 an impact of 300 Sub-Skills is virtualized", async ({ page, baseURL }) => {
  const many = Array.from({ length: 300 }, (_, i) => ({
    skill_id: `MS01.${i + 1}`,
    reason: "cites F-OTP",
  }));
  await open(page, baseURL!, fake(draftV4(), { impact: impactOf(many) }));
  await page.getByRole("tab", { name: "Impact" }).click();
  await expect(page.getByTestId("sow-impact")).toContainText("300 Sub-Skills to rebuild");
  const rows = page.getByTestId("impact-sub-skills").locator(".ant-table-row");
  await expect(rows.first()).toBeVisible();
  expect(await rows.count()).toBeLessThan(60);
});

test("e7_3 impact text is rendered as text", async ({ page, baseURL }) => {
  const evil = [{ skill_id: "MS01.2", reason: "<img src=x onerror=alert(1)>cites F-OTP" }];
  await open(page, baseURL!, fake(draftV4(), { impact: impactOf(evil) }));
  await page.getByRole("tab", { name: "Impact" }).click();
  await expect(page.getByTestId("impact-sub-skills")).toContainText("<img src=x onerror");
  await expect(page.getByTestId("sow-impact").locator("img")).toHaveCount(0);
});
