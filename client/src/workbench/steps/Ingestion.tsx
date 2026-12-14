// Ingestion screens besides Upload and Standardize: Parse, Review and the pinned footers, plus Connectors (opened from
// Review) and the internal diagnostics File detail and Quarantine (no FDE route). Built from the real service model
// only: stored upload records, the RAG run's extraction steps, and files refused at intake.
import { useEffect, useRef, useState } from 'react'
import type { Snapshot } from '../api/types'
import { setUi, useUi } from '../lib/store'
import { goScreen } from '../lib/route'
import { useAction } from '../lib/data'
import { api } from '../api/adapter'
import { Copy, Empty, GateButton, Icon, Kpis, StatusPill, Time, Tip, fmtBytes } from '../components/ui'
import { tips } from '../lib/actionTips'
import { FileRows, ScreenTitle, SecurityDetails, fdeReason, fdeView, useAdvanceWhen, useIngestStart } from './IngestionFlow'
import { Foot, VerdictPill, usable, useStandardize } from './Standardize'
import type { Verdict } from '../api/verdict'
import { UploadProgress, isAdded, uploadCount, useUploadRows } from './UploadPanes'
import { ragPipeline, useRag } from '../rag/ragPipeline'
import StatusMark from '../components/reactbits/StatusMark'
import { ReviewWaiting } from './ReviewWaiting'
import { isReleased, scanView } from '../api/scanGate'
import { canAddFiles, useGoal } from '../lib/goal'

// ---- File detail/preview (opened from Scan) ------------------------------------------------------------------------
export function FileDetail({ snap }: { snap: Snapshot }) {
  const picked = useUi(s => s.fileDetail)
  const file = snap.uploads.find(u => u.id === picked) ?? snap.uploads[0]
  const doc = useRag(s => s.docs).find(d => file && d.title === file.name)
  const ext = file?.name.slice(file.name.lastIndexOf('.') + 1).toUpperCase()
  return (
    <div className="rag">
      <div className="rag-grid g13">
        <section className="rag-card" aria-labelledby="fl-title">
          <header className="rag-card-head"><h3 id="fl-title">Stored files</h3><span className="tag">{snap.uploads.length}</span></header>
          {snap.uploads.length === 0 ? <Empty icon="upload" title="No files yet" action={<button className="btn btn-primary" onClick={() => goScreen('1.1')}><Icon name="upload" />Upload documents</button>}>Stored files appear here.</Empty>
            : <ul className="nav-list">{snap.uploads.map(u => (
                <li key={u.id}><button className="nav-item" aria-current={file?.id === u.id || undefined} onClick={() => setUi({ fileDetail: u.id })}>
                  <span className="file-name">{u.name}</span><span className="muted xs">{fmtBytes(u.size)}</span></button></li>))}</ul>}
        </section>
        <div className="rag-col">
          {!file ? <section className="rag-card"><Empty icon="file" title="Select a file">Upload documents, then pick one to see its metadata and preview.</Empty></section> : <>
            <section className="rag-card" aria-labelledby="fd-title">
              <header className="rag-card-head"><h3 id="fd-title" className="file-name">{file.name}</h3><StatusPill status={file.status === 'stored' ? 'pass' : 'fail'} text={file.status === 'stored' ? 'Stored' : 'Failed'} /></header>
              <dl className="kv two-col">
                <div><dt>Type</dt><dd className="mono">{ext}</dd></div>
                <div><dt>Size</dt><dd>{fmtBytes(file.size)}</dd></div>
                <div><dt>Stored</dt><dd><Time iso={file.uploadedAt} /></dd></div>
                <div><dt>Object key</dt><dd><Copy value={file.objectKey} label="object key" /></dd></div>
                <div><dt>Upload ID</dt><dd><Copy value={file.id} label="upload ID" /></dd></div>
                {file.error && <div><dt>Error</dt><dd className="stage-error">{file.error}</dd></div>}
              </dl>
            </section>
            <section className="rag-card" aria-labelledby="pp-title">
              <header className="rag-card-head"><h3 id="pp-title">Parsed preview and flags</h3><StatusPill status="unavailable" text="Not available" /></header>
              <p className="muted sm">This file&apos;s rows, text and flags can&apos;t be shown yet. Nothing here is inferred or made up.</p>
              {doc ? (
                <div className="lineage">
                  <p className="sm"><strong>Knowledge coverage</strong></p>
                  <dl className="kv two-col">
                    <div><dt>Status</dt><dd>{doc.status.toLowerCase()}</dd></div><div><dt>Chunks</dt><dd>{doc.chunks}</dd></div>
                    <div><dt>Entities</dt><dd>{doc.entities}</dd></div>
                  </dl>
                </div>
              ) : <p className="muted xs">This file is not part of a knowledge version yet.</p>}
            </section>
          </>}
        </div>
      </div>
    </div>
  )
}

