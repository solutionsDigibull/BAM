"use client";

// Add files (#784 part 2, after Admin_Masters ExtractFlow.tsx): Source -> Permission -> Fetch -> Mapping, then the
// import. Tables go to the server's parse route and are written through `bulk` (validate-only, then upsert);
// documents go to `POST /admin/master-documents` (ClamAV -> parse -> route). Nothing is written client-side only.

import {
  IconBrandGoogleDrive,
  IconBrandOnedrive,
  IconFiles,
  IconFolder,
} from "@tabler/icons-react";
import { useCustom, useInvalidate } from "@refinedev/core";
import { Alert, Button, Checkbox, Modal, Progress, Select, Steps } from "antd";
import { useEffect, useRef, useState, type ChangeEvent } from "react";

import { ApiErrorState, LoadingState, StatusPill, useReturnFocus } from "@/components/ui-kit";
import type {
  MasterBulkReport,
  MasterBulkRequest,
  MasterFileParseResult,
  MasterType,
  MasterTypeInfo,
  MasterTypes,
  ParsedSheet,
} from "@/contracts";
import type { ApiError } from "@/providers/data-provider";

import {
  autoMap,
  blocked,
  isTable,
  mapRows,
  matchScore,
  READY_SCORE,
  suggest,
  summary,
  targetsOf,
  type Mapping,
} from "./add-files-tools";
import {
  bulkRows,
  entriesResource,
  LAYOUT_URL,
  parseFile,
  scanProgressText,
  uploadDocument,
  uploadMessage,
  type ScanProgress,
  type ScanError,
} from "./masters-api";

type Picked = { key: string; file: File; path: string; allowed: boolean };
type Fetched = {
  key: string;
  path: string;
  ok: boolean;
  note: string;
  retryable?: boolean;
  operation?: string;
  failure?: ApiError;
};
type Table = {
  id: string;
  file: File;
  sheet: ParsedSheet;
  type: MasterType;
  mapping: Mapping;
  ticked: boolean;
  blocked: string | null;
};
export type Outcome = {
  rows: number;
  validated?: MasterBulkReport;
  imported?: MasterBulkReport;
  error?: string;
  failure?: ApiError;
};

const STEPS = ["Source", "Permission", "Fetch", "Mapping"];
const message = (e: unknown) =>
  (e as ApiError).problem?.detail ?? (e as ApiError).problem?.title ?? (e as Error).message;
const aborted = (e: unknown) => (e as Error)?.name === "AbortError";

