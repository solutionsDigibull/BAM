import { useEffect, useState } from 'react'
import { useCustom } from '@refinedev/core'
import type { KnowledgeVersionList, KnowledgeVersionSummary, KnowledgeVerifyOut, VerifyPair } from '@/contracts'
import { api } from '../api/adapter'
import { Banner, Empty, ErrorState, Icon, Pane, Skeleton, Time } from '../components/ui'
import './verify.css'

// Verify (2.3, #1487): what the newest knowledge graph "knows". An LLM in the worker (`sbam-verify`) reads the graph
// (most connected entities with their relations, and the first passages) and writes about five questions a person
// would ask, each with the answer the material gives. Both sides are written by the model; they are shown as a chat,
// the question on one side and the answer on the other. Nothing is worked out in the browser.

type Failure = { statusCode?: number; problem?: { detail?: string }; message?: string }
const POLL_MS = 2000
const GIVE_UP_MS = 4 * 60 * 1000

/** The newest version the graph can be read from (READY, or OUTDATED with its bundle). */
const readable = (versions: KnowledgeVersionSummary[]) =>
  versions.filter(v => v.status === 'READY' || v.status === 'OUTDATED').toSorted((a, b) => b.version - a.version)[0]

const ERROR_TEXT: Record<string, string> = {
  EMPTY_GRAPH: 'The graph has no entities or text to ask about.',
  SchemaInvalidAfterRetries: 'The model did not answer in the expected form.',
  LlmRequestRejected: 'The model provider refused the request.',
  ContextTooLarge: 'The graph is too large to send in one request.',
  VERIFY_FAILED: 'The run did not finish.',
}

export function Chat({ pairs }: { pairs: VerifyPair[] }) {
  return (
    <ol className="vf-chat" aria-label="Questions and answers">
      {pairs.map((p, i) => (
        <li key={i} className="vf-pair">
          <div className="vf-msg vf-q"><span className="vf-who"><Icon name="tb-robot" size={14} />Question {i + 1}</span><p>{p.question}</p></div>
          <div className="vf-msg vf-a"><span className="vf-who">Answer<Icon name="tb-file-text" size={14} /></span><p>{p.answer}</p></div>
        </li>
      ))}
    </ol>
  )
}

function VersionVerify({ v }: { v: KnowledgeVersionSummary }) {
  const { query } = useCustom<KnowledgeVerifyOut>({ url: 'knowledge-verify', method: 'get', config: { query: { versionId: v.id } }, queryOptions: { retry: false } })
  const stored = query.data?.data.verification ?? null
  // Waiting for a run: until a result newer than the one on screen when it started arrives (or we give up).
  const [waiting, setWaiting] = useState<{ since: string | null; at: number } | null>(null)
  const [startError, setStartError] = useState<string | null>(null)
  const { refetch } = query
  useEffect(() => {
    if (!waiting) return
    if (stored && stored.generated_at !== waiting.since) { setWaiting(null); return }
    if (Date.now() - waiting.at > GIVE_UP_MS) { setWaiting(null); setStartError('No answer yet. Try again in a moment.'); return }
    const t = setTimeout(() => { void refetch() }, POLL_MS)
    return () => clearTimeout(t)
  }, [waiting, stored, refetch, query.dataUpdatedAt])

  const start = async () => {
    setStartError(null)
    const since = stored?.generated_at ?? null
    try {
      await api.startKnowledgeVerify(v.id)
      setWaiting({ since, at: Date.now() })
    } catch (e) {
      const f = e as Failure
      setStartError(f.problem?.detail ?? f.message ?? 'The request failed.')
    }
  }

  const busy = waiting !== null
  const action = <button className="btn btn-primary" disabled={busy} onClick={() => { void start() }}>
    <Icon name={busy ? 'spinner' : stored ? 'refresh' : 'tb-player-play'} spin={busy} />{busy ? 'Writing questions…' : stored ? 'Regenerate' : 'Generate questions'}</button>

  let body
  if (query.error) {
    const f = query.error as Failure
    body = <ErrorState title="Could not load the questions" action={<button className="btn btn-primary" onClick={() => { void refetch() }}>Retry</button>}>{f.problem?.detail ?? f.message ?? 'The request failed.'}</ErrorState>
  } else if (query.isLoading) body = <Skeleton rows={5} label="Loading the questions" />
  else if (busy && !stored) body = <Skeleton rows={5} label="The model is reading the graph" />
  else if (!stored) body = <Empty icon="tb-shield-check" title="No questions yet" action={action}>Generate about five questions and answers from version {v.version} of the knowledge graph, to see what it knows.</Empty>
  else if (stored.state === 'FAILED') body = <Banner tone="err" icon="x"><strong>No questions were written.</strong> {ERROR_TEXT[stored.error ?? ''] ?? stored.error ?? 'No reason reported.'}</Banner>
  else body = <Chat pairs={stored.pairs ?? []} />

  return (
    <Pane id="center-title" kicker="Context" title="Verify" className="center"
      actions={<span className="vf-actions"><span className="mono xs muted">version {v.version}{stored && <> · <Time iso={stored.generated_at} /></>}</span>{stored && action}</span>}>
      <p className="muted sm">Questions and answers written by the model from the knowledge graph. Check that the answers match your documents.</p>
      {startError && <Banner tone="err" icon="alert">{startError}</Banner>}
      {busy && stored && <Banner tone="info" icon="refresh">Writing new questions from the graph…</Banner>}
      {body}
    </Pane>
  )
}

/** 2.3: the newest readable knowledge version's Verify questions. */
export function VerifyView() {
  const { query } = useCustom<KnowledgeVersionList>({ url: 'knowledge-versions', method: 'get', queryOptions: { retry: false } })
  const data = query.data?.data
  const v = data ? readable(data.versions) : undefined
  if (query.error) {
    const f = query.error as Failure
    const body = f.statusCode === 403 ? <ErrorState title="You can't see this project's knowledge">Your account is not assigned to this project.</ErrorState>
      : <ErrorState title="Could not load the knowledge" action={<button className="btn btn-primary" onClick={() => query.refetch()}>Retry</button>}>{f.problem?.detail ?? f.message ?? 'The request failed.'}</ErrorState>
    return <Pane id="center-title" kicker="Context" title="Verify" className="center">{body}</Pane>
  }
  if (query.isLoading || !data) return <Pane id="center-title" kicker="Context" title="Verify" className="center"><Skeleton rows={5} label="Loading the knowledge" /></Pane>
  if (!v) return <Pane id="center-title" kicker="Context" title="Verify" className="center"><Empty icon="info" title="No knowledge yet">Questions can be written once a knowledge version is ready.</Empty></Pane>
  return <VersionVerify key={v.id} v={v} />
}