// ---- Parse ---------------------------------------------------------------------------------------------------
/** Parse reads each file's own u.parse (ParseInfo); the knowledge build (RAG run) is shown separately and never decides a file's row. */
export function ParseView({ snap }: { snap: Snapshot }) {
  const rag = useRag(s => s)
  const files = snap.uploads.filter(u => snap.ingestion?.fileIds.includes(u.id))
  const step = (k: string) => rag.steps.find(x => x.key === k)
  const failed = [step('chunk'), step('extract')].find(x => x?.status === 'failed')
  const count = (st: NonNullable<Snapshot['uploads'][number]['parse']>['state']) => files.filter(u => u.parse?.state === st).length
  const nParsed = count('PARSED'), nParsing = count('PARSING'), nErrors = count('PARSE_FAILED')
  return (
    <main className="ing dc" aria-labelledby="center-title">
      <ScreenTitle title="Extract text & structure" help="Uses the original, or its approved analysis copy from Standardize." />
      <Kpis label="Parse summary" items={[
        { value: files.length, label: 'Ready files' },
        { value: nParsed, label: 'Parsed', tone: nParsed > 0 ? 'ok' : undefined },
        { value: nParsing, label: 'Parsing' },
        { value: nErrors, label: 'Errors', tone: nErrors > 0 ? 'err' : undefined },
      ]} />
      {!snap.ingestion ? <p className="dc-none"><Icon name="tb-transform" size={16} />Nothing to parse yet. Approve the files in Standardize.</p> : (
        <ul className="dc-list" aria-label="Files">
          {files.map(u => {
            const p = u.parse
            // parse is undefined until the document is in a released parse state: that is "Pending", never "Parsing".
            const [pill, tone, sub] = !p ? ['Pending', '', 'Waiting to be read']
              : p.state === 'PARSED' ? ['Parsed', 'tone-ok', p.sheets || p.tables ? `${p.sheets} sheets · ${p.tables} tables` : 'Text, tables and structure extracted']
              : p.state === 'PARSE_FAILED' ? ['Failed', 'tone-err', p.reason || 'Could not be read']
              : ['Parsing', 'tone-info', 'Extracting text, tables and structure']
            return <li key={u.id}><Icon name="tb-file-code" size={15} /><div><strong className="dc-name">{u.name}</strong>
              <span className="muted xs">{sub}</span></div>
              <span className={`dc-pill ${tone}`}>{p?.state === 'PARSING' && <Icon name="spinner" size={11} spin label="Parsing" />}{pill}</span></li>
          })}
        </ul>
      )}
      {failed && <div className="rr-warn tone-err" role="alert"><Icon name="alert" size={15} /><div><strong className="sm">Knowledge build failed</strong><span className="xs">{failed.error ?? 'No reason reported'} · Rebuild from Index.</span></div>
        <button className="btn btn-secondary sm" onClick={() => goScreen('2.1')}>Go to Index</button></div>}
      <div className="dc-rows">
        <details><summary><strong>Extraction details</strong><span className="dc-count">{rag.docs.length}</span><Icon name="down" size={13} /></summary>
          <p className="muted sm">Extracted text and tables stay linked to their source documents.</p>
          <ul className="dc-files">{rag.docs.map(d => <li key={d.id}><Icon name="file" size={15} /><span className="dc-name">{d.title}</span><span className="muted xs">{d.chunks} chunks · {d.entities} entities</span><span className="muted xs">{d.reason ?? d.status.toLowerCase()}</span></li>)}</ul>
        </details>
      </div>
    </main>
  )
}

