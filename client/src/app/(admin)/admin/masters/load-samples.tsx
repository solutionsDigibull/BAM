"use client";

// Load BuLLM samples (#1355): one click fills the tenant's masters with the BuLLM reference workbook through
// `POST /admin/masters/samples`. Rows whose id exists are kept as they are, so loading twice adds nothing; rules
// arrive as drafts and wait in Review.

import { DatabaseOutlined } from "@ant-design/icons";
import { useInvalidate } from "@refinedev/core";
import { useQueryClient } from "@tanstack/react-query";
import { App, Button } from "antd";
import { useState } from "react";

import type { MasterSamplesReport, MasterType } from "@/contracts";
import { API_BASE, toApiError, type ApiError } from "@/providers/data-provider";

import { entriesResource } from "./masters-api";
import { RULES_WS } from "./rules-review-api";

const TYPES: MasterType[] = ["ORGANIZATION", "SKILLS", "AGENTS", "TOOLING", "RULES"];

export async function loadSamples(): Promise<MasterSamplesReport> {
  const res = await fetch(`${API_BASE}/admin/masters/samples`, {
    method: "POST",
    headers: { accept: "application/json" },
  });
  if (!res.ok) throw await toApiError(res);
  return (await res.json()) as MasterSamplesReport;
}

/** "Loaded 233 sample rows (41 rules wait in Review)", or what was kept and why. */
export function samplesMessage(report: MasterSamplesReport): string {
  const created = report.reports.reduce((n, r) => n + r.created.length, 0);
  const kept = report.reports.reduce((n, r) => n + r.skipped_exact + r.conflicts.length, 0);
  const rules = report.reports.find((r) => r.master_type === "RULES")?.created.length ?? 0;
  if (!created) return `Nothing to add: the ${kept} sample rows are already here.`;
  const waiting = rules ? ` (${rules} rules wait in Review)` : "";
  const skipped = kept ? `; ${kept} already here were kept as they are` : "";
  return `Loaded ${created} sample rows${waiting}${skipped}.`;
}

export function LoadSamplesButton() {
  const { message, modal } = App.useApp();
  const invalidate = useInvalidate();
  const client = useQueryClient();
  const [busy, setBusy] = useState(false);

  const run = async () => {
    setBusy(true);
    try {
      const report = await loadSamples();
      void message.success(samplesMessage(report));
      for (const t of TYPES)
        void invalidate({ resource: entriesResource(t), invalidates: ["list"] });
      void client.invalidateQueries({ queryKey: [RULES_WS] });
    } catch (e) {
      const err = e as ApiError;
      void message.error(err.problem?.detail ?? err.message ?? "The samples were not loaded");
    } finally {
      setBusy(false);
    }
  };

  return (
    <Button
      icon={<DatabaseOutlined />}
      loading={busy}
      onClick={() =>
        modal.confirm({
          title: "Load BuLLM samples?",
          content:
            "Adds the BuLLM reference workbook to this tenant: 3 organisations, 8 skills, 8 agents, 173 tools " +
            "and 41 rules. Rows that already exist are kept as they are. Rules arrive as drafts and wait in Review.",
          okText: "Load samples",
          onOk: run,
        })
      }
    >
      Load BuLLM samples
    </Button>
  );
}
