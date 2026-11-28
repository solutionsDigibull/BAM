import superAdminRoutes from "./super-admin-routes.json";

const SAFE_SEGMENT = /^[A-Za-z0-9._~-]+$/;
// A path segment of /api/v1 may also carry `#` (a SOW citation id is `<document version>#c<n>`). It is sent on as %23, never as a fragment.
const API_SEGMENT = /^[A-Za-z0-9._~#-]+$/;

/** Upstream path for `segments`, or null if it could leave /api/v1 (absolute URL, `..`, odd chars). */
export function upstreamPath(segments: readonly string[]): string | null {
  const [api, version, ...rest] = segments;
  if (api !== "api" || version !== "v1" || rest.length === 0) return null;
  if (!rest.every((s) => API_SEGMENT.test(s) && s !== "." && s !== "..")) return null;
  return `/api/v1/${rest.map(encodeURIComponent).join("/")}`;
}

const FILE_NAME = /^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$/;
const FILE_TYPE = /^[a-z]+\/[a-z0-9.+-]+(; charset=utf-8)?$/;

/**
 * Upstream path and query of a signed download (`/api/v1/files/<key>?exp=&sig=[&name=&type=]`, #398,
 * #402), or null. The key is the storage key (`<tenant>/<project>/…/<sha256>`), so each segment must
 * be plain. Only `exp` (digits), `sig` (the API's hex HMAC) and, together, `name` (a plain file name)
 * and `type` (a media type) are passed on, nothing else from the request: the API checks that they
 * are the ones that were signed.
 */
export function signedFileUpstream(
  segments: readonly string[],
  query: URLSearchParams,
): string | null {
  if (segments.length === 0) return null;
  if (!segments.every((s) => SAFE_SEGMENT.test(s) && s !== "." && s !== "..")) return null;
  const exp = query.get("exp");
  const sig = query.get("sig");
  if (!exp || !/^\d{1,12}$/.test(exp) || !sig || !/^[0-9a-f]{64}$/.test(sig)) return null;
  const name = query.get("name");
  const type = query.get("type");
  if ((name === null) !== (type === null)) return null; // both or neither
  const forwarded = new URLSearchParams({ exp, sig });
  if (name !== null && type !== null) {
    if (!FILE_NAME.test(name) || !FILE_TYPE.test(type)) return null;
    forwarded.set("name", name);
    forwarded.set("type", type);
  }
  return `/api/v1/files/${segments.join("/")}?${forwarded.toString()}`;
}

const UUID_SEGMENT = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

/**
 * Upstream path and query of a signed document link (`/api/v1/document-access/<id>?t=&p=&exp=&sig=`,
 * #895), or null. Only the document id, the tenant and project ids (UUIDs), `exp` (digits) and `sig`
 * (the API's hex HMAC) are passed on, nothing else from the request: the API checks that they are
 * the ones that were signed.
 */
export function signedDocumentUpstream(id: string, query: URLSearchParams): string | null {
  const t = query.get("t");
  const p = query.get("p");
  const exp = query.get("exp");
  const sig = query.get("sig");
  if (!UUID_SEGMENT.test(id) || !t || !UUID_SEGMENT.test(t) || !p || !UUID_SEGMENT.test(p))
    return null;
  if (!exp || !/^\d{1,12}$/.test(exp) || !sig || !/^[0-9a-f]{64}$/.test(sig)) return null;
  return `/api/v1/document-access/${id}?${new URLSearchParams({ t, p, exp, sig }).toString()}`;
}

const DENIED = superAdminRoutes.routes.map((r) => r.split("/").filter(Boolean));

/**
 * True when `segments` (`["api","v1",...]`) name a super-admin route (ADR 0049). The proxy answers 404
 * for these before it forwards anything, so the SPA can never reach them. Compared case-insensitively;
 * a path longer than a listed route is not a match (the API would 404 it), but a listed route with a
 * different final segment is not a match either.
 */
export function isSuperAdminRoute(segments: readonly string[]): boolean {
  const rest = segments.slice(2).map((s) => s.toLowerCase());
  return DENIED.some(
    (d) =>
      d.length === rest.length &&
      d.every((part, i) => (part.startsWith("{") ? rest[i] !== "" : part === rest[i])),
  );
}