// ---- Review --------------------------------------------------------------------------------------------------
/** Confirms the accepted, parsed files that go to Context. Not SOW approval. Only eligible files are listed;
 *  everything else is one neutral "Excluded" row. */
export function IngestionReview({ snap }: { snap: Snapshot }) {
  const rejected = useUi(s => s.rejected)
  const rag = useRag(s => s)
  const std = useStandardize(snap)
  const handed = snap.ingestion?.fileIds ?? []
  const ingested = std.filter(f => handed.includes(f.u.id))
  const ex = rag.steps.find(x => x.key === 'extract')
  const parsed = !!snap.ingestion && ex?.status === 'done'
  // Counters and row marks come from each file's own read verdict, the same data as the rows; the knowledge build
  // (`parsed`, entity extraction) is a separate, later stage and only decides the hand-off below (#1185).
  const read = usable(ingested)
  const unreadable = ingested.filter(f => f.v.state === 'failed')
  const noted = ingested.filter(f => f.v.state === 'attention')
  const excluded = snap.uploads.length - ingested.length
  // Accepted files the run did not take (added after it started, or not readable) are listed with the reason, so nothing is left out silently.
  const notHandedOn = snap.ingestion ? std.filter(f => !handed.includes(f.u.id)) : []
  const parseText = (v: Verdict) => (v.state === 'failed' ? 'Failed' : v.state === 'checking' ? 'Reading' : 'Complete')
  // Nothing handed on yet: the whole pane is the waiting state. The hand-off plays it out over the review (~450ms).
  const waiting = !handedOn(snap)
  const [morph, setMorph] = useState(false)
  const wasWaiting = useRef(waiting)
  useEffect(() => { if (wasWaiting.current && !waiting) setMorph(true); wasWaiting.current = waiting }, [waiting])
  useEffect(() => { if (!morph) return; const t = setTimeout(() => setMorph(false), 450); return () => clearTimeout(t) }, [morph])
  if (waiting) return (
    <main className="ing dc rw-main" aria-labelledby="center-title">
      <h2 id="center-title" className="sr-only" tabIndex={-1}>Review</h2>
      <ReviewWaiting />
    </main>
  )
  return (
    <main className={`ing dc${morph ? ' rw-enter' : ''}`} aria-labelledby="center-title">
      {morph && <ReviewWaiting leaving />}
      <ScreenTitle title="Review accepted files" help="A last look at what goes to Context. The knowledge build runs by itself. This is not SOW approval." />
      <Kpis label="Review summary" items={[
        { value: read.length, label: 'Accepted & read', tone: read.length ? 'ok' : undefined },
        { value: excluded + rejected.length, label: 'Excluded' },
        { value: unreadable.length, label: 'Cannot be read', tone: unreadable.length ? 'err' : undefined },
      ]} />
      {!ingested.length ? <p className="dc-none"><Icon name="tb-clipboard-check" size={16} />No files handed on yet. Approve the files in Standardize.</p> : (
        <ul className="dc-list" aria-label="Accepted files">
          {ingested.map(({ u, v }) => (
            <li key={u.id}><StatusMark className="rb-sm" size={16} color="var(--accent)" doneColor="var(--ok)" errorColor="var(--err)"
                status={v.state === 'failed' ? 'failed' : v.state === 'checking' ? 'running' : 'done'} /><div><strong className="dc-name">{u.name}</strong>
              <span className="muted xs">{[v.reason, ...v.facts].join(' · ')} · Extraction: {parseText(v)}</span></div>
              <VerdictPill v={v} /></li>
          ))}
        </ul>
      )}
      <section className="std-card">
        <h3>Handoff to Context</h3>
        <ul className="dc-list">
          <li><Icon name="check" size={15} /><div><strong>Accepted and read files</strong><span className="muted xs">Source links retained</span></div><span className={`dc-pill ${parsed ? 'tone-ok' : ''}`}>{parsed ? 'Ready' : 'Waiting'}</span></li>
          <li><Icon name="minus" size={15} /><div><strong>Excluded files</strong><span className="muted xs">Not sent to Context: removed, not readable, or refused at selection</span></div><span className="dc-pill">{excluded + rejected.length} excluded</span></li>
        </ul>
      </section>
      <div className="dc-rows">
        {noted.length > 0 && <details open>
          <summary><strong>Read with notes</strong><span className="dc-count">{noted.length}</span><Icon name="down" size={13} /></summary>
          <ul className="dc-files">{noted.map(f => <li key={f.u.id}><Icon name="alert" size={15} /><span className="dc-name">{f.u.name}</span><span className="muted xs">{f.v.reason}</span></li>)}</ul>
        </details>}
        {notHandedOn.length > 0 && <details open>
          <summary><strong>Not handed on</strong><span className="dc-count">{notHandedOn.length}</span><Icon name="down" size={13} /></summary>
          <ul className="dc-files">{notHandedOn.map(f => <li key={f.u.id}><Icon name="file" size={15} /><span className="dc-name">{f.u.name}</span><span className="muted xs">{f.v.label}: {f.v.reason} · not sent to Context</span></li>)}</ul>
        </details>}
        {rejected.length > 0 && <details>
          <summary><strong>Refused at selection</strong><span className="dc-count">{rejected.length}</span><Icon name="down" size={13} /></summary>
          <ul className="dc-files">{rejected.map((r, i) => <li key={i}><Icon name="file" size={15} /><span className="dc-name">{r.name}</span><span className="muted xs">{r.reason}</span></li>)}</ul>
        </details>}
      </div>
    </main>
  )
}

