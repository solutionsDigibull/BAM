"use client";

// One master per route segment (#972 PR 2): NAVIGATE holds the Masters tree, the workspace this master's grid.

import { DownloadOutlined, FileExcelOutlined, UploadOutlined } from "@ant-design/icons";
import { useCustom, useInvalidate, useList } from "@refinedev/core";
import { useQueryClient } from "@tanstack/react-query";
import { App, Button } from "antd";
import type { ColDef } from "ag-grid-community";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { useMemo, useState } from "react";

import { PageHead } from "@/components/shell/page-head";
import { ShellCrumbs, ShellNav } from "@/components/shell/nav-slot";
import { ApiErrorState, EmptyState, LoadingState } from "@/components/ui-kit";
import type { MasterEntry, MasterType, MasterTypeInfo, MasterTypes } from "@/contracts";
import type { ApiError } from "@/providers/data-provider";

import { DocumentsPanel } from "./documents-panel";
import { isHidden } from "./grid-tools";
import { ImportButton } from "./import-rows";
import { ImportWizard } from "./import-wizard";
import { LoadSamplesButton } from "./load-samples";
import { MasterGridPanel } from "./master-grid-panel";
import { MastersNav } from "./masters-nav";
import { RULES_WS } from "./rules-review-api";
import { ruleOfOrg } from "./rules-tools";
import { RulesWorkspace } from "./rules-workspace";
import { ToolFactory } from "./tool-factory";
import {
  cellText,
  download,
  entriesResource,
  LAYOUT_URL,
  MASTERS,
  SCREEN_TYPES,
  scopeQuery,
  type MasterSlug,
} from "./masters-api";

const HINT = (verb: string) => `✎ ${verb} to edit · Ctrl+Enter to save · Esc to cancel`;

