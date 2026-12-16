import type {
  ImportMode,
  ImportReport,
  MasterBulkReport,
  MasterBulkRequest,
  MasterDocumentOut,
  MasterFileParseResult,
  MasterStatus,
  MasterType,
  MastersImportAccepted,
  MastersScanState,
  MastersScanStatus,
} from "@/contracts";
import { API_BASE, toApiError, type ApiError } from "@/providers/data-provider";

export const LAYOUT_URL = "admin/master-types";
export const FILETYPES_URL = "admin/filetypes";
/** The query a project-scoped masters page adds to its list, create and import calls. */
export const scopeQuery = (projectId?: string) =>
  projectId ? { project_id: projectId } : undefined;
export const entriesResource = (type: MasterType) => `admin/masters/${type}`;

// The screen's tabs; Tooling has no screen yet (docs/reference/ui/README.md, open point on #65).
export const SCREEN_TYPES: MasterType[] = ["ORGANIZATION", "RULES", "AGENTS", "SKILLS"];

export const STATUS_COLOR: Record<MasterStatus, string> = {
  PROPOSED: "blue",
  APPROVED: "green",
  ILLUSTRATIVE: "default",
  RETIRED: "red",
};

export const emptyMessage = (tab: string) =>
  `No ${tab} entries yet. Import the BAM 0.2 workbook or download the template to start one.`;

/** A cell as plain text: never HTML, objects (the RAG Reference) as their JSON. */
export const cellText = (value: unknown): string =>
  value === null || value === undefined
    ? ""
    : typeof value === "object"
      ? JSON.stringify(value)
      : String(value);

const fileName = (res: Response, fallback: string) =>
  /filename="([^"]+)"/.exec(res.headers.get("content-disposition") ?? "")?.[1] ?? fallback;

/** Downloads a file through the proxy (the session token stays server-side, so no plain link). */
export async function download(path: string, fallback: string): Promise<string> {
  const res = await fetch(`${API_BASE}/${path}`);
  if (!res.ok) throw await toApiError(res);
  const name = fileName(res, fallback);
  const url = URL.createObjectURL(await res.blob());
  const link = Object.assign(document.createElement("a"), { href: url, download: name });
  link.click();
  URL.revokeObjectURL(url);
  return name;
}

export const versionsUrl = (type: MasterType, id: string) =>
  `${entriesResource(type)}/${id}/versions`;

// Mirrors sbam_contracts.masters.extract_status: only a trailing `Status: X` counts.
const TRAILING_STATUS = /(^|[\s;])Status:\s*\S+?\.?\s*$/i;
const title = (s: MasterStatus) => s[0] + s.slice(1).toLowerCase();

/** Misc text with its trailing status replaced (or added): what a status-chip edit saves. */
export function withStatus(misc: string, status: MasterStatus): string {
  const rest = misc
    .trim()
    .replace(TRAILING_STATUS, "$1")
    .trim()
    .replace(/[;\s]+$/, "");
  if (!rest) return `Status: ${title(status)}`;
  return `${rest}${rest.endsWith(".") ? "" : ";"} Status: ${title(status)}`; // "TBD. Status: X"
}

export const RAG_KEYS = [
  "Example",
  "Links / Path",
  "Entity / Node Type",
  "Security / Access Level",
  "Refresh Frequency",
  "ID Field",
  "Parent Entity",
] as const;

export const RAG_TEMPLATE = JSON.stringify(
  Object.fromEntries(RAG_KEYS.map((k) => [k, ""])),
  null,
  2,
);

/** Why a RAG Reference cell is invalid, or null: empty, or a JSON object with exactly the 7 keys. */
export function ragError(text: string): string | null {
  if (!text.trim()) return null;
  let value: unknown;
  try {
    value = JSON.parse(text);
  } catch {
    return "RAG Reference is not valid JSON";
  }
  if (typeof value !== "object" || value === null || Array.isArray(value))
    return "RAG Reference must be a JSON object";
  const keys = Object.keys(value);
  const missing = RAG_KEYS.filter((k) => !keys.includes(k));
  const extra = keys.filter((k) => !(RAG_KEYS as readonly string[]).includes(k));
  if (missing.length) return `Missing key${missing.length > 1 ? "s" : ""}: ${missing.join(", ")}`;
  if (extra.length) return `Unknown key${extra.length > 1 ? "s" : ""}: ${extra.join(", ")}`;
  if (Object.values(value).some((v) => typeof v !== "string")) return "Every value must be text";
  return null;
}

export const MAX_WORKBOOK_BYTES = 15 * 1024 * 1024; // the server answers 413 above this too

/** Why a picked file can't be imported, or null (the server checks it all again). */
export function workbookProblem(file: { name: string; size: number }): string | null {
  if (!file.name.toLowerCase().endsWith(".xlsx")) return "Only .xlsx workbooks can be imported.";
  if (file.size > MAX_WORKBOOK_BYTES) return "The workbook is larger than 15 MB.";
  return null;
}

// --- scan runs (#609, ADR 0042) --------------------------------------------------------------

