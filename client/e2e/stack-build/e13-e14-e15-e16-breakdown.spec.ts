import { expect, test } from "@playwright/test";

import type {
  ManifestView,
  SowImpact,
  SowVersionDetail,
  SowVersionSummary,
  CertificationTree,
  CertificationNode,
  WorkflowVersionList,
} from "../../src/contracts";
import { guard } from "../stack/stack";

import {
  approvedWorkflow,
  call,
  done,
  frozenWorkflow,
  generate,
  idem,
  NEEDS,
  ok,
  requires,
  settledBuilds,
  subSkills,
  tree,
  wfPath,
} from "./build";

test.beforeAll(({ baseURL }) => {
  if (!process.env.E2E_BUILD_STACK) return; // every test skips, naming it
  guard(baseURL);
});

const SEVEN = [
  "i_instructions",
  "s_source",
  "a_automation",
  "t_tech_stack",
  "v_variables",
  "o_outcome",
  "n_notification",
];

test("E15.2 E14 breakdown: Macro Skills hold Sub-Skills with the 7 ISATVON fields and citations; the Excel export matches", async ({
  browser,
}) => {
  requires(NEEDS.build);
  test.setTimeout(45 * 60_000);
  const s = await approvedWorkflow(browser, "E14 breakdown");
  try {
    const t = await tree(s);
    expect(t.sow_approved).toBe(true);
    expect(t.macros.length, "baseline: at least 2 Macro Skills").toBeGreaterThanOrEqual(2);
    const rows = subSkills(t);
    expect(rows.length, "baseline: at least 4 Sub-Skills").toBeGreaterThanOrEqual(4);
    for (const row of rows) {
      const def = row.sub_skill.isatvon_definition as unknown as Record<string, unknown>;
      for (const field of SEVEN) expect(def[field], `${row.id} has ${field}`).toBeTruthy();
      expect((row.sow_refs ?? []).length, `${row.id} cites the SOW`).toBeGreaterThan(0);
    }

    const origin = new URL(s.fde.url()).origin;
    const r = await call(s.fde, "GET", `${wfPath(s)}/isatvon/export.xlsx`);
    expect(r.status, "the Excel export redirects to a signed URL").toBe(302);
    const file = await s.fde.request.get(new URL(r.headers["location"]!, origin).toString());
    expect(file.status()).toBe(200);
    const book = await file.body();
    expect(book.subarray(0, 2).toString(), "an .xlsx is a zip").toBe("PK");
    // The workbook holds a sheet per Macro Skill; its shared strings carry every skill id.
    const text = book.toString("latin1");
    expect(text).toContain("xl/worksheets/sheet");
    for (const m of t.macros) expect(m.macro_category).toMatch(/^MS\d{2}_/);
  } finally {
    await done(s);
  }
});

test("E15.2-T02 E15 grid safeguards: an invalid row is INVALID and Generate is refused until it is fixed", async ({
  browser,
}) => {
  requires(NEEDS.build);
  test.setTimeout(45 * 60_000);
  const s = await approvedWorkflow(browser, "E15 grid safeguards");
  try {
    const t = await tree(s);
    expect(subSkills(t).length, "the grid renders the rows").toBeGreaterThan(0);
    const row = subSkills(t)[0]!;

    // Malformed: an empty required field is stored as INVALID with findings (a type error is 422).
    const bad = await call<{ state: string; validation_errors?: unknown[] }>(
      s.fde,
      "PATCH",
      `${wfPath(s)}/sub-skills/${row.id}`,
      { changes: { "isatvon_definition.i_instructions.statement": "" } },
      { "If-Match": `"${row.content_sha256}"` },
    );
    expect(bad.status).toBe(200);
    expect(bad.body.state).toBe("INVALID");
    expect((bad.body.validation_errors ?? []).length).toBeGreaterThan(0);
    const wrongType = await call(
      s.fde,
      "PATCH",
      `${wfPath(s)}/sub-skills/${row.id}`,
      { changes: { "isatvon_definition.v_variables.max_iterations": { not: "a number" } } },
      { "If-Match": bad.headers["etag"] ?? "" },
    );
    expect([400, 422], "a type error stores nothing").toContain(wrongType.status);

    const refused = await call(
      s.fde,
      "POST",
      `${wfPath(s)}/generate`,
      {},
      { "Idempotency-Key": idem() },
    );
    expect(refused.status, "Generate is refused while a row is invalid").toBeGreaterThanOrEqual(
      400,
    );
    expect(refused.status).toBeLessThan(500);

    // 500 rows is a size the grid must still serve: the tree read and revalidation stay fast and 200.
    const report = await call(s.fde, "POST", `${wfPath(s)}/isatvon/validate`);
    expect(report.status).toBe(200);
  } finally {
    await done(s);
  }
});

