// Links into the workbench (#716). The workbench keeps its screen in the URL hash (#/workbench/sow), so a deep link
// to one SOW feature cannot be `/sow#F-1` any more: the feature id travels in the `cite` query parameter, which the
// workbench's hash navigation leaves alone, and the Scope screen scrolls to that feature.
export const CITE_PARAM = "cite";

export function workbenchHref(projectId: string, screen: string, cite?: string | null): string {
  const query = cite ? `?${CITE_PARAM}=${encodeURIComponent(cite)}` : "";
  return `/projects/${projectId}/workbench${query}#/workbench/${screen}`;
}

/** The old `/sow#<ref>` anchor, as the browser reports it (`location.hash`), or null. */
export function refFromHash(hash: string): string | null {
  const raw = hash.replace(/^#/, "");
  if (!raw) return null;
  try {
    return decodeURIComponent(raw);
  } catch {
    return null; // a malformed escape: land on the screen without an anchor
  }
}

export const citeFromSearch = (search: string): string | null =>
  new URLSearchParams(search).get(CITE_PARAM) || null;

/** A workbench screen by its own path, e.g. `/ingestion/upload`; no path opens the workbench where the work is. */
export const workbenchAt = (projectId: string, path = ""): string =>
  `/projects/${projectId}/workbench${path ? `#${path}` : ""}`;
