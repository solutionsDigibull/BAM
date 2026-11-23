import { readFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

import { Validator, type Schema } from "@cfworker/json-schema";
import { expect, test } from "@playwright/test";

import type { SowOverview, SowVersionDetail } from "../../src/contracts";

import { api, archive, guard, knowledgeReady, newProject, signedIn, USERS } from "./stack";

// E10 (E15.1-T08): after the knowledge is READY the pipeline writes the SOW within 5 minutes. It
// validates against the SowDocument JSON Schema the server exports, every section cites at least
// one source, and every citation names a document version of this project. No Workflow exists
// before the SOW is approved (approving it is E04's and the business flow's).
const SOW_SCHEMA = path.resolve(
  path.dirname(fileURLToPath(import.meta.url)),
  "../../../server/contracts/schemas/sow/sow_document.schema.json",
);
const SOW_WITHIN = 5 * 60_000;
type Cited = { citations?: { document_version_id?: string }[] };

test.beforeAll(({ baseURL }) => guard(baseURL));

test("E15.1-T08 E10 the SOW is schema-valid and cited within 5 min; no Workflow before approval", async ({
  browser,
}) => {
  test.setTimeout(20 * 60_000);
  const fde = await signedIn(browser, "fde", USERS.fdeA);
  const admin = await signedIn(browser, "admin", USERS.adminA);
  const project = await newProject(admin, "E10 SOW", USERS.fdeA);
  try {
    const { version: knowledge } = await knowledgeReady(fde, project);
    const ours = new Set((knowledge.documents ?? []).map((r) => r.document_version_id));

    let sow: SowOverview | undefined;
    await expect
      .poll(
        async () => {
          sow = await api<SowOverview>(
            fde,
            "GET",
            `/projects/${project}/sow`,
            undefined,
            [200, 404],
          );
          return ["GENERATED", "IN_REVIEW", "GENERATION_FAILED"].includes(
            sow?.current?.status ?? "",
          );
        },
        { timeout: SOW_WITHIN, intervals: [5_000, 10_000] },
      )
      .toBe(true);
    expect(sow!.current!.status, `SOW failed: ${sow!.current!.error_reason}`).not.toBe(
      "GENERATION_FAILED",
    );
    const n = sow!.current!.version;
    const detail = await api<SowVersionDetail>(
      fde,
      "GET",
      `/projects/${project}/sow/versions/${n}`,
    );

    const schema = JSON.parse(readFileSync(SOW_SCHEMA, "utf-8")) as Schema;
    const result = new Validator(schema, "2020-12").validate(detail.structured);
    expect(result.errors, "the SOW matches the SowDocument schema").toEqual([]);

    const doc = detail.structured as Record<string, Cited | Cited[]>;
    for (const name of (schema as { required: string[] }).required) {
      const section = doc[name]!;
      const parts = Array.isArray(section) ? section : [section];
      expect(parts.length, `${name} has content`).toBeGreaterThan(0);
      for (const [i, part] of parts.entries()) {
        const citations = part.citations ?? [];
        expect(citations.length, `${name}[${i}] cites a source`).toBeGreaterThan(0);
        for (const c of citations)
          expect(ours, `${name}[${i}] cites a document of this project`).toContain(
            c.document_version_id,
          );
      }
    }

    const workflows = await api<{ items: unknown[] }>(fde, "GET", `/projects/${project}/workflows`);
    expect(workflows.items).toEqual([]);
  } finally {
    await archive(admin, project);
  }
});