// ---- pinned footers (one primary action each) ------------------------------------------------------------------
/** Upload's one action: Continue opens Standardize, where the backend's verdict on each file is shown and ingestion is
 *  started. It waits for the click once every added file is uploaded and checked (no auto-advance from Upload). */
export function UploadFooter({ snap }: { snap: Snapshot }) {
  const all = useUploadRows(snap), rows = all.filter(isAdded)
  const progress = uploadCount(all)
  const busy = rows.some(r => r.state === 'uploading' || r.state === 'checking')
  const ready = rows.filter(r => r.state === 'ready').length
  // Locked until a goal is saved: the footer says how to unlock Add files.
  const locked = !useGoal(canAddFiles)
  const status = locked && !rows.length ? 'Send your goal to unlock Add files.' : !rows.length ? 'Add files to continue' : progress ? `${progress.done} of ${progress.total} uploaded` : busy ? 'Checking the uploaded files' : !ready ? 'No file is ready yet' : 'Ready to continue'
  const canGo = status === 'Ready to continue'
  return <div className="ws-foot-in" role="status" aria-live="polite">
    <div className="ws-foot-text">{progress ? <UploadProgress {...progress} /> : <span className="muted sm">{status}</span>}</div>
    <Tip text="Approve the uploaded files and open Standardize, where you see what the backend found in each file." note={!canGo ? status : undefined}>
      <button className="btn btn-primary" aria-disabled={!canGo || undefined} onClick={() => { if (canGo) goScreen('1.8') }}><Icon name="tb-check" />Approve</button></Tip>
  </div>
}
/** Parse is automated: it opens Review when the extraction is done, and Approve does the same by hand. A failure shows Retry. */
export function ParseFooter({ snap }: { snap: Snapshot }) {
  const rag = useRag(s => s)
  const ex = rag.steps.find(x => x.key === 'extract')
  const failed = rag.steps.slice(0, 2).find(x => x.status === 'failed')
  const reason = !snap.ingestion ? 'Starts from Standardize once every file is read' : failed ? `${failed.label} failed` : ex?.status !== 'done' ? 'Waiting for the knowledge build to finish' : undefined
  useAdvanceWhen(!reason, () => goScreen('1.4')) // the extraction is done: Review is the last look before Context
  return <Foot title={reason ?? 'Extraction complete'} line="Extracted text and tables are linked to the source files">
    {failed && <GateButton icon="refresh" {...tips('1.9', 'Retry')} onClick={() => ragPipeline.retry(failed.key)}>Retry</GateButton>}
    <GateButton icon="tb-check" reason={reason} onClick={() => goScreen('1.4')}>Approve</GateButton></Foot>
}
/** Some file has been handed on from Standardize (Review leaves its waiting state). */
export const handedOn = (snap: Snapshot) => snap.uploads.some(u => snap.ingestion?.fileIds.includes(u.id))
export function IngestReviewFooter({ snap }: { snap: Snapshot }) {
  const rag = useRag(s => s)
  const parsed = !!snap.ingestion && rag.steps.find(x => x.key === 'extract')?.status === 'done'
  const closed = !snap.steps[0]!.editable
  return <Foot title={parsed ? 'Accepted, read files only' : 'Waiting for the extraction'} line="Context receives the accepted, read files">
    {/* Missed a file while reviewing? Upload opens its picker; current files are kept. */}
    <button className="btn btn-secondary" disabled={closed} title={closed ? 'Uploads are closed.' : 'Add files you missed - current files stay'}
      onClick={() => { setUi({ armPicker: 'files' }); goScreen('1.1') }}><Icon name="tb-plus" />Add files</button>
    <GateButton icon="tb-check" reason={parsed ? undefined : 'The extraction must finish first'} onClick={() => goScreen('2.5')}>Approve</GateButton></Foot>
}