export const SCAN_POLL_MS = 1_500; // the status route is cheap: 1-2 s keeps the wait short
export const SCAN_FIRST_POLL_MS = 300; // most scans are done by then; later polls wait SCAN_POLL_MS
export const SCAN_MAX_WAIT_MS = 5 * 60_000; // clamd retries are over well before this
export type ScanProgress = { state: MastersScanState; elapsedMs: number };
export type ScanOptions = {
  signal?: AbortSignal;
  onProgress?: (progress: ScanProgress) => void;
  pollMs?: number;
  maxWaitMs?: number;
  /** Read an already accepted job instead of submitting the file again. Kept in memory by the caller. */
  resumeScanId?: string;
  idempotencyKey?: string;
  onAccepted?: (scanId: string) => void;
};
export type ScanError = ApiError & { scanTerminal?: boolean };

/** What a progress line says: the file is accepted, then scanned and written by a worker. */
export const scanProgressText = (p: ScanProgress) =>
  `${p.state === "QUEUED" ? "Waiting for a worker" : "Scanning and importing"}… ${Math.floor(p.elapsedMs / 1000)} s`;

/** A FAILED scan as the error the synchronous route used to answer: the problem+json, verbatim. */
function scanFailure(status: MastersScanStatus): ScanError {
  const problem = status.error ?? undefined;
  return {
    message: problem?.detail ?? problem?.title ?? "The scan failed",
    statusCode: problem?.status ?? 500,
    problem,
    scanTerminal: true,
  };
}

/** Resolves after `ms`, or rejects with an AbortError as soon as the signal aborts. */
const pause = (ms: number, signal?: AbortSignal) =>
  new Promise<void>((resolve, reject) => {
    if (signal?.aborted) return reject(new DOMException("Aborted", "AbortError"));
    const done = () => {
      signal?.removeEventListener("abort", stop);
      resolve();
    };
    const timer = setTimeout(done, ms);
    const stop = () => {
      clearTimeout(timer);
      reject(new DOMException("Aborted", "AbortError"));
    };
    signal?.addEventListener("abort", stop, { once: true });
  });

/**
 * The one way the Admin sends a file to the masters scan: POST with `Prefer: respond-async` and a
 * caller-stable `Idempotency-Key` (fresh by default), then GET /admin/masters/scans/{scan_id} every `pollMs` until DONE (the
 * status is returned) or FAILED (throws the problem). A 403 or 404 from either call, the wait
 * running out and an abort (unmount, Cancel) end the poll too; nothing keeps polling afterwards.
 * A caller retaining `onAccepted` can pass `resumeScanId` to retry only the status read.
 */
export async function runScan(
  path: string,
  form: FormData,
  {
    signal,
    onProgress,
    pollMs = SCAN_POLL_MS,
    maxWaitMs = SCAN_MAX_WAIT_MS,
    resumeScanId,
    idempotencyKey,
    onAccepted,
  }: ScanOptions = {},
): Promise<MastersScanStatus> {
  const started = Date.now();
  const report = (state: MastersScanState) =>
    onProgress?.({ state, elapsedMs: Date.now() - started });
  let scanId = resumeScanId;
  if (!scanId) {
    const res = await fetch(`${API_BASE}/${path}`, {
      method: "POST",
      body: form,
      signal,
      headers: {
        accept: "application/json",
        prefer: "respond-async",
        "idempotency-key": idempotencyKey ?? crypto.randomUUID(),
      },
      credentials: "same-origin",
    });
    if (!res.ok) throw await toApiError(res);
    const accepted = (await res.json()) as MastersImportAccepted;
    scanId = accepted.scan_id;
    onAccepted?.(scanId);
    report(accepted.state);
  }
  for (let polls = 0; ; polls++) {
    await pause(polls === 0 ? Math.min(SCAN_FIRST_POLL_MS, pollMs) : pollMs, signal);
    const poll = await fetch(`${API_BASE}/admin/masters/scans/${encodeURIComponent(scanId)}`, {
      signal,
      headers: { accept: "application/json" },
      credentials: "same-origin",
    });
    if (!poll.ok) throw await toApiError(poll);
    const status = (await poll.json()) as MastersScanStatus;
    if (status.state === "DONE") return status;
    if (status.state === "FAILED") throw scanFailure(status);
    report(status.state);
    if (Date.now() - started >= maxWaitMs)
      throw {
        message: `Still scanning after ${Math.round(maxWaitMs / 60_000)} minutes. The file was accepted: check back in a moment.`,
        statusCode: 408,
      } satisfies ApiError;
  }
}

/** POST /admin/masters/import as multipart (Refine's custom() only sends JSON); polls the scan. */
export async function importWorkbook(
  file: File,
  mode: ImportMode,
  projectId?: string,
  options?: ScanOptions,
): Promise<ImportReport> {
  const form = new FormData();
  form.append("file", file);
  form.append("mode", mode);
  if (projectId) form.append("project_id", projectId);
  const done = await runScan("admin/masters/import", form, options);
  if (!done.import_report) throw { message: "The scan finished without a report", statusCode: 500 };
  return done.import_report;
}

