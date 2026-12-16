"use client";

// Import agents and assistants into Tool Factory, or skills into Skills (#784 part 4, after Admin_Masters
// ImportAgents.tsx; the Skills Import was dead in the sample, B5). The file is parsed by the server, its columns
// are mapped like Add files, and the rows go through `bulk`: validate-only, then upsert on confirm.

import { IconFileImport, IconUpload } from "@tabler/icons-react";
import { useCustom, useInvalidate } from "@refinedev/core";
import { Alert, Button, Checkbox, Modal, Segmented, Tooltip } from "antd";
import { useEffect, useRef, useState, type ChangeEvent, type DragEvent } from "react";

import { ApiErrorState, LoadingState, StatusPill, useReturnFocus } from "@/components/ui-kit";
import type { MasterBulkReport, MasterBulkRequest, MasterTypes, ParsedSheet } from "@/contracts";
import type { ApiError } from "@/providers/data-provider";

import { ColumnMapping, OutcomeLine, type Outcome } from "./add-files-flow";
import {
  autoMap,
  detectKind,
  importRows,
  isTable,
  shown,
  type ImportMaster,
  type Kind,
  type Mapping,
} from "./add-files-tools";
import { bulkRows, entriesResource, LAYOUT_URL, parseFile } from "./masters-api";

type Item = {
  row: Record<string, string | undefined>;
  ticked: boolean;
  kind: Kind;
  fixed: boolean;
};

const TITLE: Record<ImportMaster, string> = {
  AGENTS: "Import agents and assistants",
  SKILLS: "Import skills",
};
const detail = (e: unknown) =>
  (e as ApiError).problem?.detail ?? (e as ApiError).problem?.title ?? (e as Error).message;

