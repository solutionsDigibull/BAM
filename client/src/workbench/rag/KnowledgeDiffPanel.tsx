import { isDiffForbidden, isDiffGone, useKnowledgeDiff } from '../lib/knowledgeDiff'
import { Icon } from '../components/ui'
import type { DiffEntity } from '@/contracts'

const MAX_SHOWN = 40

const Names = ({ items, total }: { items: DiffEntity[]; total: number }) => (
  items.length === 0 ? <span className="muted xs">None</span> : (
    <ul className="dc-list" aria-label="Entities">
      {items.slice(0, MAX_SHOWN).map(e => <li key={`${e.name}|${e.type}`}><div><strong>{e.name}</strong><span className="muted xs">{e.type}</span></div></li>)}
      {total > MAX_SHOWN && <li className="muted xs">and {total - MAX_SHOWN} more</li>}
    </ul>
  )
)

/** Changes since the version before: entities and relations gained and lost, by name (read only). Shown from version 2. */
export function KnowledgeDiffPanel({ versionId, version }: { versionId?: string; version?: number }) {
  const { data, error, isLoading, refetch } = useKnowledgeDiff(versionId, version)
  if (!versionId || (version ?? 0) <= 1) return null
  let body
  if (error) {
    body = isDiffForbidden(error) ? <p className="xs tone-err" role="alert">Your account is not assigned to this project.</p>
      : isDiffGone(error) ? <p className="muted sm">There is no earlier version to compare with.</p>
      : <p className="xs tone-err" role="alert">{(error as { problem?: { detail?: string } }).problem?.detail ?? (error as { message?: string }).message ?? 'Could not load the changes.'}{' '}
          <button className="btn btn-secondary sm" onClick={() => void refetch()}>Retry</button></p>
  } else if (isLoading || !data) {
    body = <p className="muted sm" role="status"><Icon name="spinner" spin size={11} /> Loading the changes…</p>
  } else if (data.added + data.removed + data.retyped + data.relations_added + data.relations_removed === 0) {
    body = <p className="muted sm">Nothing changed since v{data.against_version}.</p>
  } else {
    const docs = [...(data.documents_added ?? []).map(t => `+ ${t}`), ...(data.documents_removed ?? []).map(t => `− ${t}`)]
    body = <>
      <ul className="dc-list" aria-label="Counts">
        <li><div><strong>Entities added</strong><span className="muted xs">+{data.added}</span></div></li>
        <li><div><strong>Entities removed</strong><span className="muted xs">−{data.removed}</span></div></li>
        <li><div><strong>Unchanged</strong><span className="muted xs">{data.unchanged}</span></div></li>
        <li><div><strong>Retyped</strong><span className="muted xs">{data.retyped}</span></div></li>
        <li><div><strong>Relations added</strong><span className="muted xs">+{data.relations_added}</span></div></li>
        <li><div><strong>Relations removed</strong><span className="muted xs">−{data.relations_removed}</span></div></li>
      </ul>
      {docs.length > 0 && <p className="muted xs">Documents: {docs.join(' · ')}</p>}
      <details><summary>Added entities ({data.added})</summary><Names items={data.added_entities ?? []} total={data.added} /></details>
      <details><summary>Removed entities ({data.removed})</summary><Names items={data.removed_entities ?? []} total={data.removed} /></details>
    </>
  }
  return <section className="std-card" aria-labelledby="sync-diff"><h3 id="sync-diff">{data ? `Changes since v${data.against_version}` : 'Changes since the version before'}</h3>{body}</section>
}
