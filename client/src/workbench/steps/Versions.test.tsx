import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { Refine } from "@refinedev/core";
import { afterEach, describe, expect, test, vi } from "vitest";

import type { CertificationNode, CertificationTree, VersionDiff, WorkflowVersionDetail, WorkflowVersionList } from "@/contracts";

import { type BamApi, dataProvider, setBamApi } from "../api/adapter";
import { Tree, Versions } from "./Versions";

const H = (c: string) => "sha256:" + c.repeat(64);
const node = (over: Partial<CertificationNode>): CertificationNode =>
  ({ kind: "SUB_SKILL", id: crypto.randomUUID(), name: "MS01.1_Login", state: "FROZEN", certified: true, certification_id: crypto.randomUUID(),
    content_sha256: H("a"), certified_at: "2026-11-20T08:00:00Z", pending: [], children: [], ...over }) as CertificationNode;
const tree = (root: CertificationNode): CertificationTree => ({ workflow_id: "w1", version: "1.0.1", root }) as CertificationTree;
const certifiedTree = () =>
  tree(node({ kind: "WORKFLOW", name: "Quote flow", children: [
    node({ kind: "MACRO_SKILL", name: "MS01_Access", children: [
      node({ name: "MS01.1_Login", reused_from_version: "1.0.0" }),
      node({ name: "MS01.2_Verify", content_sha256: H("b") }),
    ] }),
  ] }));
const versions = (...v: Array<[string, boolean]>): WorkflowVersionList =>
  ({ items: v.map(([version, superseded], i) => ({ id: `v${i}`, workflow_id: "w1", version, sow_version_id: "s", workflow_manifest_id: "m",
    change_reason: i === 0 ? "Request change: 1 note(s)" : "", frozen_at: "2026-11-20T08:00:00Z", superseded })) }) as WorkflowVersionList;
const detail = (version: string): WorkflowVersionDetail =>
  ({ version: { id: "v0", workflow_id: "w1", version, sow_version_id: "s1", workflow_manifest_id: "m1", change_reason: "", frozen_at: "2026-11-20T08:00:00Z", superseded: false },
    skills: [{ skill_id: "MS01.1_Login", bundle_sha256: H("c"), certification_id: null }],
    lineage: { documents: [{ document_version_id: "d1", title: "PFD 078.xlsx" }], knowledge_version_id: "k1", knowledge_version: 3,
      sow_version_id: "s1", sow_version: 2, workflow_manifest_id: "m1", manifest_sha256: H("d"), export: null } }) as unknown as WorkflowVersionDetail;
const diff = (): VersionDiff => ({ from_version: "1.0.0", to_version: "1.0.1", unchanged: 4,
  changed: [{ skill_id: "MS01.2_Verify", change: "CHANGED", from_bundle: H("e"), to_bundle: H("f") }] }) as VersionDiff;
const problem = (statusCode: number, d = "x") => Object.assign(new Error(d), { statusCode, problem: { detail: d } });

const install = (api: Partial<BamApi>) => setBamApi(api as unknown as BamApi);
const wrap = (node: React.ReactNode) =>
  render(<div className="bam-wb"><Refine dataProvider={dataProvider} options={{ disableTelemetry: true, reactQuery: { clientConfig: { defaultOptions: { queries: { retry: false } } } } }}>{node}</Refine></div>);
afterEach(() => { cleanup(); setBamApi(null); });