/** The Import dialog of one master; mounted while open. `kind` is the Tool Factory view it opened from. */
export function ImportRows({
  master,
  kind = "Agent",
  projectId,
  onClose,
}: {
  master: ImportMaster;
  kind?: Kind;
  projectId?: string;
  onClose: () => void;
}) {
  useReturnFocus();
  const invalidate = useInvalidate();
  const layout = useCustom<MasterTypes, ApiError>({ url: LAYOUT_URL, method: "get" });
  const info = layout.result.data?.types?.find((t) => t.master_type === master);
  const [file, setFile] = useState<File | null>(null);
  const [sheet, setSheet] = useState<ParsedSheet | null>(null);
  const [mapping, setMapping] = useState<Mapping>({});
  const [items, setItems] = useState<Item[]>([]);
  const [error, setError] = useState("");
  const [failure, setFailure] = useState<ApiError | null>(null);
  const inFlight = useRef(false);
  const stop = useRef<AbortController | null>(null);
  useEffect(() => () => stop.current?.abort(), []);
  const [busy, setBusy] = useState(false);
  const [outcome, setOutcome] = useState<Outcome | null>(null);
  const agents = master === "AGENTS";
  const ticked = items.filter((i) => i.ticked);

  const read = async (picked?: File) => {
    if (!picked || !info || inFlight.current) return;
    setError("");
    setFailure(null);
    setFile(null);
    setItems([]);
    setSheet(null);
    setOutcome(null);
    if (!isTable(picked.name)) return setError("Only .xlsx, .csv and .json files can be imported.");
    inFlight.current = true;
    const controller = new AbortController();
    stop.current = controller;
    setBusy(true);
    try {
      const [first] = (await parseFile(picked, "all", controller.signal)).sheets;
      if (!first?.row_count) throw new Error("Nothing to import was found in that file.");
      if (first.truncated || first.rows.length < first.row_count)
        throw new Error(`${first.row_count} rows: too many to import here, use Import workbook`);
      const map = autoMap(first.headers, info);
      setFile(picked);
      setSheet(first);
      setMapping(map);
      setItems(
        first.rows.map((row) => {
          const found = agents ? detectKind(row, map) : null;
          return { row, ticked: true, kind: found ?? kind, fixed: !!found };
        }),
      );
    } catch (e) {
      if (stop.current?.signal.aborted) return;
      setFailure(e as ApiError);
      setError(detail(e));
    } finally {
      inFlight.current = false;
      setBusy(false);
    }
  };

  const validated = !!outcome?.validated && outcome.validated.errors.length === 0;
  const run = async (mode: "validate-only" | "upsert") => {
    if (!file || !ticked.length || inFlight.current || (mode === "upsert" && !validated)) return;
    inFlight.current = true;
    setBusy(true);
    try {
      const rows = importRows(master, ticked, mapping, file.name) as MasterBulkRequest["rows"];
      const report: MasterBulkReport = await bulkRows(master, { mode, rows }, projectId);
      setOutcome((o) => ({
        rows: rows.length,
        ...(mode === "upsert"
          ? { validated: o?.validated, imported: report }
          : { validated: report }),
      }));
      if (mode === "upsert")
        void invalidate({ resource: entriesResource(master), invalidates: ["list"] });
    } catch (e) {
      setOutcome((previous) => ({
        rows: previous?.rows ?? 0,
        validated: mode === "upsert" ? previous?.validated : undefined,
        error: detail(e),
        failure: e as ApiError,
      }));
    } finally {
      inFlight.current = false;
      setBusy(false);
    }
  };

  const drop = (e: DragEvent<HTMLLabelElement>) => {
    e.preventDefault();
    void read(e.dataTransfer.files[0]);
  };
  const pick = (e: ChangeEvent<HTMLInputElement>) => {
    const picked = e.target.files?.[0];
    e.target.value = "";
    void read(picked);
  };
  const setItem = (n: number, change: Partial<Item>) => {
    if (inFlight.current) return;
    setOutcome(null);
    setItems((all) => all.map((it, i) => (i === n ? { ...it, ...change } : it)));
  };

  const imported = !!outcome?.imported?.applied;
  const footer = (
    <>
      {sheet && (
        <span className="tpl-saved" role="status">
          {ticked.length} of {items.length} selected
        </span>
      )}
      <Button disabled={busy} onClick={onClose}>
        {imported ? "Close" : "Cancel"}
      </Button>
      {!imported &&
        (validated ? (
          <Button
            type="primary"
            disabled={busy}
            loading={busy}
            aria-busy={busy}
            aria-label={outcome?.error ? "Retry import" : "Confirm import"}
            onClick={() => void run("upsert")}
          >
            {outcome?.error ? "Retry import" : "Confirm import"}
          </Button>
        ) : (
          <Button
            type="primary"
            loading={busy}
            disabled={busy || !sheet || !ticked.length}
            onClick={() => void run("validate-only")}
          >
            Import {ticked.length} selected
          </Button>
        ))}
    </>
  );

  return (
    <Modal
      open
      title={TITLE[master]}
      className="af-modal"
      closable={!busy}
      keyboard={!busy}
      maskClosable={!busy}
      width={560}
      onCancel={() => !inFlight.current && onClose()}
      footer={footer}
    >
      {layout.query.isLoading ? (
        <LoadingState />
      ) : !info ? (
        <ApiErrorState
          error={layout.query.error ?? { statusCode: 500 }}
          onRetry={() => layout.query.refetch()}
        />
      ) : (
        <div className="af-step">
          <p className="af-note">
            {agents
              ? "Bring in agents and assistants that are already built."
              : "Bring in skills from a file."}{" "}
            Nothing is written until you confirm.
          </p>
          <label className="af-source im-drop" onDragOver={(e) => e.preventDefault()} onDrop={drop}>
            <IconUpload size={20} aria-hidden />
            <strong>Drop a file here, or choose one</strong>
            <span>.xlsx, .csv or .json · read by BAM</span>
            <input
              type="file"
              accept=".xlsx,.csv,.json"
              className="af-input"
              aria-label="File to import"
              disabled={busy}
              onChange={pick}
            />
          </label>
          {failure && [401, 403].includes(failure.statusCode) ? (
            <ApiErrorState error={failure} />
          ) : (
            error && <Alert type="error" showIcon role="alert" message={error} />
          )}
          {sheet && (
            <>
              <p className="af-kicker">Found in the file</p>
              <ul className="af-files im-found" aria-label="Found in the file">
                {items.map((it, n) => {
                  const { name, detail: about } = shown(master, it.row, mapping);
                  return (
                    <li key={n}>
                      <Checkbox
                        checked={it.ticked}
                        disabled={busy || imported}
                        onChange={(e) => setItem(n, { ticked: e.target.checked })}
                      >
                        <strong>{name}</strong>
                      </Checkbox>
                      {about && <span className="af-meta">{about}</span>}
                      {agents &&
                        (it.fixed ? (
                          <StatusPill tone="info">{it.kind}</StatusPill>
                        ) : (
                          <Segmented<Kind>
                            size="small"
                            aria-label={`Kind of ${name}`}
                            options={["Agent", "Assistant"]}
                            value={it.kind}
                            disabled={busy || imported}
                            onChange={(k) => setItem(n, { kind: k })}
                          />
                        ))}
                    </li>
                  );
                })}
              </ul>
              <details className="im-columns">
                <summary>Columns ({file?.name})</summary>
                <ColumnMapping
                  headers={sheet.headers}
                  info={info}
                  mapping={mapping}
                  disabled={busy || imported}
                  onChange={(next) => {
                    if (!inFlight.current) {
                      setMapping(next);
                      setOutcome(null);
                    }
                  }}
                />
              </details>
            </>
          )}
          {outcome && <OutcomeLine outcome={outcome} />}
        </div>
      )}
    </Modal>
  );
}

/** The Import entry point of Tool Factory (agents and assistants) and of Skills (B5). */
export function ImportButton({
  master,
  kind,
  projectId,
}: {
  master: ImportMaster;
  kind?: Kind;
  projectId?: string;
}) {
  const [open, setOpen] = useState(false);
  const tip =
    master === "AGENTS"
      ? "Import already built agents and assistants into the Tool Factory"
      : "Import skills from an .xlsx, .csv or .json file";
  return (
    <>
      <Tooltip title={tip}>
        <Button
          icon={<IconFileImport size={16} />}
          aria-haspopup="dialog"
          onClick={() => setOpen(true)}
        >
          Import
        </Button>
      </Tooltip>
      {open && (
        <ImportRows
          master={master}
          kind={kind}
          projectId={projectId}
          onClose={() => setOpen(false)}
        />
      )}
    </>
  );
}
