import { useEffect, useRef, useState } from 'react'
import { useCustom, type BaseRecord } from '@refinedev/core'
import type { CertificationNode, CertificationTree, Run, VersionDiff, WorkflowVersionDetail, WorkflowVersionList } from '@/contracts'
import { useFeatureGate } from '@/hooks/use-feature-gate'
import { guardPoll } from '@/lib/session-ended'
import { api } from '../api/adapter'
import { exportDownloadUrl } from '../http/sbamApi'
import { idempotencyKey } from '../http/http'
import type { StepProps } from '../Workbench'
import { Banner, Copy, Empty, ErrorState, GateButton, Icon, Pane, Section, Skeleton, StatusPill, Time, shortHash } from '../components/ui'
import { projectIdOfPath } from '../lib/evidence'
import './validation.css'
import './versions.css'

// Certification and versions (#134, E14.6), read only. Everything comes from the server: the tree (`GET W/certification`),
// the frozen versions (`GET W/versions`), one version with its lineage (`GET W/versions/{v}`), the diff of two versions
// (`GET W/versions/{v}/diff/{other}`) and the export (#133: POST starts it, GET follows the signed link). Hashes are shown
// as the server sent them; nothing is computed here. A node is never shown certified while a child is pending.

type Failure = { statusCode?: number; problem?: { detail?: string }; message?: string }
const detail = (e: unknown) => (e as Failure | null)?.problem?.detail ?? (e as Failure | null)?.message ?? 'The request failed.'
const forbidden = (e: unknown) => (e as Failure | null)?.statusCode === 403
const notFound = (e: unknown) => (e as Failure | null)?.statusCode === 404
const hash = (h?: string | null) => (h ? h.replace(/^sha256:/, '') : '')

function useRead<T extends BaseRecord>(url: string, query: Record<string, string | undefined>, enabled = true) {
  const { query: q } = useCustom<T>({ url, method: 'get', config: { query }, queryOptions: { enabled, retry: false } })
  return { data: q.data?.data, error: q.error, isLoading: q.isLoading, refetch: q.refetch }
}

function Failed({ error, what, retry }: { error: unknown; what: string; retry: () => void }) {
  if (forbidden(error)) return <ErrorState title={`You can't see ${what}`}>Your account is not assigned to this project.</ErrorState>
  return <ErrorState title={`Could not load ${what}`} action={<button className="btn btn-primary" onClick={retry}>Retry</button>}>{detail(error)}</ErrorState>
}

// ---- the certification tree -------------------------------------------------------------------------------------

// A large tree (#134 T08: 500 Sub-Skills) opens with its Macros collapsed: only expanded rows render.
const OPEN_ALL_UP_TO = 100

function NodeRow({ node, depth, openDepth }: { node: CertificationNode; depth: number; openDepth: number }) {
  const [open, setOpen] = useState(depth < openDepth)
  const children = node.children ?? []
  const pending = node.pending ?? []
  const has = children.length > 0
  return (
    <li className="cert-node" data-kind={node.kind} data-certified={node.certified ? '' : undefined} style={{ paddingLeft: depth * 16 }}>
      <div className="cert-node-row">
        {has ? <button className="as-toggle" aria-expanded={open} onClick={() => setOpen(o => !o)} aria-label={`${open ? 'Collapse' : 'Expand'} ${node.name}`}>
          <Icon name={open ? 'down' : 'chevron'} size={12} /></button> : <span className="cert-node-spacer" />}
        <strong>{node.name}</strong>
        <span className="muted xs">{node.state}</span>
        <StatusPill status={node.certified ? 'pass' : 'pending'} text={node.certified ? 'Certified' : 'Pending'} />
        {node.reused_from_version && <span className="dc-pill" data-reuse="">reused from {node.reused_from_version}</span>}
        {node.certified && node.content_sha256 && <Copy value={node.content_sha256} display={shortHash(hash(node.content_sha256))} label={`${node.name} certificate hash`} />}
        {node.certified_at && <Time iso={node.certified_at} />}
      </div>
      {pending.length > 0 && <p className="muted xs" data-pending="">Waiting for: {pending.join(', ')}</p>}
      {node.evidence && <p className="muted xs">
        {node.evidence.code_attempt_id && <>Code attempt <span className="mono">{node.evidence.code_attempt_id}</span> · </>}
        {node.evidence.test_run_id && <>test run <span className="mono">{node.evidence.test_run_id}</span> · </>}
        {node.evidence.sandbox_run_id && <>sandbox run <span className="mono">{node.evidence.sandbox_run_id}</span></>}
      </p>}
      {has && open && <ul className="cert-tree">{children.map(c => <NodeRow key={c.id} node={c} depth={depth + 1} openDepth={openDepth} />)}</ul>}
    </li>
  )
}