/** The 4-step Add files dialog; mounted while open, so closing it starts the next run fresh. */
export function AddFilesFlow({ projectId, onClose }: { projectId?: string; onClose: () => void }) {
  useReturnFocus();
  const invalidate = useInvalidate();
  const layout = useCustom<MasterTypes, ApiError>({ url: LAYOUT_URL, method: "get" });
  const types = layout.result.data?.types ?? [];
  const [step, setStep] = useState(0);
  const [picked, setPicked] = useState<Picked[]>([]);
  const [fetched, setFetched] = useState<Fetched[]>([]);
  const [busy, setBusy] = useState(false);
  const [sheets, setSheets] = useState<{ id: string; file: File; sheet: ParsedSheet }[]>([]);
  const [tables, setTables] = useState<Table[]>([]);
  const [outcomes, setOutcomes] = useState<Record<string, Outcome>>({});
  const [phase, setPhase] = useState<"map" | "validated" | "imported">("map");
  const stop = useRef<AbortController | null>(null);
  const inFlight = useRef(false);
  const uploads = useRef(new Map<string, { key: string; scanId?: string }>());
  const [scan, setScan] = useState<ScanProgress | null>(null); // the upload being scanned, if any
  useEffect(() => () => stop.current?.abort(), []); // leaving the flow ends the poll
  const allowed = picked.filter((p) => p.allowed);

  const pick = (e: ChangeEvent<HTMLInputElement>) => {
    const files = [...(e.target.files ?? [])];
    e.target.value = ""; // the same file can be picked again
    setPicked((old) => {
      const seen = new Set(old.map((p) => p.key));
      const added = files
        .map((file) => {
          const path = file.webkitRelativePath || file.name;
          return { key: `${path}:${file.size}:${file.lastModified}`, file, path, allowed: true };
        })
        .filter((p) => !seen.has(p.key));
      return [...old, ...added];
    });
  };

  /** One file at a time: tables to the parse preview, documents to the master-documents upload. */
  const fetchAll = async (retry = false) => {
    if (inFlight.current) return;
    inFlight.current = true;
    setStep(2);
    setBusy(true);
    const retained = retry ? fetched.filter((f) => f.ok || !f.retryable) : [];
    setFetched(retained);
    const controller = new AbortController();
    stop.current = controller;
    const found: typeof sheets = retry ? [...sheets] : [];
    const pending = retry
      ? allowed.filter((p) => fetched.some((f) => f.key === p.key && f.retryable))
      : allowed;
    for (const p of pending) {
      if (controller.signal.aborted) {
        setFetched((f) => [
          ...f,
          { key: p.key, path: p.path, ok: false, note: "Stopped", retryable: true },
        ]);
        continue;
      }
      try {
        if (isTable(p.path)) {
          const result: MasterFileParseResult = await parseFile(
            p.file,
            "preview",
            controller.signal,
          );
          for (const sheet of result.sheets)
            found.push({ id: `${p.key}#${sheet.name}`, file: p.file, sheet });
          const n = result.sheets.length;
          const note = [`${n} table${n === 1 ? "" : "s"} read`, ...(result.warnings ?? [])].join(
            " · ",
          );
          setFetched((f) => [...f, { key: p.key, path: p.path, ok: true, note }]);
        } else {
          const receipt = uploads.current.get(p.key) ?? {
            key: crypto.randomUUID(),
            scanId: undefined,
          };
          uploads.current.set(p.key, receipt);
          const doc = await uploadDocument(p.file, controller.signal, {
            onProgress: setScan,
            idempotencyKey: receipt.key,
            resumeScanId: receipt.scanId,
            onAccepted: (id) => {
              receipt.scanId = id;
            },
          });
          const note = `Uploaded · routed to ${doc.master_type ?? "a master"} after the scan`;
          setFetched((f) => [...f, { key: p.key, path: p.path, ok: true, note }]);
        }
      } catch (e) {
        const note = aborted(e)
          ? "Stopped"
          : isTable(p.path)
            ? message(e)
            : uploadMessage(e as ApiError);
        const error = e as ScanError;
        const retryable =
          !error.scanTerminal &&
          (aborted(e) ||
            !error.statusCode ||
            error.statusCode >= 500 ||
            [408, 429].includes(error.statusCode));
        setFetched((f) => [
          ...f,
          {
            key: p.key,
            path: p.path,
            ok: false,
            note,
            retryable,
            failure: error,
            operation: uploads.current.get(p.key)?.scanId,
          },
        ]);
      }
      setScan(null);
    }
    setSheets(found);
    inFlight.current = false;
    setBusy(false);
  };

  /** The suggested master and mapping of every sheet, once master-types is in (it may load after the fetch). */
  const review = () => {
    setTables(
      sheets.flatMap(({ id, file, sheet }) => {
        const best = suggest(sheet, types);
        const why = blocked(sheet);
        if (!best) return [];
        const ticked = !why && best.score >= READY_SCORE; // under 60% the Admin maps it first
        return [{ id, file, sheet, type: best.type, mapping: best.mapping, ticked, blocked: why }];
      }),
    );
    setStep(3);
  };

  const update = (id: string, change: Partial<Table>) => {
    if (inFlight.current) return;
    setTables((all) => all.map((t) => (t.id === id ? { ...t, ...change } : t)));
    setOutcomes({});
  };
  const ticked = tables.filter((t) => t.ticked && !t.blocked);

  /** Validate-only, then (on confirm) upsert. Each re-reads its file in full: never part of a table. */
  const valid =
    ticked.length > 0 &&
    ticked.every((t) => outcomes[t.id]?.validated && !outcomes[t.id]?.validated?.errors.length);
  const run = async (mode: "validate-only" | "upsert") => {
    if (inFlight.current || !ticked.length || (mode === "upsert" && !valid)) return;
    inFlight.current = true;
    setBusy(true);
    const full = new Map<File, Promise<MasterFileParseResult>>();
    const next: Record<string, Outcome> = { ...outcomes };
    for (const t of ticked) {
      if (mode === "upsert" && next[t.id]?.imported?.applied) continue;
      try {
        if (!full.has(t.file)) full.set(t.file, parseFile(t.file, "all"));
        const sheet = (await full.get(t.file)!).sheets.find((s) => s.name === t.sheet.name);
        if (!sheet || sheet.truncated || sheet.rows.length < sheet.row_count)
          throw new Error("The table was not sent in full, so nothing of it is imported");
        const rows = mapRows(sheet.rows, t.mapping) as MasterBulkRequest["rows"]; // blocked() refused 0 rows
        const report = await bulkRows(t.type, { mode, rows }, projectId);
        next[t.id] = {
          ...(mode === "upsert" ? { validated: next[t.id]?.validated } : {}),
          rows: rows.length,
          [mode === "upsert" ? "imported" : "validated"]: report,
        };
      } catch (e) {
        next[t.id] = {
          ...next[t.id],
          rows: next[t.id]?.rows ?? 0,
          error: message(e),
          failure: e as ApiError,
        };
      }
      setOutcomes({ ...next });
    }
    if (mode === "upsert")
      for (const type of new Set(ticked.map((t) => t.type)))
        void invalidate({ resource: entriesResource(type), invalidates: ["list"] });
    const complete = ticked.every((t) => !next[t.id]?.error && next[t.id]?.imported?.applied);
    setPhase(mode === "upsert" && complete ? "imported" : "validated");
    inFlight.current = false;
    setBusy(false);
  };

  const footer = () => {
    if (step === 0)
      return (
        <Button type="primary" disabled={!picked.length} onClick={() => setStep(1)}>
          Next
        </Button>
      );
    if (step === 1)
      return (
        <>
          <Button onClick={() => setStep(0)}>Back</Button>
          <Button type="primary" disabled={!allowed.length} onClick={() => void fetchAll()}>
            Allow and fetch {allowed.length} file{allowed.length === 1 ? "" : "s"}
          </Button>
        </>
      );
    if (step === 2)
      return busy ? (
        <Button danger onClick={() => stop.current?.abort()}>
          Stop
        </Button>
      ) : (
        <>
          {fetched.some((f) => f.retryable) && (
            <Button onClick={() => void fetchAll(true)}>Retry incomplete files</Button>
          )}
          {sheets.length > 0 ? (
            <Button type="primary" disabled={!types.length} onClick={review}>
              Review the mapping
            </Button>
          ) : (
            <Button onClick={onClose}>Close</Button>
          )}
        </>
      );
    if (phase === "imported") return <Button onClick={onClose}>Close</Button>;
    if (phase === "validated")
      return (
        <>
          <Button disabled={busy} onClick={() => setPhase("map")}>
            Back to the mapping
          </Button>
          {valid ? (
            <Button
              type="primary"
              disabled={busy}
              loading={busy}
              onClick={() => void run("upsert")}
            >
              {ticked.some((t) => outcomes[t.id]?.error)
                ? "Retry incomplete imports"
                : "Confirm import"}
            </Button>
          ) : (
            <Button
              type="primary"
              disabled={busy}
              loading={busy}
              onClick={() => void run("validate-only")}
            >
              Check tables again
            </Button>
          )}
        </>
      );
    return (
      <Button
        type="primary"
        loading={busy}
        disabled={busy || !ticked.length}
        onClick={() => void run("validate-only")}
      >
        Check {ticked.length} table{ticked.length === 1 ? "" : "s"}
      </Button>
    );
  };

  return (
    <Modal
      open
      title="Add files"
      className="af-modal"
      width={800}
      onCancel={() => {
        if (!inFlight.current) onClose();
      }}
      closable={!busy}
      keyboard={!busy}
      maskClosable={false}
      footer={footer()}
    >
      <p className="af-progress" role="status">
        Step {step + 1} of {STEPS.length}: {STEPS[step]}
      </p>
      <Steps
        size="small"
        current={step}
        items={STEPS.map((title) => ({ title }))}
        style={{ marginBottom: 16 }}
      />
      {step === 0 && <Source picked={picked} onPick={pick} />}
      {step === 1 && (
        <Permission
          picked={picked}
          onToggle={(key, on) =>
            setPicked((all) => all.map((p) => (p.key === key ? { ...p, allowed: on } : p)))
          }
        />
      )}
      {step === 2 && <Fetch total={allowed.length} fetched={fetched} busy={busy} scan={scan} />}
      {step === 3 &&
        (layout.query.isLoading ? (
          <LoadingState />
        ) : layout.query.isError ? (
          <ApiErrorState error={layout.query.error} onRetry={() => layout.query.refetch()} />
        ) : (
          <MappingStep
            tables={tables}
            types={types}
            outcomes={outcomes}
            locked={phase !== "map" || busy}
            onChange={update}
          />
        ))}
    </Modal>
  );
}

