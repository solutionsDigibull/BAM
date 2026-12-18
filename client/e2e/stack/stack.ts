import { randomBytes, randomUUID } from "node:crypto";
import { readFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

import { expect, type Browser, type Page } from "@playwright/test";

import type {
  KnowledgeVersionList,
  KnowledgeVersionSummary,
  UploadToken,
} from "../../src/contracts";

// E15.1: helpers for the real-stack scenarios (TD §19.2, E01-E20). Real Keycloak logins, real API,
// real workers; nothing is faked. Runs in the "stack" project only (E2E_BASE_URL + E2E_STACK=1).
//
//   E2E_SEED_PASSWORD   the test users' password (compose/.env SEED_USER_PASSWORD; a CI secret)
//   E2E_STAGING_HOST    the only non-local host the suite may target; anything else is refused,
//                       so it can never run against production
//   E2E_RUN_ID          names this run's projects (default: a random id); each test archives its own
//   E2E_USER_*          the test accounts, defaulting to compose/keycloak/seed.sh's

export const PASSWORD = process.env.E2E_SEED_PASSWORD ?? "";
export const RUN =
  process.env.E2E_RUN_ID ?? `${Date.now().toString(36)}${randomBytes(2).toString("hex")}`;
export const PREFIX = `e2e-${RUN}`;
export const USERS = {
  adminA: process.env.E2E_USER_ADMIN_A ?? "admin-a",
  fdeA: process.env.E2E_USER_FDE_A ?? "fde-a1",
  adminB: process.env.E2E_USER_ADMIN_B ?? "admin-b",
  fdeB: process.env.E2E_USER_FDE_B ?? "fde-b1",
};
export type Portal = "admin" | "fde";

const LOCAL = new Set(["localhost", "127.0.0.1", "::1"]);

/** Throws unless the target is this machine or the named staging host (never production). */
export function guard(baseURL: string | undefined): void {
  if (!PASSWORD) throw new Error("set E2E_SEED_PASSWORD for the test users");
  const host = new URL(baseURL ?? "http://invalid").hostname;
  const staging = process.env.E2E_STAGING_HOST;
  if (!LOCAL.has(host) && host !== staging)
    throw new Error(
      `refusing to run end-to-end tests against ${host}: not local or E2E_STAGING_HOST`,
    );
}

/** The real login: the portal's sign-in button, then Keycloak's identity-first pages. */
export async function keycloakLogin(page: Page, portal: Portal, username: string, query = "") {
  await page.goto(`/login-${portal}${query}`);
  // Legacy /login-<portal> routes redirect to /login (M8). Wait for that redirect and for hydration
  // before typing: a fill made mid-hydration is cleared on submit, so the form posts an empty username.
  await page.waitForURL(/\/login(\?|$)/);
  await page.waitForLoadState("networkidle");
  // The BuLLM form requires a username and passes it to Keycloak as a login hint.
  await page.getByLabel("Username or email").fill(username);
  await page.getByRole("button", { name: "Sign in", exact: true }).click();
  await page.waitForURL(/\/realms\/bullm\//);
  // Keycloak may show a username page first (identity-first) or username and password together.
  const password = page.locator("#password");
  if (!(await password.isVisible())) {
    await page.locator("#username").fill(username);
    await page.locator("#kc-login").click();
  }
  await password.fill(PASSWORD);
  await page.locator("#kc-login").click();
}

/** The seeded tenants (compose/keycloak/seed.sh). Override with E2E_TENANT_A / E2E_TENANT_B. */
export const TENANTS = {
  a: process.env.E2E_TENANT_A ?? "6a1f3e2c-0b7d-4c55-9a51-1c2f0a7e4b11",
  b: process.env.E2E_TENANT_B ?? "8d2b9c4e-5f60-4a18-b3c7-2e9d4f1a6c22",
};

/** Which tenant a seeded test user belongs to (single-tenant users only). */
export function tenantOf(username: string): string {
  return username === USERS.adminB || username === USERS.fdeB ? TENANTS.b : TENANTS.a;
}

/**
 * Chooses the workspace the way the shell does: POST /api/workspace {tenant_id} through the web app,
 * with the same-origin headers the browser sends. Under routing (DB_ROUTING=on) every tenant route
 * answers 404 until this sets the workspace cookie, so each test selects one after signing in.
 */
export async function selectWorkspace(page: Page, tenantId: string): Promise<void> {
  const origin = new URL(page.url()).origin;
  const res = await page.request.post(`${origin}/api/workspace`, {
    headers: { origin, referer: `${origin}/`, "content-type": "application/json" },
    data: JSON.stringify({ tenant_id: tenantId }),
  });
  expect(res.status(), `select workspace ${tenantId} -> ${await res.text()}`).toBe(200);
}

/** A fresh browser context logged in as `username`, on its portal's landing page, in its workspace. */
export async function signedIn(browser: Browser, portal: Portal, username: string): Promise<Page> {
  const page = await (await browser.newContext()).newPage();
  await keycloakLogin(page, portal, username);
  await page.waitForURL(portal === "fde" ? "**/projects" : "**/admin/**");
  await selectWorkspace(page, tenantOf(username));
  await page.reload(); // the shell reads the workspace cookie on load, as it does after a real pick
  await page.waitForURL(portal === "fde" ? "**/projects" : "**/admin/**");
  return page;
}

/** The SBAM API through the web app's proxy, with this page's session (as the browser calls it). */
export async function api<T = unknown>(
  page: Page,
  method: string,
  path: string,
  body?: unknown,
  expected = [200, 201, 202, 204],
): Promise<T> {
  const origin = new URL(page.url()).origin;
  const res = await page.request.fetch(`${origin}/api/proxy/api/v1${path}`, {
    method,
    headers: { origin, ...(body === undefined ? {} : { "content-type": "application/json" }) },
    data: body === undefined ? undefined : JSON.stringify(body),
  });
  expect(expected, `${method} ${path} -> ${res.status()} ${await res.text()}`).toContain(
    res.status(),
  );
  return (res.status() === 204 ? undefined : await res.json()) as T;
}

type User = { id: string; email: string | null };

/** A project of this run (named with PREFIX), with `fde` assigned. The FDE must have signed in once,
 * which creates their user row. Returns its id; `archive` it when done. Each call gets its own name,
 * so a retried test never hits DUPLICATE_NAME on the attempt before it. */
export async function newProject(admin: Page, title: string, fde: string): Promise<string> {
  const project = await api<{ id: string }>(admin, "POST", "/admin/projects", {
    name: `${PREFIX} ${title} ${randomBytes(2).toString("hex")}`.slice(0, 120),
  });
  const users = await api<{ items: User[] }>(admin, "GET", "/admin/users?limit=100");
  const member = users.items.find((u) => u.email?.startsWith(`${fde}@`));
  if (!member) throw new Error(`${fde} has no user row yet: sign them in first`);
  await api(admin, "PUT", `/admin/projects/${project.id}/members`, { user_ids: [member.id] });
  return project.id;
}

export const archive = (admin: Page, projectId: string) =>
  api(admin, "POST", `/admin/projects/${projectId}/archive`, undefined, [200, 409]);

export type FilePayload = { name: string; mimeType: string; buffer: Buffer };

/** Uploads files as the workbench does (#716 removes the old Documents page): announce them
 * (`POST uploads` -> a token), then send each to tusd with the tus protocol, the token as metadata. */
export async function uploadDocuments(page: Page, projectId: string, files: FilePayload[]) {
  const answer = await api<UploadToken>(page, "POST", `/projects/${projectId}/uploads`, {
    files: files.map((f) => ({ name: f.name, size: f.buffer.length, mime: f.mimeType })),
  });
  expect(answer.rejected, "every file is accepted").toEqual([]);
  const b64 = (v: string) => Buffer.from(v).toString("base64");
  for (const f of files) {
    const meta = {
      filename: f.name,
      filetype: f.mimeType,
      token: answer.token,
      project_id: projectId,
    };
    const created = await page.request.post(answer.tus_endpoint, {
      headers: {
        "Tus-Resumable": "1.0.0",
        "Upload-Length": String(f.buffer.length),
        "Upload-Metadata": Object.entries(meta)
          .map(([k, v]) => `${k} ${b64(v)}`)
          .join(","),
      },
    });
    expect(created.status(), `tus create ${f.name}: ${await created.text()}`).toBe(201);
    const location = new URL(created.headers()["location"]!, answer.tus_endpoint).toString();
    const sent = await page.request.patch(location, {
      headers: {
        "Tus-Resumable": "1.0.0",
        "Upload-Offset": "0",
        "Content-Type": "application/offset+octet-stream",
      },
      data: f.buffer,
    });
    expect(sent.status(), `tus upload ${f.name}: ${await sent.text()}`).toBe(204);
  }
}

/** Starts processing as the workbench does: `POST pipeline/start` with an Idempotency-Key. */
export async function startProcessing(page: Page, projectId: string) {
  const origin = new URL(page.url()).origin;
  const res = await page.request.post(
    `${origin}/api/proxy/api/v1/projects/${projectId}/pipeline/start`,
    { headers: { origin, "Idempotency-Key": randomBytes(16).toString("hex") }, data: {} },
  );
  expect([200, 202], `pipeline/start -> ${res.status()} ${await res.text()}`).toContain(
    res.status(),
  );
}

/** The project's workbench (#710), the FDE's one screen; the old FDE pages go away with #716. */
export async function openWorkbench(page: Page, projectId: string) {
  await page.goto(`/projects/${projectId}/workbench`);
  await expect(page.getByText("Loading the workbench...")).toHaveCount(0, { timeout: 60_000 });
  await expect(page.locator("main").first()).toBeVisible({ timeout: 60_000 });
}

const SCANNED = ["/admin/masters/import", "/admin/master-documents"];

/**
 * A multipart POST through the proxy (the masters workbook import). The two masters upload routes
 * answer 202 and a scan run (#609, ADR 0042): this follows `GET /admin/masters/scans/{id}` to its
 * end and returns what the route answered before: status 200 and the report or document, or the
 * problem with its own status.
 */
export async function postFile(
  page: Page,
  path: string,
  file: FilePayload,
  fields: Record<string, string> = {},
): Promise<{ status: number; body: unknown }> {
  const origin = new URL(page.url()).origin;
  const base = `${origin}/api/proxy/api/v1`;
  const scanned = SCANNED.includes(path);
  const res = await page.request.fetch(`${base}${path}`, {
    method: "POST",
    headers: {
      origin,
      ...(scanned ? { prefer: "respond-async", "idempotency-key": randomUUID() } : {}),
    },
    multipart: { ...fields, file },
  });
  const text = await res.text();
  const first = { status: res.status(), body: text ? JSON.parse(text) : undefined };
  if (!scanned || first.status !== 202) return first;
  const scan = (first.body as { scan_id: string }).scan_id;
  for (let i = 0; i < 120; i++) {
    const poll = await page.request.get(`${base}/admin/masters/scans/${scan}`);
    const status = (await poll.json()) as {
      state: string;
      import_report?: unknown;
      document?: unknown;
      error?: { status: number };
    };
    if (status.state === "FAILED")
      return { status: status.error?.status ?? 500, body: status.error };
    if (status.state === "DONE")
      return { status: 200, body: status.import_report ?? status.document };
    await page.waitForTimeout(1_000);
  }
  throw new Error(`masters scan ${scan} did not finish in 120 s`);
}

const FIXTURES = path.resolve(
  path.dirname(fileURLToPath(import.meta.url)),
  "../../../server/tests/fixtures",
);

/** A pinned fixture file (server/tests/fixtures, checked by its SHA256SUMS). */
export const fixture = (relative: string, mimeType: string): FilePayload => ({
  name: path.basename(relative),
  mimeType,
  buffer: readFileSync(path.join(FIXTURES, relative)),
});

/** The EICAR test string, joined from its two stored halves at run time (never kept whole, #202). */
export const eicar = (): Buffer =>
  Buffer.concat(
    ["eicar.part1.b64", "eicar.part2.b64"].map((name) =>
      Buffer.from(readFileSync(path.join(FIXTURES, "malware", name), "ascii").trim(), "base64"),
    ),
  );

export type Doc = {
  id: string;
  title: string;
  state: string;
  reject_code?: string | null;
  deleted_at?: string | null;
  parse_report?: { ocr_pages?: number[] } | null;
};

/** Polls the project's documents until each named one is in a final state; returns them by title. */
export async function settled(
  page: Page,
  projectId: string,
  titles: string[],
  timeout = 5 * 60_000,
): Promise<Record<string, Doc>> {
  const FINAL = new Set(["PARSED", "REJECTED", "PARSE_FAILED"]);
  let found: Record<string, Doc> = {};
  await expect
    .poll(
      async () => {
        const docs = await api<{ items: Doc[] }>(
          page,
          "GET",
          `/projects/${projectId}/documents?limit=100`,
        );
        found = Object.fromEntries(docs.items.map((d) => [d.title, d]));
        return titles.filter((t) => !FINAL.has(found[t]?.state ?? ""));
      },
      { timeout, intervals: [2_000, 5_000] },
    )
    .toEqual([]);
  return found;
}

export const KNOWLEDGE_DOCS = [
  fixture("documents/sample.md", "text/markdown"),
  fixture("documents/sample.txt", "text/plain"),
  fixture("documents/sample.csv", "text/csv"),
];

/** E09: upload KNOWLEDGE_DOCS, start processing, and wait for a READY knowledge version. Returns it
 * and the project's documents by title. */
export async function knowledgeReady(fde: Page, projectId: string) {
  await uploadDocuments(fde, projectId, KNOWLEDGE_DOCS);
  const docs = await settled(
    fde,
    projectId,
    KNOWLEDGE_DOCS.map((d) => d.name),
  );
  await startProcessing(fde, projectId);
  let latest: KnowledgeVersionSummary | undefined;
  await expect
    .poll(
      async () => {
        const k = await api<KnowledgeVersionList>(fde, "GET", `/projects/${projectId}/knowledge`);
        latest = k.versions[0];
        return latest?.status ?? "NONE";
      },
      { timeout: 10 * 60_000, intervals: [5_000, 10_000] },
    )
    .toBe("READY");
  return { version: latest!, docs };
}