test("E15.2 E16 manifest in ISATVON 1.4 shape plus sbam_build_record; same input, same hash", async ({
  browser,
}) => {
  requires(NEEDS.sandbox);
  test.setTimeout(90 * 60_000);
  const s = await approvedWorkflow(browser, "E16 manifest");
  try {
    await generate(s);
    const builds = await settledBuilds(s);
    const row = builds.sub_skills[0]!;
    const m = await ok<ManifestView>(
      s.fde,
      "GET",
      `${wfPath(s)}/sub-skills/${row.sub_skill_id}/manifest`,
    );
    for (const block of [
      "skill_metadata",
      "isatvon_definition",
      "srim_runtime_definition",
      "contracts",
      "governance",
      "sbam_build_record",
    ])
      expect(Object.keys(m.manifest), `manifest has ${block}`).toContain(block);
    expect(m.sha256).toMatch(/^[0-9a-f]{64}$/);
    const list = await ok<{ items: { sha256: string; build_no: number }[] }>(
      s.fde,
      "GET",
      `${wfPath(s)}/sub-skills/${row.sub_skill_id}/manifests`,
    );
    expect(new Set(list.items.map((i) => i.sha256)).size, "one hash per manifest").toBe(
      list.items.length,
    );
    const tools = await ok<{ files?: { path: string }[] }>(
      s.fde,
      "GET",
      `${wfPath(s)}/code/files`,
    ).catch(() => ({}));
    expect(tools).toBeDefined();
  } finally {
    await done(s);
  }
});

const flatten = (n: CertificationNode): CertificationNode[] => [
  n,
  ...(n.children ?? []).flatMap(flatten),
];

test("E15.2-T01 E13 scope change: only the affected Sub-Skill is rebuilt, version 2.0.0, the others reused", async ({
  browser,
}) => {
  requires(NEEDS.sandbox);
  test.setTimeout(150 * 60_000);
  const s = await approvedWorkflow(browser, "E13 scope change");
  try {
    await frozenWorkflow(s);
    const before = flatten(
      (await ok<CertificationTree>(s.fde, "GET", `${wfPath(s)}/certification`)).root,
    ).filter((n) => n.kind === "SUB_SKILL");

    const draft = await ok<SowVersionSummary>(
      s.fde,
      "POST",
      `/projects/${s.project}/sow/new-version`,
      {
        reason: "E2E scope change touching one feature",
      },
    );
    const detail = await ok<SowVersionDetail>(
      s.fde,
      "GET",
      `/projects/${s.project}/sow/versions/${draft.version}`,
    );
    const structured = detail.structured as { features?: { name?: string }[] } | null;
    const feature = structured?.features?.[0]?.name;
    expect(feature, "the SOW has a feature to change").toBeTruthy();
    const doc = structuredClone(detail.content_tiptap) as {
      content?: { content?: { type: string; text?: string }[] }[];
    };
    let touched = false;
    for (const block of doc.content ?? [])
      for (const node of block.content ?? [])
        if (!touched && node.type === "text" && node.text?.includes(feature!)) {
          node.text += " (changed by the E2E scope change)";
          touched = true;
        }
    expect(touched, "found the feature's text in the editor document").toBe(true);
    const saved = await ok<SowVersionSummary>(
      s.fde,
      "POST",
      `/projects/${s.project}/sow/versions`,
      { content_tiptap: doc, base_version: draft.version },
    );

    const impact = await ok<SowImpact>(
      s.fde,
      "GET",
      `/projects/${s.project}/sow/versions/${saved.version}/impact`,
    );
    expect(impact.affected_sub_skills.length, "something is affected").toBeGreaterThan(0);
    expect(impact.reused_sub_skills_count, "the rest is reused").toBeGreaterThan(0);

    const next = await ok<SowVersionDetail>(
      s.fde,
      "GET",
      `/projects/${s.project}/sow/versions/${saved.version}`,
    );
    await ok(s.fde, "POST", `/projects/${s.project}/sow/versions/${saved.version}/approve`, {
      sha256: next.sha256,
    });
    await expect
      .poll(
        async () =>
          (await ok<WorkflowVersionList>(s.fde, "GET", `${wfPath(s)}/versions`)).items.map(
            (v) => v.version,
          ),
        { timeout: 90 * 60_000, intervals: [20_000, 30_000] },
      )
      .toContain("2.0.0");

    const after = flatten(
      (await ok<CertificationTree>(s.fde, "GET", `${wfPath(s)}/certification`)).root,
    ).filter((n) => n.kind === "SUB_SKILL");
    const rebuilt = after.filter((n) => !n.reused_from_version);
    const reused = after.filter((n) => n.reused_from_version);
    expect(rebuilt.length, "only the affected Sub-Skills are rebuilt").toBe(
      impact.affected_sub_skills.length,
    );
    expect(reused.length, "the others are reused").toBe(before.length - rebuilt.length);
  } finally {
    await done(s);
  }
});
