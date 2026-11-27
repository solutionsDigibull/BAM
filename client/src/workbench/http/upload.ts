// One file to the project: announce it (POST uploads -> token), then send it to tusd with that token as tus
// metadata. Only the upload token reaches tusd: no credentials, no Authorization header (the browser never
// holds the Keycloak token, and tusd must not see it).
import Uppy from "@uppy/core";
import Tus from "@uppy/tus";

import type { UploadToken } from "@/contracts";

import type { UploadRecord } from "../api/types";
import { REASONS, reasonFor } from "./documents";
import { ApiFailure, postJson } from "./http";

/** The server refused the file (a 4xx: the project is full, the type or size is not allowed). Retrying sends the
 *  same answer, so the file is listed once with this reason, never as an interrupted upload. */
export class UploadRefused extends Error {
  constructor(message: string) {
    super(message);
    this.name = "UploadRefused";
  }
}

const failure = (status: number | undefined, message: string): Error =>
  status !== undefined && status >= 400 && status < 500 ? new UploadRefused(message) : new Error(message);

const tusStatus = (error: unknown): number | undefined =>
  (error as { originalResponse?: { getStatus(): number } | null } | null)?.originalResponse?.getStatus();

/** A failed tus request as an error: a refusal for a 4xx, otherwise an interruption that a retry resumes. */
export const tusFailure = (error: unknown): Error => failure(tusStatus(error), describeTusError(error));

/** Reason for a tus request tusd or the API's hook refused: problem+json from the hook, or tusd's own 413. */
export function describeTusError(error: unknown): string {
  const response = (
    error as { originalResponse?: { getStatus(): number; getBody(): string } | null } | null
  )?.originalResponse;
  const status = response?.getStatus();
  if (status === 413) return REASONS.FILE_TOO_LARGE!;
  try {
    const problem = JSON.parse(response?.getBody() ?? "") as { code?: string; detail?: string };
    return reasonFor(problem.code, problem.detail ?? "Upload failed");
  } catch {
    return status ? `Upload failed (${status})` : "Upload interrupted: it resumes when you retry";
  }
}

export interface UploadInput {
  name: string;
  size: number;
  type?: string;
  data: Blob;
  /** #1217: the file's path inside the folder the FDE picked (`File.webkitRelativePath`). */
  path?: string;
}

const UPLOAD_PATH_MAX = 1024; // UPLOAD_PATH_MAX in server/contracts/sbam_contracts/documents.py
const CONTROL = new RegExp(`[${String.fromCharCode(0)}-${String.fromCharCode(0x1f)}${String.fromCharCode(0x7f)}-${String.fromCharCode(0x9f)}]`);

/** #1217: the folder path to send with a file, or undefined when it has no folder or the server would refuse it
 *  (same rules as `UploadFile.path`): the file still uploads, listed by its name only. */
export function folderPathOf(name: string, path: string | undefined): string | undefined {
  const p = path?.trim();
  if (!p || p === name || p.length > UPLOAD_PATH_MAX || p.includes("\\") || CONTROL.test(p) || /^[A-Za-z]:/.test(p)) return undefined;
  const parts = p.split("/");
  if (parts.some(s => s === "" || s === "." || s === ".." || s.length > 255) || parts.at(-1) !== name) return undefined;
  return p;
}

export async function uploadOne(
  projectId: string,
  file: UploadInput,
  onProgress: (loaded: number, total: number) => void,
): Promise<UploadRecord> {
  const mime = file.type || "application/octet-stream";
  const path = folderPathOf(file.name, file.path);
  let answer: UploadToken;
  try {
    ({ body: answer } = await postJson<UploadToken>(`projects/${projectId}/uploads`, {
      files: [{ name: file.name, size: file.size, mime, ...(path ? { path } : {}) }],
    }));
  } catch (error) {
    const e = error as ApiFailure;
    throw failure(e.statusCode, reasonFor(e.problem?.code, e.problem?.detail ?? e.message));
  }
  if (!answer.accepted.length) {
    throw new UploadRefused(reasonFor(answer.rejected[0]?.code, REASONS.NOT_ACCEPTED));
  }

  const uppy = new Uppy({ autoProceed: false });
  uppy.use(Tus, {
    endpoint: answer.tus_endpoint,
    retryDelays: [0, 1000, 3000, 5000, 10000],
    limit: 1,
    withCredentials: false,
    removeFingerprintOnSuccess: true,
    allowedMetaFields: ["name", "type", "token", "project_id"],
  });
  uppy.addFile({
    name: file.name,
    type: mime,
    data: file.data,
    meta: { token: answer.token, project_id: projectId },
  });
  let tusError: unknown; // the tus error keeps the response (status, problem); the upload result only has its message
  uppy.on("upload-error", (_f, e) => {
    tusError = e;
  });
  uppy.on("upload-progress", (_f, p) => onProgress(p.bytesUploaded as number, p.bytesTotal as number));
  try {
    const result = await uppy.upload();
    const failed = result?.failed?.[0];
    if (failed) throw tusFailure(tusError ?? failed.error ?? failed);
  } catch (error) {
    throw error instanceof Error && !("originalResponse" in error)
      ? error
      : tusFailure(error);
  } finally {
    uppy.destroy();
  }
  // The document row appears when tusd has stored it; the next snapshot lists it with its scan state.
  return {
    id: `pending:${file.name}`,
    batchId: "project",
    name: file.name,
    path,
    size: file.size,
    status: "stored",
    uploadedAt: new Date().toISOString(),
    objectKey: "",
    parts: 1,
    scan: "scanning",
    released: false,
    clamavVerdict: "pending",
  };
}