function Source({
  picked,
  onPick,
}: {
  picked: Picked[];
  onPick: (e: ChangeEvent<HTMLInputElement>) => void;
}) {
  return (
    <div className="af-step">
      <p className="af-kicker">Upload project documents</p>
      <div className="af-sources">
        <label className="af-source">
          <IconFiles size={20} aria-hidden />
          <strong>Choose files</strong>
          <span>Pick several files at once</span>
          <input type="file" multiple className="af-input" onChange={onPick} />
        </label>
        <label className="af-source">
          <IconFolder size={20} aria-hidden />
          <strong>Choose folder</strong>
          <span>Every document in the folder you pick</span>
          <input
            type="file"
            multiple
            className="af-input"
            onChange={onPick}
            {...{ webkitdirectory: "", directory: "" }}
          />
        </label>
      </div>
      <p className="af-kicker">Or extract from a source</p>
      <div className="af-sources">
        {[
          { name: "SharePoint", Icon: IconBrandOnedrive },
          { name: "Google Drive", Icon: IconBrandGoogleDrive },
        ].map(({ name, Icon }) => (
          <div key={name} className="af-source" aria-disabled="true">
            <Icon size={20} aria-hidden />
            <strong>{name}</strong>
            <StatusPill tone="muted">Not connected</StatusPill>
            <span>Company sign-in and a backend service are needed first.</span>
          </div>
        ))}
      </div>
      <p className="af-note">
        Tables (.xlsx, .csv, .json) are mapped into the masters; other files are scanned and filed
        under Documents. Zip archives are not supported yet.
      </p>
      {picked.length > 0 && (
        <p className="af-note" role="status">
          {picked.length} file{picked.length === 1 ? "" : "s"} picked
        </p>
      )}
    </div>
  );
}