// ---- Quarantine -------------------------------------------------------------------------------------------
/** Files held out of ingestion, with the reason. There is no release or bypass: a held file never reaches RAG.
 *  Rescan exists for failed scans only (the backend rule); Remove keeps the object in quarantine for audit. */
export function Quarantine({ snap }: { snap: Snapshot }) {
  const { busy, run } = useAction()
  const editable = snap.steps[0]!.editable
  const held = snap.uploads.filter(u => u.scan === 'blocked' || u.scanError)
  const released = snap.uploads.filter(u => u.released)
  return (
    <main className="ing dc" aria-labelledby="center-title">
      <ScreenTitle title="Quarantine" help="Files held out of ingestion, with the reason." details={<SecurityDetails snap={snap} />} />
      {!held.length ? <p className="dc-none"><Icon name="shield" size={16} />No file is held.</p> : held.map(u => (
        <section key={u.id} className="dc-held">
          <div className="dc-held-main">
            <Icon name="zip" size={16} />
            <div><strong className="dc-name">{u.name}</strong><span className="muted xs">{u.scanError ? `Scan failed: ${u.scanError}` : scanView(u).text}</span></div>
            <span className={`dc-pill ${u.scanError ? 'tone-warn' : 'tone-err'}`}>{u.scanError ? 'Scan error' : 'Held'}</span>
          </div>
          {editable && <div className="dc-held-actions">
            {u.scanError && <button className="btn btn-outline" disabled={!!busy} onClick={() => run('Retry scan', () => api.retryScan(u.id), { step: 1 })}><Icon name="refresh" />Rescan</button>}
            <button className="dc-quiet-btn" disabled={!!busy} onClick={() => run('Remove file', () => api.removeUpload(u.id), { step: 1 })}>Remove</button>
          </div>}
        </section>
      ))}
      <div className="dc-rows">
        <details>
          <summary><strong>Released</strong><span className="dc-count">{released.length}</span><Icon name="down" size={13} /></summary>
          {released.length ? <FileRows files={released} /> : <p className="muted sm">No file released yet.</p>}
        </details>
      </div>
    </main>
  )
}

// ---- Connectors (optional) --------------------------------------------------------------------------------
const SOURCES = [
  { name: 'Google Drive', icon: 'cloud-up', desc: 'Folders and shared drives' },
  { name: 'SharePoint', icon: 'db', desc: 'Sites and libraries' },
  { name: 'S3', icon: 'folder', desc: 'Buckets and prefixes' },
]
export function Connectors({ snap }: { snap: Snapshot }) {
  return (
    <main className="ing dc" aria-labelledby="center-title">
      <ScreenTitle title="Connectors" help="Optional. Pull documents from a connected source." details={<SecurityDetails snap={snap} />} />
      <ul className="dc-list">
        {SOURCES.map(c => (
          <li key={c.name}>
            <Icon name={c.icon} size={16} />
            <div><strong>{c.name}</strong><span className="muted xs">{c.desc}</span></div>
            {/* No connector service in this build: the button stays, disabled, with its reason in the tooltip. */}
            <button className="btn btn-outline sm" aria-disabled title="Connector setup is not available yet" onClick={e => e.preventDefault()}>Connect</button>
          </li>
        ))}
      </ul>
    </main>
  )
}
