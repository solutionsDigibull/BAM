import { randomBytes } from "node:crypto";

import { expect, test } from "@playwright/test";

import { api, archive, guard, newProject, RUN, settled, signedIn, USERS } from "./stack";

// Upload smoke (DIG-5 / DIG-45 follow-up): the first thing an acceptance run checks, because every FDE case after it
// needs a document. One small file goes the way a browser sends it, and each step names what is wrong:
//   1. the API hands out an upload address a browser can reach (never this machine's localhost on a hosted site);
//   2. that address is the file service (tus), not the web app answering with an HTML page (DIG-45);
//   3. the bytes are accepted, the scan and the read finish, and the stored file comes back byte for byte.
// Fails on a build where /files/ is routed to the web app; passes once it reaches tusd.
test.beforeAll(({ baseURL }) => guard(baseURL));

const LOOPBACK = /^(localhost|127(\.\d+){3}|\[::1\]|::1|0\.0\.0\.0)$/i;
const b64 = (v: string) => Buffer.from(v).toString("base64");

test("upload smoke: the address is the file service and the stored bytes come back", async ({
  browser,
  baseURL,
}) => {
  const fde = await signedIn(browser, "fde", USERS.fdeA);
  const admin = await signedIn(browser, "admin", USERS.adminA);
  const project = await newProject(admin, "Upload smoke", USERS.fdeA);
  const name = `upload-smoke-${RUN}.txt`;
  const bytes = Buffer.from(`Upload smoke ${RUN} ${randomBytes(8).toString("hex")}\n`);
  try {
    // 1. the upload address
    const answer = await api<{ token: string; tus_endpoint: string; rejected: unknown[] }>(
      fde,
      "POST",
      `/projects/${project}/uploads`,
      { files: [{ name, size: bytes.length, mime: "text/plain" }] },
    );
    expect(answer.rejected, "the file is accepted for upload").toEqual([]);
    const endpoint = new URL(answer.tus_endpoint);
    const site = new URL(baseURL!);
    if (!LOOPBACK.test(site.hostname)) {
      expect(
        LOOPBACK.test(endpoint.hostname),
        `the API sent browsers to ${endpoint.origin}: this machine's own address (DIG-5)`,
      ).toBe(false);
    }

    // 2. the file service answers, not the web app
    const created = await fde.request.post(answer.tus_endpoint, {
      headers: {
        "Tus-Resumable": "1.0.0",
        "Upload-Length": String(bytes.length),
        "Upload-Metadata": [
          `filename ${b64(name)}`,
          `filetype ${b64("text/plain")}`,
          `token ${b64(answer.token)}`,
          `project_id ${b64(project)}`,
        ].join(","),
      },
      maxRedirects: 0,
    });
    const type = created.headers()["content-type"] ?? "";
    expect(
      type.includes("text/html"),
      `${answer.tus_endpoint} answered ${created.status()} with an HTML page: /files/ reaches the web app, not the file service (DIG-45)`,
    ).toBe(false);
    expect(created.status(), `tus create: ${await created.text()}`).toBe(201);
    expect(created.headers()["tus-resumable"], "the answer comes from tus").toBe("1.0.0");

    const location = new URL(created.headers()["location"]!, answer.tus_endpoint).toString();
    const sent = await fde.request.patch(location, {
      headers: {
        "Tus-Resumable": "1.0.0",
        "Upload-Offset": "0",
        "Content-Type": "application/offset+octet-stream",
      },
      data: bytes,
    });
    expect(sent.status(), `tus upload: ${await sent.text()}`).toBe(204);

    // 3. stored, scanned and read; the stored file comes back unchanged
    const doc = (await settled(fde, project, [name], 3 * 60_000))[name]!;
    expect(doc.state, `the document ended ${doc.state} ${doc.reject_code ?? ""}`).toBe("PARSED");
    const access = await api<{ url: string }>(
      fde,
      "GET",
      `/projects/${project}/documents/${doc.id}/access`,
    );
    const stored = await fde.request.get(new URL(access.url, site.origin).toString());
    expect(stored.status(), "the stored file can be opened").toBe(200);
    expect(
      Buffer.compare(await stored.body(), bytes),
      "the stored bytes are the uploaded bytes",
    ).toBe(0);
  } finally {
    await archive(admin, project);
  }
});