function Permission({
  picked,
  onToggle,
}: {
  picked: Picked[];
  onToggle: (key: string, on: boolean) => void;
}) {
  return (
    <div className="af-step">
      <p>Tick which files may be read. Unticked files are never opened.</p>
      <ul className="af-files" aria-label="Picked files">
        {picked.map((p) => (
          <li key={p.key}>
            <Checkbox checked={p.allowed} onChange={(e) => onToggle(p.key, e.target.checked)}>
              {p.path}
            </Checkbox>
            <span className="af-meta">{isTable(p.path) ? "table" : "document"}</span>
          </li>
        ))}
      </ul>
      <p className="af-kicker">What this allows</p>
      <ul className="af-allows">
        <li>Reading the ticked files for this job only, to map them into the masters</li>
        <li>Scanning documents for malware before they are parsed and routed</li>
        <li>Adding rows only after you review the mapping and confirm the import</li>
      </ul>
    </div>
  );
}

function Fetch({
  total,
  fetched,
  busy,
  scan,
}: {
  total: number;
  fetched: Fetched[];
  busy: boolean;
  scan: ScanProgress | null;
}) {
  return (
    <div className="af-step">
      <Progress
        percent={total ? Math.round((100 * fetched.length) / total) : 0}
        status={busy ? "active" : undefined}
        aria-label="Fetch progress"
      />
      <p role="status">
        {busy
          ? `Fetching ${fetched.length + 1} of ${total}…${scan ? ` ${scanProgressText(scan)}` : ""}`
          : `${fetched.length} of ${total} done`}
      </p>
      <ul className="af-files" aria-label="Fetched files">
        {fetched.map((f) => (
          <li key={f.key}>
            <StatusPill tone={f.ok ? "ok" : "err"}>{f.ok ? "Read" : "Not read"}</StatusPill>
            <span className="af-path">{f.path}</span>
            <span className="af-meta">
              {f.note}
              {f.operation && (
                <>
                  {" "}
                  · Operation: <code>{f.operation}</code>. Retry reads its status; the accepted job
                  continues on the server.
                </>
              )}
            </span>
            {f.failure && [401, 403].includes(f.failure.statusCode) && (
              <ApiErrorState error={f.failure} />
            )}
          </li>
        ))}
      </ul>
    </div>
  );
}