export function Tree({ workflowId }: { workflowId: string }) {
  const { data, error, isLoading, refetch } = useRead<CertificationTree>('certification-tree', { workflowId })
  if (error) return <Failed error={error} what="the certification" retry={() => refetch()} />
  if (isLoading || !data) return <Skeleton rows={5} label="Loading the certification" />
  const macros = data.root.children ?? []
  const rootPending = data.root.pending ?? []
  const subs = macros.reduce((n: number, m: CertificationNode) => n + (m.children ?? []).length, 0)
  return <>
    {!data.root.certified && <Banner tone="info" icon="refresh"><strong>Not certified yet.</strong> {rootPending.length
      ? `Waiting for ${rootPending.join(', ')}.` : 'Certification runs by itself after the tests.'}</Banner>}
    <p className="muted xs">{macros.length} Macro Skills · {subs} Sub-Skills · version {data.version}</p>
    <ul className="cert-tree" aria-label="Certification tree"><NodeRow node={data.root} depth={0} openDepth={subs > OPEN_ALL_UP_TO ? 1 : 2} /></ul>
  </>
}

// ---- versions, lineage, diff and export ------------------------------------------------------------------------

function Lineage({ d, projectId, workflowId }: { d: WorkflowVersionDetail; projectId?: string; workflowId: string }) {
  const l = d.lineage
  const docs = l.documents ?? []
  return (
    <ol className="lineage versions-lineage" aria-label="Lineage">
      <li><strong>Documents</strong> {docs.length ? docs.map(x => x.title).join(', ') : <span className="muted">none recorded</span>}</li>
      <li><strong>Knowledge</strong> {l.knowledge_version ? `version ${l.knowledge_version}` : <span className="muted">unknown</span>}</li>
      <li><strong>SOW</strong> {l.sow_version ? `v${l.sow_version}` : <span className="mono">{l.sow_version_id}</span>}</li>
      <li><strong>Workflow</strong> {d.version.version}{l.manifest_sha256 && <> · <Copy value={l.manifest_sha256} display={shortHash(hash(l.manifest_sha256))} label="manifest hash" /></>}</li>
      <li><strong>Export</strong> {l.export
        ? <>{projectId && <a className="btn btn-secondary sm" href={exportDownloadUrl(projectId, workflowId, d.version.version)}><Icon name="download" />Download</a>} <Copy value={l.export.sha256} display={shortHash(hash(l.export.sha256))} label="export sha256" /></>
        : <span className="muted">not exported yet</span>}</li>
    </ol>
  )
}