export function MastersScreen({
  master,
  projectId,
  projectName,
}: {
  master: MasterSlug;
  projectId?: string;
  projectName?: string;
}) {
  const { message } = App.useApp();
  const [busy, setBusy] = useState<"export" | "template" | null>(null);
  const [downloadError, setDownloadError] = useState<ApiError | null>(null);
  const [importing, setImporting] = useState(false);
  const invalidate = useInvalidate();
  const client = useQueryClient();
  const { result, query } = useCustom<MasterTypes, ApiError>({ url: LAYOUT_URL, method: "get" });
  const layout = result.data?.types ? result.data : undefined;
  const base = projectId ? `/admin/masters/projects/${projectId}` : "/admin/masters/tenant";
  const infoOf = (t: MasterType) => layout?.types.find((i) => i.master_type === t);

  const fetchFile = async (kind: "export" | "template") => {
    setBusy(kind);
    setDownloadError(null);
    try {
      // Export on a project page exports that project (the server takes project_id, router.py:133).
      const path =
        kind === "export" && projectId
          ? `admin/masters/export?project_id=${projectId}`
          : `admin/masters/${kind}`;
      const fallback = kind === "export" ? "BAM_masters.xlsx" : "BAM_masters_template.xlsx";
      message.success(`Downloaded ${await download(path, fallback)}`);
    } catch (e) {
      setDownloadError(e as ApiError);
    } finally {
      setBusy(null);
    }
  };

  const missing = <EmptyState message={`${MASTERS[master]} is not set up for this tenant.`} />;
  const orgInfo = infoOf("ORGANIZATION");
  const org = useSearchParams()?.get("org"); // the Organisations "N rules" button
  const rules = infoOf("RULES");
  const skills = infoOf("SKILLS");
  const tools = infoOf("TOOLING");
  const agents = infoOf("AGENTS");
  let body;
  if (master === "documents") body = <DocumentsPanel />;
  else if (query.isLoading) body = <LoadingState />;
  else if (!layout)
    body = (
      <ApiErrorState error={query.error ?? { statusCode: 500 }} onRetry={() => query.refetch()} />
    );
  else if (master === "organization")
    body = orgInfo ? <OrgPanel info={orgInfo} projectId={projectId} base={base} /> : missing;
  else if (master === "rules")
    body = rules ? (
      <RulesWorkspace info={rules} base={base} projectId={projectId} org={org ?? undefined} />
    ) : (
      missing
    );
  else if (master === "skills")
    body = skills ? (
      <MasterGridPanel
        key="skills"
        info={skills}
        projectId={projectId}
        singleClick
        duplicate
        extra={
          <div className="im-entry">
            <ImportButton master="SKILLS" projectId={projectId} />
          </div>
        }
      />
    ) : (
      missing
    );
  else
    body =
      tools || agents ? (
        <ToolFactory tools={tools} agents={agents} projectId={projectId} />
      ) : (
        missing
      );

  // the columns the grid shows (BuLLM Masters hides a few stored ones, #1354)
  const shownInfo = { organization: orgInfo, rules, skills, tools, documents: undefined }[master];
  const fixed = shownInfo?.columns.filter((c) => !isHidden(shownInfo.master_type, c.field)).length;
  return (
    <>
      <ShellCrumbs crumbs={[projectName ?? "Masters", MASTERS[master]]} />
      <ShellNav>
        <MastersNav
          base={base}
          master={master}
          projectId={projectId}
          projectName={projectName}
          layout={layout}
        />
      </ShellNav>
      <PageHead
        kicker="Admin Masters"
        title={MASTERS[master]}
        actions={
          <div className="ph-actions ms-actions">
            <Button
              icon={<FileExcelOutlined />}
              loading={busy === "template"}
              onClick={() => fetchFile("template")}
            >
              Download template
            </Button>
            <Button
              icon={<DownloadOutlined />}
              loading={busy === "export"}
              onClick={() => fetchFile("export")}
            >
              Export
            </Button>
            <Button icon={<UploadOutlined />} onClick={() => setImporting(true)}>
              Import workbook
            </Button>
            {!projectId && <LoadSamplesButton />}
          </div>
        }
      >
        {/* Under the header, so the kicker, the title and the buttons keep one uncrowded row; the Rules grid
            has its own note line (BuLLM Masters) */}
        {master !== "rules" && (
          <p className="ms-note">
            {master === "documents"
              ? "Uploads are scanned, parsed and routed to a master"
              : HINT(master === "skills" ? "Click" : "Double-click")}
            {fixed !== undefined && ` · ${fixed} fixed columns`}
          </p>
        )}
        {downloadError && (
          <div style={{ marginBottom: 16 }}>
            <ApiErrorState error={downloadError} onRetry={() => setDownloadError(null)} />
          </div>
        )}
        {body}
      </PageHead>
      {importing && (
        <ImportWizard
          projectId={projectId}
          onClose={() => setImporting(false)}
          onApplied={(report) => {
            setImporting(false);
            const created = report.tabs.reduce((n, t) => n + (t.created ?? 0), 0);
            const updated = report.tabs.reduce((n, t) => n + (t.updated ?? 0), 0);
            message.success(`Imported: ${created} created, ${updated} updated`);
            for (const t of SCREEN_TYPES)
              void invalidate({ resource: entriesResource(t), invalidates: ["list"] });
            // the Rules workspace reads /admin/rules (and its counts) through its own query family
            void client.invalidateQueries({ queryKey: [RULES_WS] });
          }}
        />
      )}
    </>
  );
}

/** Organisations with the sample's "N rules ›" column after Data Sources: it opens that org's rules. */
function OrgPanel({
  info,
  projectId,
  base,
}: {
  info: MasterTypeInfo;
  projectId?: string;
  base: string;
}) {
  const rules = useList<MasterEntry, ApiError>({
    resource: entriesResource("RULES"),
    pagination: { mode: "off" },
    meta: { query: scopeQuery(projectId) },
  });
  const idField = info.columns[0]?.field ?? "org_id";
  const extraColumn = useMemo(() => {
    const all = rules.result.data ?? [];
    const RulesLink = ({ data }: { data?: MasterEntry }) => {
      const id = cellText(data?.payload[idField]).trim();
      const n = id ? all.filter((r) => ruleOfOrg(r, id)).length : 0;
      const text = `${n} ${n === 1 ? "rule" : "rules"} ›`;
      return id ? (
        <Link className="org-rules" href={`${base}/rules?org=${encodeURIComponent(id)}`}>
          {text}
        </Link>
      ) : (
        <Button size="small" disabled title="Add an Org ID first">
          {text}
        </Button>
      );
    };
    return {
      after: "data_sources",
      def: {
        colId: "org_rules",
        headerName: "Rules",
        width: 130,
        pinned: "right",
        sortable: false,
        cellRenderer: RulesLink,
      } satisfies ColDef<MasterEntry>,
    };
  }, [rules.result.data, idField, base]);
  return (
    <MasterGridPanel
      key="organization"
      info={info}
      projectId={projectId}
      extraColumn={extraColumn}
    />
  );
}