// --- master documents (E3.11) ----------------------------------------------------------------

export const DOCUMENTS = "admin/master-documents";
export const ROUTED_TYPES = ["ORGANIZATION", "RULES", "AGENTS", "SKILLS"] as const;
export const DOCUMENT_POLL_MS = 5_000;
export const MAX_DOCUMENT_BYTES = 15 * 1024 * 1024; // TD §7.3.2; the server answers 413 above it
// ponytail: parsing is #291; until it lands a CLEAN row stays PENDING. Rows older than this count as
// settled ("waiting for a loader") so an open tab stops polling. Drop the window once #291 parses.
export const PENDING_WINDOW_MS = 10 * 60_000;

/** True while a row can still change on its own: scan unfinished, parsing, or freshly queued. */
export const isActive = (d: MasterDocumentOut, now = Date.now()) =>
  d.scan_status == null ||
  d.parse_status === "PARSING" ||
  (d.parse_status === "PENDING" &&
    d.scan_status === "CLEAN" &&
    now - Date.parse(d.created_at) < PENDING_WINDOW_MS);

/** What to tell the Admin about a refused file, per status the upload can answer. */
export function uploadMessage(error: ApiError): string {
  if (error.statusCode === 413) return "Larger than 15 MB";
  if (error.statusCode === 415) return "File type not supported yet";
  if (error.statusCode === 403) return "Forbidden: only an Admin can upload master documents";
  if (error.statusCode === 404) return "The scan was not found (it may have expired)";
  if (error.problem?.code === "MALWARE") return "Quarantined: the file contains malware";
  return error.problem?.detail ?? error.problem?.title ?? error.message ?? "Upload failed";
}

/** POST /admin/master-documents (multipart; the server scans, routes and stores it); polls the scan. */
export async function uploadDocument(
  file: File,
  signal?: AbortSignal,
  options: Omit<ScanOptions, "signal"> = {},
): Promise<MasterDocumentOut> {
  const form = new FormData();
  form.append("file", file);
  const done = await runScan(DOCUMENTS, form, { ...options, signal });
  if (!done.document) throw { message: "The scan finished without a document", statusCode: 500 };
  return done.document;
}

// --- Admin Masters navigation (#972 PR 2) ----------------------------------------------------

/** Each master is a route segment under the tenant (or a project's) masters page, in the BuLLM Masters order. */
export const MASTERS = {
  organization: "Organisations",
  rules: "Rules",
  skills: "Skills",
  tools: "Tool Factory",
  documents: "Documents",
} as const;
export type MasterSlug = keyof typeof MASTERS;
export const isMasterSlug = (s: string): s is MasterSlug => Object.hasOwn(MASTERS, s);

/** The ⓘ summaries, from the approved Admin_Masters UI (App.tsx TIPS). */
export const TIPS: Record<MasterSlug | "masters", string> = {
  masters: "All master tables from the BuLLM source workbook.",
  organization: "Business units, locations, customers, systems and certifications.",
  rules:
    "Rules the agents follow, grouped by family: drafts wait in Review until a human approves them, Hygiene tracks review dates, unused rules, duplicates and orphans.",
  skills:
    "Workflow skills in ISATVON format: Instruction, Source data, Automation, Tech stack, Variables, Outcome, Next. Rules live inside Organisations.",
  tools:
    "Tool Factory: the tool registry - agents, assistants, MCPs, OSS, skills, APIs, frameworks and enterprise systems.",
  documents: "Master documents: uploaded, scanned for malware, parsed and routed to a master.",
};

// --- Add files (#784 part 2) -------------------------------------------------------------------

/** POST /admin/masters/parse: the sheets of a table; `preview` (50 rows) maps, `all` imports. */
export async function parseFile(
  file: File,
  rows: "preview" | "all",
  signal?: AbortSignal,
): Promise<MasterFileParseResult> {
  const form = new FormData();
  form.append("file", file);
  const res = await fetch(`${API_BASE}/admin/masters/parse?rows=${rows}`, {
    method: "POST",
    body: form,
    headers: { accept: "application/json" },
    credentials: "same-origin",
    signal,
  });
  if (!res.ok) throw await toApiError(res);
  return (await res.json()) as MasterFileParseResult;
}

/** POST /admin/masters/{type}/bulk (#782): validate-only writes nothing; upsert adds new rows only. */
export async function bulkRows(
  type: MasterType,
  body: MasterBulkRequest,
  projectId?: string,
): Promise<MasterBulkReport> {
  const query = projectId ? `?project_id=${projectId}` : "";
  const res = await fetch(`${API_BASE}/${entriesResource(type)}/bulk${query}`, {
    method: "POST",
    body: JSON.stringify(body),
    headers: { accept: "application/json", "content-type": "application/json" },
    credentials: "same-origin",
  });
  if (!res.ok) throw await toApiError(res);
  return (await res.json()) as MasterBulkReport;
}