function MappingStep({
  tables,
  types,
  outcomes,
  locked,
  onChange,
}: {
  tables: Table[];
  types: MasterTypeInfo[];
  outcomes: Record<string, Outcome>;
  locked: boolean;
  onChange: (id: string, change: Partial<Table>) => void;
}) {
  const targets = targetsOf(types);
  const scored = tables.map((t) => ({ ...t, score: matchScore(t.sheet.headers, t.mapping) }));
  return (
    <div className="af-step" role="region" aria-label="Review table mappings" tabIndex={0}>
      <p role="status" className="af-summary">
        {summary(scored)}
      </p>
      {scored.map((t) => {
        const info = targets.find((i) => i.master_type === t.type);
        const outcome = outcomes[t.id];
        return (
          <section key={t.id} className="af-table" aria-label={`${t.file.name} · ${t.sheet.name}`}>
            <header>
              <Checkbox
                checked={t.ticked && !t.blocked}
                disabled={!!t.blocked || locked}
                onChange={(e) => onChange(t.id, { ticked: e.target.checked })}
              >
                <strong>{t.sheet.name}</strong>
              </Checkbox>
              <span className="af-meta">
                {t.file.name} · {t.sheet.row_count} row{t.sheet.row_count === 1 ? "" : "s"}
              </span>
              <Select
                size="small"
                aria-label={`Master for ${t.sheet.name}`}
                value={t.type}
                disabled={locked}
                style={{ minWidth: 150 }}
                options={targets.map((i) => ({ value: i.master_type, label: i.tab }))}
                onChange={(type: MasterType) => {
                  const next = targets.find((i) => i.master_type === type)!;
                  onChange(t.id, { type, mapping: autoMap(t.sheet.headers, next) });
                }}
              />
              <StatusPill tone={t.score >= READY_SCORE ? "ok" : "warn"}>
                {t.score}% match
              </StatusPill>
            </header>
            {t.blocked && <Alert type="warning" showIcon message={t.blocked} />}
            {!t.blocked && info && (
              <ColumnMapping
                headers={t.sheet.headers}
                info={info}
                mapping={t.mapping}
                disabled={locked}
                onChange={(mapping) => onChange(t.id, { mapping })}
              />
            )}
            {outcome && <OutcomeLine outcome={outcome} />}
          </section>
        );
      })}
    </div>
  );
}

/** Each file column mapped onto one of the master's columns, or ignored (Add files and Import, #784). */
export function ColumnMapping({
  headers,
  info,
  mapping,
  disabled,
  onChange,
}: {
  headers: string[];
  info: MasterTypeInfo;
  mapping: Mapping;
  disabled?: boolean;
  onChange: (mapping: Mapping) => void;
}) {
  return (
    <div className="af-columns">
      {headers.map((h) => (
        <label key={h}>
          <span className="af-path">{h}</span>
          <Select
            size="small"
            aria-label={`Column for ${h}`}
            value={mapping[h] ?? ""}
            disabled={disabled}
            options={[
              { value: "", label: "Ignore" },
              ...info.columns.map((c) => ({ value: c.field, label: c.header })),
            ]}
            onChange={(field: string) => onChange({ ...mapping, [h]: field })}
          />
        </label>
      ))}
    </div>
  );
}

/** The server's bulk report: a changed value on an existing id is reported, never overwritten (#782). */
export function OutcomeLine({ outcome }: { outcome: Outcome }) {
  if (outcome.failure && [401, 403].includes(outcome.failure.statusCode))
    return <ApiErrorState error={outcome.failure} />;
  if (outcome.error) return <Alert type="error" showIcon message={outcome.error} />;
  const report = outcome.imported ?? outcome.validated;
  if (!report) return null;
  const done = !!outcome.imported;
  return (
    <div className="af-outcome" role="status">
      <p>
        {done ? "Imported" : "Checked"}: {report.created.length} new
        {done ? "" : " (nothing written yet)"} · {report.skipped_exact} already there, skipped ·{" "}
        {report.conflicts.length} changed on an existing id · {report.errors.length} with errors
      </p>
      {report.conflicts.length > 0 && (
        <ul>
          {report.conflicts.map((c) => (
            <li key={`c${c.row}`}>
              Row {c.row}: {c.stable_id} exists with other values ({c.fields.join(", ")}): reported,
              not overwritten
            </li>
          ))}
        </ul>
      )}
      {report.errors.length > 0 && (
        <ul>
          {report.errors.map((e, i) => (
            <li key={`e${i}`}>
              Row {e.row}
              {e.field ? ` · ${e.field}` : ""}: {e.message}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
