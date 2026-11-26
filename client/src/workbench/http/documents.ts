// A backend document as the workbench's upload row: the scan state, the verdict and whether it was released
// to the knowledge build. The backend owns the state; nothing here invents a verdict.
import type { DocumentOut, DocumentVersionState } from "@/contracts";

import type { DeletedFile, ParseInfo, ScanEvent, UploadRecord } from "../api/types";
import { isReleased } from "../api/scanGate";
import { ApiFailure } from "./http";

/** What the FDE reads for each reason the server refuses or rejects a file. */
export const REASONS: Record<string, string> = {
  FILE_TOO_LARGE: "Larger than 15 MB",
  UNSUPPORTED_TYPE: "File type not supported",
  FILE_LIMIT_REACHED: "This project already has 20 files",
  DUPLICATE: "Already in this project",
  FORBIDDEN: "This upload is not allowed for this project",
  PROJECT_ARCHIVED: "This project is archived and read-only",
  NOT_FOUND: "Project not found",
  VALIDATION_ERROR: "This file name or size is not valid",
  NOT_ACCEPTED: "The server did not accept this file",
};

export const reasonFor = (code: string | undefined | null, fallback = "Upload failed"): string =>
  (code && REASONS[code]) || fallback;

/** What the FDE reads for each reason the loader could not read a file. */
export const PARSE_REASONS: Record<string, string> = {
  CORRUPT: "The file is damaged and cannot be read",
  ENCRYPTED: "The file is password protected",
  EMPTY: "The file has no readable content",
  TIMEOUT: "Reading the file took too long",
  PARSE_ERROR: "The file could not be read",
  OCR_UNAVAILABLE: "Scanned pages could not be read: text recognition is not available",
};

/** The loader's verdict for a document that has been released to parsing; undefined before that. */
export function parseInfoOf(d: DocumentOut): ParseInfo | undefined {
  if (d.state !== "PARSING" && d.state !== "PARSED" && d.state !== "PARSE_FAILED") return undefined;
  const r = d.parse_report;
  return {
    state: d.state,
    reason: d.state === "PARSE_FAILED" ? (d.parse_code && PARSE_REASONS[d.parse_code]) || PARSE_REASONS.PARSE_ERROR : undefined,
    pages: r?.pages ?? 0,
    sheets: r?.sheets ?? 0,
    tables: r?.tables ?? 0,
    warnings: r?.warnings ?? [],
    ocrPages: r?.ocr_pages?.length ?? 0,
    unreadablePages: r?.unreadable_pages?.length ?? 0,
  };
}

const RELEASED: ReadonlySet<DocumentVersionState> = new Set(["PARSING", "PARSED", "PARSE_FAILED"]);
const GONE: ReadonlySet<DocumentVersionState> = new Set(["DELETED", "PURGED"]);

/** Documents in the recycle bin are not part of the batch. */
export const isActive = (d: DocumentOut): boolean => !GONE.has(d.state) && !d.deleted_at;

export function toUploadRecord(d: DocumentOut): UploadRecord {
  const released = RELEASED.has(d.state);
  const rejected = d.state === "REJECTED";
  const failedScan = d.state === "SCAN_FAILED";
  return {
    id: d.id,
    batchId: "project",
    name: d.title,
    path: d.archive_path ?? undefined, // #1194: an archive member's folder path, so same-name members differ
    size: d.size,
    status: "stored",
    uploadedAt: d.created_at,
    objectKey: "", // the storage path is not exposed to the browser
    parts: 1,
    scan: rejected ? "blocked" : released ? "verified" : "scanning",
    threat: rejected ? reasonFor(d.reject_code, "Rejected by the scan") : undefined,
    scanError: failedScan ? "The scan did not finish." : undefined,
    released,
    parse: parseInfoOf(d),
    relevance: d.relevance ?? undefined,
    clamavVerdict: rejected ? "threat" : released ? "clean" : "pending",
  };
}

/** One event per document from its current state (the backend keeps no scan log to read). */
export function scanEventsOf(documents: DocumentOut[]): ScanEvent[] {
  return documents.filter(isActive).map((d) => ({
    id: `${d.id}:${d.state}`,
    fileId: d.id,
    name: d.title,
    kind:
      d.state === "REJECTED"
        ? "threat"
        : d.state === "SCAN_FAILED"
          ? "error"
          : RELEASED.has(d.state)
            ? "clean"
            : d.state === "SCANNING"
              ? "started"
              : "staged",
    at: d.created_at,
  }));
}

/** The recycle bin: deleted documents still inside their 90 days, newest deletion first. A purged one cannot come back. */
export function deletedOf(documents: DocumentOut[]): DeletedFile[] {
  return documents
    .filter((d) => d.deleted_at && d.state !== "PURGED")
    .map((d) => ({ id: d.id, name: d.title, size: d.size, deletedAt: d.deleted_at!, purgeAfter: d.purge_after ?? undefined }))
    .sort((a, b) => b.deletedAt.localeCompare(a.deletedAt));
}

/** What the FDE reads when a restore is refused. */
export function restoreReason(error: unknown): string {
  const f = error as Partial<ApiFailure> | null;
  if (f?.statusCode === 410) return "This file was permanently deleted and cannot be restored.";
  if (f?.problem?.code === "FILE_LIMIT_REACHED") return `${REASONS.FILE_LIMIT_REACHED}. Remove one before restoring this file.`;
  if (f?.statusCode === 409) return "This file is not in the recycle bin.";
  if (f?.statusCode === 403) return "You are not allowed to restore files in this project.";
  if (f?.statusCode === 404) return "This file no longer exists.";
  return f?.problem?.detail ?? f?.message ?? "The file could not be restored.";
}

/** Why a file cannot be opened yet, or undefined when it can: only a clean, released file has a link. */
export function openBlock(u: UploadRecord): string | undefined {
  if (isReleased(u)) return undefined;
  if (u.scanError) return "The scan did not finish. Retry the scan to open this file.";
  if (u.scan === "blocked" || u.clamavVerdict === "threat") return "Blocked by the scan and quarantined. This file cannot be opened.";
  return "Still being checked. This file can be opened once the scan is clean.";
}

/** What the FDE reads when the server refuses a link (409 deleted, blocked or not scanned; 410 purged). */
export function accessReason(error: unknown): string {
  const f = error as Partial<ApiFailure> | null;
  if (f?.statusCode === 404) return "This file no longer exists.";
  if (f?.statusCode === 403) return "You are not allowed to open files in this project.";
  if (f?.statusCode === 410) return "This file was permanently deleted and cannot be opened.";
  if (f?.statusCode === 409) return f.problem?.detail ?? "This file cannot be opened right now.";
  return f?.problem?.detail ?? f?.message ?? "The file could not be opened.";
}