function ExportButton({ workflowId, version, onReady }: { workflowId: string; version: string; onReady: () => void }) {
  const gate = useFeatureGate('export')
  const [state, setState] = useState<{ busy: boolean; error?: string; run?: Run }>({ busy: false })
  const key = useRef<string | null>(null)
  const inFlight = useRef(false)
  const refreshed = useRef<string | null>(null)
  const status = useCustom<Run>({
    url: 'run-status', method: 'get', config: { query: { runId: state.run?.id } }, errorNotification: false,
    queryOptions: {
      enabled: !!state.run?.id && state.run.state === 'RUNNING',
      initialData: state.run?.id ? { data: state.run } : undefined,
      retry: false,
      refetchOnWindowFocus: false,
      refetchInterval: guardPoll(query => query.state.error ? false : query.state.data?.data.state === 'RUNNING' ? 2000 : false),
    },
  })
  const run = status.result.data?.id ? status.result.data : state.run
  const running = run?.state === 'RUNNING'
  const failed = !!run && !running && run.state !== 'COMPLETED'
  useEffect(() => {
    if (run?.state !== 'COMPLETED' || refreshed.current === run.id) return
    refreshed.current = run.id
    onReady()
  }, [run?.id, run?.state, onReady])
  const start = async () => {
    if (inFlight.current || running || run?.state === 'COMPLETED' || gate.disabled) return
    inFlight.current = true
    if (failed) key.current = null // a confirmed failed run is a new retry intent; ambiguous network retries keep their key
    key.current ??= idempotencyKey()
    setState({ busy: true })
    try { const accepted = await api.exportVersion(workflowId, version, key.current); setState({ busy: false, run: accepted.run }) }
    catch (e) { setState({ busy: false, error: detail(e) }) }
    finally { inFlight.current = false }
  }
  return <>
    <GateButton
      icon="download"
      busy={state.busy || running}
      reason={
        gate.disabled
          ? 'Export is not available in this deployment'
          : run?.state === 'COMPLETED'
            ? 'Export completed.'
            : undefined
      }
      onClick={() => void start()}
    >{failed ? 'Retry export' : 'Export'}</GateButton>
    {running && <span className="muted xs" role="status">Export started. Preparing your download.</span>}
    {failed && <span className="stage-error xs" role="alert">{run.last_error || `Export ${run.state.toLowerCase().replaceAll('_', ' ')}. Try again.`}</span>}
    {status.query.error && <span className="stage-error xs" role="alert">Could not check export status. <button className="btn btn-secondary sm" disabled={status.query.isFetching} onClick={() => void status.query.refetch()}>{status.query.isFetching ? 'Checking status…' : 'Retry status'}</button></span>}
    {run?.state === 'COMPLETED' && <span role="status">Export completed. <button className="btn btn-secondary sm" onClick={onReady}>Refresh download</button></span>}
    {state.error && <span className="stage-error xs" role="alert">{state.error}</span>}
  </>
}

function Detail({ workflowId, version, projectId }: { workflowId: string; version: string; projectId?: string }) {
  const { data, error, isLoading, refetch } = useRead<WorkflowVersionDetail>('version-detail', { workflowId, version })
  if (error) return notFound(error) ? <Empty icon="file" title="This version was not found">It may belong to another project.</Empty>
    : <Failed error={error} what="the version" retry={() => refetch()} />
  if (isLoading || !data) return <Skeleton rows={4} label="Loading the version" />
  return <>
    <Lineage d={data} projectId={projectId} workflowId={workflowId} />
    {!data.lineage.export && <div className="val-actions"><ExportButton key={`${workflowId}:${version}`} workflowId={workflowId} version={version} onReady={() => { void refetch() }} /></div>}
    {(data.skills ?? []).length ? <div className="versions-table" role="region" aria-label="Sub-Skills of this version" tabIndex={0}><table className="table" aria-label="Sub-Skills of this version">
      <thead><tr><th scope="col">Sub-Skill</th><th scope="col">Bundle</th></tr></thead>
      <tbody>{(data.skills ?? []).map(s => <tr key={s.skill_id}><td>{s.skill_id}</td><td>{s.bundle_sha256 ? <Copy value={s.bundle_sha256} display={shortHash(hash(s.bundle_sha256))} label={`${s.skill_id} bundle`} /> : '—'}</td></tr>)}</tbody>
    </table></div> : <p className="muted sm">No Sub-Skills recorded for this version.</p>}
  </>
}