describe("certification tree (#134, E14.6)", () => {
  test("test_e14_6_t01_a_certified_tree_shows_every_node_certified_with_server_hashes", async () => {
    install({ getCertificationTree: async () => certifiedTree() });
    wrap(<Tree workflowId="w1" />);
    const list = await screen.findByRole("list", { name: "Certification tree" });
    expect(within(list).getAllByText("Certified")).toHaveLength(4);
    expect(screen.queryByText(/Not certified yet/)).toBeNull();
    expect(list.querySelectorAll('[data-pending]')).toHaveLength(0);
  });

  test("test_e14_6_t02_a_reused_sub_skill_shows_where_its_certificate_comes_from", async () => {
    install({ getCertificationTree: async () => certifiedTree() });
    wrap(<Tree workflowId="w1" />);
    expect(await screen.findByText("reused from 1.0.0")).toBeTruthy();
    expect(screen.getAllByText(/reused from/)).toHaveLength(1); // the patched one has its own certificate
  });

  test("test_e14_6_t07_a_pending_child_keeps_its_macro_and_workflow_pending_with_the_list", async () => {
    const building = node({ name: "MS01.2_Verify", state: "BUILDING", certified: false, certification_id: null, content_sha256: null });
    install({ getCertificationTree: async () => tree(node({ kind: "WORKFLOW", name: "Quote flow", certified: false, pending: ["MS01_Access"], content_sha256: null,
      children: [node({ kind: "MACRO_SKILL", name: "MS01_Access", certified: false, pending: ["MS01.2_Verify"], content_sha256: null,
        children: [node({ name: "MS01.1_Login" }), building] })] })) });
    wrap(<Tree workflowId="w1" />);
    expect(await screen.findByText(/Waiting for MS01_Access/)).toBeTruthy();
    expect(screen.getByText("Waiting for: MS01.2_Verify")).toBeTruthy();
    expect(screen.getAllByText("Pending")).toHaveLength(3); // never certified while a child is pending
  });

  test("test_e14_6_the_tree_error_and_forbidden_states", async () => {
    install({ getCertificationTree: async () => { throw problem(500, "db down"); } });
    wrap(<Tree workflowId="w1" />);
    expect(await screen.findByText(/Could not load the certification/)).toBeTruthy();
    expect(screen.getByText("db down")).toBeTruthy();
    cleanup();
    install({ getCertificationTree: async () => { throw problem(403); } });
    wrap(<Tree workflowId="w1" />);
    expect(await screen.findByText(/You can't see the certification/)).toBeTruthy();
  });
});

describe("a large tree (#134, E14.6)", () => {
  test("test_e14_6_t08_a_tree_of_500_sub_skills_renders_within_2_s", async () => {
    const macros = Array.from({ length: 20 }, (_, m) =>
      node({
        kind: "MACRO_SKILL",
        name: `MS${String(m + 1).padStart(2, "0")}_Macro`,
        children: Array.from({ length: 25 }, (_, s) => node({ name: `MS${String(m + 1).padStart(2, "0")}.${s + 1}_Skill` })),
      }),
    );
    install({ getCertificationTree: async () => tree(node({ kind: "WORKFLOW", name: "Big", children: macros })) });
    const started = performance.now();
    wrap(<Tree workflowId="w1" />);
    await screen.findByText(/20 Macro Skills · 500 Sub-Skills/);
    expect(performance.now() - started).toBeLessThan(2000);
  });
});

describe("versions, lineage, diff and export (#134, E14.6)", () => {
  test("test_e14_6_t05_no_frozen_version_offers_no_export", async () => {
    install({ getWorkflowVersions: async () => versions() });
    wrap(<Versions workflowId="w1" />);
    expect(await screen.findByText("No versions yet")).toBeTruthy();
    expect(screen.queryByRole("button", { name: /^Export/ })).toBeNull();
  });

  test("test_e14_6_t04_a_version_shows_its_lineage_from_documents_to_export", async () => {
    install({ getWorkflowVersions: async () => versions(["1.0.1", false], ["1.0.0", true]), getVersionDetail: async (_w, v) => detail(v) });
    wrap(<Versions workflowId="w1" />);
    const lineage = await screen.findByRole("list", { name: "Lineage" });
    expect(lineage.textContent).toContain("PFD 078.xlsx");
    expect(lineage.textContent).toContain("version 3");
    expect(lineage.textContent).toContain("v2");
    expect(lineage.textContent).toContain("1.0.1");
    expect(lineage.textContent).toContain("not exported yet");
    expect(screen.getByText("Superseded")).toBeTruthy();
  });

  test("test_e14_6_t03_comparing_two_versions_lists_only_the_changed_sub_skill", async () => {
    install({ getWorkflowVersions: async () => versions(["1.0.1", false], ["1.0.0", true]), getVersionDetail: async (_w, v) => detail(v),
      getVersionDiff: async () => diff() });
    wrap(<Versions workflowId="w1" />);
    fireEvent.change(await screen.findByLabelText("Compare with"), { target: { value: "1.0.0" } });
    const table = await screen.findByRole("table", { name: "Version diff" });
    const rows = within(table).getAllByRole("row");
    expect(rows).toHaveLength(2);
    expect(rows[1]!.textContent).toContain("MS01.2_Verify");
  });

  test("test_e14_6_t06_export_starts_and_says_so", async () => {
    const exportVersion = vi.fn(async () => ({ run: {}, workflow_id: "w1", version: "1.0.1" }));
    install({ getWorkflowVersions: async () => versions(["1.0.1", false]), getVersionDetail: async (_w, v) => detail(v),
      exportVersion: exportVersion as unknown as BamApi["exportVersion"] });
    wrap(<Versions workflowId="w1" />);
    fireEvent.click(await screen.findByRole("button", { name: /^Export/ }));
    expect(await screen.findByText(/Export started/)).toBeTruthy();
    expect(exportVersion).toHaveBeenCalledWith("w1", "1.0.1", expect.any(String));
  });

  test("test_e14_6_a_refused_export_shows_the_server_reason", async () => {
    install({ getWorkflowVersions: async () => versions(["1.0.1", false]), getVersionDetail: async (_w, v) => detail(v),
      exportVersion: (async () => { throw problem(409, "Version 1.0.1 is CERTIFIED; only a frozen version can be exported."); }) as unknown as BamApi["exportVersion"] });
    wrap(<Versions workflowId="w1" />);
    fireEvent.click(await screen.findByRole("button", { name: /^Export/ }));
    expect(await screen.findByText(/only a frozen version can be exported/)).toBeTruthy();
  });
});
