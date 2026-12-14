/** Local recovery only. These keys are never authentication or authorization evidence. */
const PREFIX = "sbam.private-draft.v1.";

export const browserDraftKey = (owner: string, kind: string, resource: string) =>
  `${PREFIX}${encodeURIComponent(owner)}:${encodeURIComponent(kind)}:${encodeURIComponent(resource)}`;

/** Keep this actor/workspace's recovery entries; discard unowned legacy and foreign entries. */
export function pruneBrowserDrafts(owner: string, storage: Storage): void {
  try {
    const keep = `${PREFIX}${encodeURIComponent(owner)}:`;
    const remove: string[] = [];
    for (let i = 0; i < storage.length; i++) {
      const key = storage.key(i);
      if (
        key &&
        ((key.startsWith(PREFIX) && !key.startsWith(keep)) || key.startsWith("sbam.sow.draft."))
      )
        remove.push(key);
    }
    for (const key of remove) storage.removeItem(key);
  } catch {
    // Storage can be blocked. Every consumer still requires a matching owner before restoration.
  }
}