function Diff({ workflowId, a, b }: { workflowId: string; a: string; b: string }) {
  const { data, error, isLoading, refetch } = useRead<VersionDiff>('version-diff', { workflowId, version: a, other: b })
  if (error) return <Failed error={error} what="the comparison" retry={() => refetch()} />
  if (isLoading || !data) return <Skeleton rows={2} label="Comparing" />
  const changed = data.changed ?? []
  if (changed.length === 0) return <p className="muted sm">No Sub-Skill differs between {data.from_version} and {data.to_version}.</p>
  return (
    <div className="versions-table" role="region" aria-label="Version comparison" tabIndex={0}><table className="table" aria-label="Version diff">
      <thead><tr><th scope="col">Sub-Skill</th><th scope="col">Change</th><th scope="col">{data.from_version}</th><th scope="col">{data.to_version}</th></tr></thead>
      <tbody>{changed.map(c => <tr key={c.skill_id}><td>{c.skill_id}</td><td>{c.change}</td>
        <td className="mono xs">{c.from_bundle ? shortHash(hash(c.from_bundle)) : '—'}</td><td className="mono xs">{c.to_bundle ? shortHash(hash(c.to_bundle)) : '—'}</td></tr>)}</tbody>
    </table></div>
  )
}

export function Versions({ workflowId }: { workflowId: string }) {
  const projectId = typeof window === 'undefined' ? undefined : projectIdOfPath(window.location.pathname)
  const { data, error, isLoading, refetch } = useRead<WorkflowVersionList>('workflow-versions', { workflowId })
  const [picked, setPicked] = useState<string | undefined>()
  const [other, setOther] = useState<string | undefined>()
  if (error) return <Failed error={error} what="the versions" retry={() => refetch()} />
  if (isLoading || !data) return <Skeleton rows={3} label="Loading the versions" />
  if (data.items.length === 0) return <Empty icon="lock" title="No versions yet">A version appears once the workflow is frozen. Export opens then.</Empty>
  const current = picked ?? data.items[0]!.version
  const others = data.items.filter(v => v.version !== current)
  return <>
    <div className="versions-table" role="region" aria-label="Frozen versions" tabIndex={0}><table className="table" aria-label="Frozen versions">
      <thead><tr><th scope="col">Version</th><th scope="col">Frozen</th><th scope="col">Status</th><th scope="col">Reason</th></tr></thead>
      <tbody>{data.items.map(v => (
        <tr key={v.id} aria-selected={v.version === current} onClick={() => setPicked(v.version)} className={v.version === current ? 'row-selected' : undefined}>
          <td><button className="link" onClick={() => setPicked(v.version)}>{v.version}</button></td>
          <td><Time iso={v.frozen_at} /></td>
          <td><StatusPill status={v.superseded ? 'pending' : 'pass'} text={v.superseded ? 'Superseded' : 'Current'} /></td>
          <td className="muted xs">{v.change_reason || '—'}</td>
        </tr>
      ))}</tbody>
    </table></div>
    <Section title={`Version ${current}`}><Detail workflowId={workflowId} version={current} projectId={projectId} /></Section>
    {others.length > 0 && <Section title="Compare" aside={<label className="muted sm">with <select aria-label="Compare with" value={other ?? ''} onChange={e => setOther(e.target.value || undefined)}>
      <option value="">choose a version</option>{others.map(v => <option key={v.id} value={v.version}>{v.version}</option>)}</select></label>}>
      {other ? <Diff workflowId={workflowId} a={current} b={other} /> : <p className="muted sm">Choose a version to see which Sub-Skills changed.</p>}
    </Section>}
  </>
}

/** 4.10: certification tree, then versions with lineage, diff and export. Read only except Export. */
export function VersionsCenter({ snap }: StepProps) {
  const workflowId = snap.workflowId
  return (
    <Pane id="center-title" kicker="Certification and versions" title="Versions" className="center">
      <div className="val versions-center">
        {!workflowId ? <Empty icon="file" title="Nothing certified yet">The tree appears once the build has produced a workflow.</Empty> : <>
          <Section title="Certification"><Tree workflowId={workflowId} /></Section>
          <Section title="Versions"><Versions workflowId={workflowId} /></Section>
        </>}
      </div>
    </Pane>
  )
}
