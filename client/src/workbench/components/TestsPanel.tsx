import { useState } from 'react'
import type { CasePost, CasePut, ExpectedTerminal, HarnessTrace, SubSkillState, TestCaseOut, TestRunOut } from '@/contracts'
import { projectIdOfPath } from '../lib/evidence'
import {
  isForbidden, jsonText, kindLabel, passText, problemText, resultsByCase, RUN_LABEL, runTone, sandboxLogsUrl, useSubSkillTests,
  useTestRuns, useTestRunTraces,
} from '../lib/subSkillTests'
import { useBuilds } from '../lib/workflowBuilds'
import { api } from '../api/adapter'
import { canDeleteTestCase, LOCKED_TEST_CASES_MESSAGE, MIN_TEST_CASES_MESSAGE, testCaseFieldProblems, testCaseInputProblems, testCaseWriteFailure, testCasesReadOnly } from '../lib/testCaseEditor'
import { Banner, Copy, Empty, ErrorState, Icon, Section, Skeleton, StatusPill, Time } from './ui'
import './testsPanel.css'

// Translate (4.3): read-only run results, traces, and logs (#715), plus versioned FDE case editing (#128).
// Case edits never start a run or change certified/frozen evidence; a non-certifying run is labeled explicitly.

function Forbidden() {
  return <ErrorState title="You can't see these tests">Your account is not assigned to this project, or the workflow does not exist.</ErrorState>
}
const retryAction = (refetch: () => unknown) => <button className="btn btn-primary" onClick={() => void refetch()}>Retry</button>
const Json = ({ label, value }: { label: string; value: unknown }) => (
  <details className="tp-json"><summary>{label}</summary><pre tabIndex={0} aria-label={label}>{jsonText(value)}</pre></details>
)

type CaseDraft = { name: string; input: Record<string, unknown>; expected_terminal: ExpectedTerminal }
type EditingCase = { kind: 'add' } | { kind: 'edit'; testCase: TestCaseOut }

function CaseEditor({ editing, schema, saving, problems, onSave, onCancel }: {
  editing: EditingCase
  schema: Record<string, unknown> | null
  saving: boolean
  problems: { path: string; message: string }[]
  onSave: (draft: CaseDraft) => void
  onCancel: () => void
}) {
  const original = editing.kind === 'edit' ? editing.testCase : undefined
  const [name, setName] = useState(original?.name ?? '')
  const [terminal, setTerminal] = useState<ExpectedTerminal>(original?.expected_terminal ?? 'SUCCESS')
  const [inputText, setInputText] = useState(JSON.stringify(original?.input ?? {}, null, 2))
  const inputProblems = testCaseInputProblems(inputText, schema)
  const nameValid = editing.kind === 'edit' || (name.trim().length > 0 && name.trim().length <= 120)
  const allProblems = inputProblems.length ? inputProblems : problems
  const save = () => {
    if (!nameValid || inputProblems.length) return
    try {
      const input = JSON.parse(inputText) as Record<string, unknown>
      onSave({ name: original?.name ?? name.trim(), input, expected_terminal: terminal })
    } catch {
      // `testCaseInputProblems` already reports invalid JSON.
    }
  }
  return (
    <section className="tp-editor" aria-label={original ? `Edit ${original.name}` : 'Add a test case'}>
      <h3>{original ? `Edit ${original.name}` : 'Add a test case'}</h3>
      {original ? <p className="muted xs">The name and case kind are fixed.</p> : (
        <label className="tp-field">Name
          <input aria-label="Case name" maxLength={120} value={name} onChange={e => setName(e.target.value)} />
        </label>
      )}
      <label className="tp-field">Expected terminal state
        <select aria-label="Expected terminal state" value={terminal} onChange={e => setTerminal(e.target.value as ExpectedTerminal)}>
          <option value="SUCCESS">SUCCESS</option><option value="ESCALATED">ESCALATED</option><option value="NO_OP">NO_OP</option>
        </select>
      </label>
      <label className="tp-field">Input JSON
        <textarea aria-label="Input JSON" rows={10} spellCheck={false} value={inputText} onChange={e => setInputText(e.target.value)} />
      </label>
      {allProblems.length > 0 && <ul className="tp-field-errors" aria-label="Input errors">{allProblems.map(p => <li key={`${p.path}|${p.message}`}><code>{p.path}</code> {p.message}</li>)}</ul>}
      <div className="tp-editor-actions">
        <button className="btn btn-secondary sm" disabled={saving} onClick={onCancel}>Cancel</button>
        <button className="btn btn-primary sm" disabled={saving || !nameValid || inputProblems.length > 0} onClick={save}>{saving ? 'Saving…' : 'Save case'}</button>
      </div>
    </section>
  )
}

function Cases({ cases, readOnly, disabled, onAdd, onEdit, onDelete }: {
  cases: TestCaseOut[]
  readOnly: boolean
  disabled: boolean
  onAdd: () => void
  onEdit: (testCase: TestCaseOut) => void
  onDelete: (testCase: TestCaseOut) => void
}) {
  return (
    <>
      {!readOnly && <button className="btn btn-secondary sm tp-add-case" disabled={disabled} onClick={onAdd}>Add case</button>}
      {readOnly && <p className="muted xs">{LOCKED_TEST_CASES_MESSAGE}</p>}
      <ul className="tp-cases" aria-label="Test cases">
        {cases.map(c => (
          <li key={c.name}>
            <div className="tp-case-head"><strong>{c.name}</strong><span className="pill tone-muted">{kindLabel(c.kind)}</span><span className="muted xs">ends {c.expected_terminal.toLowerCase().replace('_', ' ')}</span>
              {!readOnly && <span className="tp-case-actions"><button className="btn btn-secondary sm" aria-label={`Edit ${c.name}`} disabled={disabled} onClick={() => onEdit(c)}>Edit</button><button className="btn btn-secondary sm" aria-label={`Delete ${c.name}`} disabled={disabled || !canDeleteTestCase(cases.length)} title={canDeleteTestCase(cases.length) ? undefined : MIN_TEST_CASES_MESSAGE} onClick={() => onDelete(c)}>Delete</button></span>}
            </div>
            <Json label={`Input of ${c.name}`} value={c.input} />
            {c.expected_output && <Json label={`Expected output of ${c.name}`} value={c.expected_output} />}
          </li>
        ))}
      </ul>
    </>
  )
}

function TestData({ workflowId, subId, state }: { workflowId: string; subId: string; state: SubSkillState | undefined }) {
  const { data, error, isLoading, refetch } = useSubSkillTests(workflowId, subId)
  const [editing, setEditing] = useState<EditingCase | null>(null)
  const [saving, setSaving] = useState(false)
  const [stale, setStale] = useState(false)
  const [writeMessage, setWriteMessage] = useState<string>()
  const [fieldProblems, setFieldProblems] = useState<{ path: string; message: string }[]>([])
  if (error) return isForbidden(error) ? <Forbidden /> : <ErrorState title="Could not load the test data" action={retryAction(refetch)}>{problemText(error)}</ErrorState>
  if (isLoading || !data) return <Skeleton rows={4} label="Loading the test data" />
  const d = data.dataset
  if (!d) return <Empty icon="file" title="No test data yet">The build generates synthetic test cases for each Sub-Skill before it runs them.</Empty>
  const readOnly = testCasesReadOnly(state)
  const clearWriteError = () => { setStale(false); setWriteMessage(undefined); setFieldProblems([]) }
  const failedWrite = (error: unknown) => {
    const failure = testCaseWriteFailure(error)
    if (failure.kind === 'stale') setStale(true)
    else setWriteMessage(failure.text)
    setFieldProblems(testCaseFieldProblems(error))
  }
  const save = async (draft: CaseDraft) => {
    if (!editing || !d || readOnly) return
    setSaving(true); clearWriteError()
    try {
      if (editing.kind === 'add') {
        const body: CasePost = { name: draft.name, input: draft.input as CasePost['input'], expected_terminal: draft.expected_terminal }
        await api.addTestCase(workflowId, subId, body, d.sha256)
      } else {
        const body: CasePut = { input: draft.input as CasePut['input'], expected_terminal: draft.expected_terminal }
        await api.editTestCase(workflowId, subId, editing.testCase.id, body, d.sha256)
      }
      setEditing(null)
      await refetch()
    } catch (writeError) {
      failedWrite(writeError)
    } finally {
      setSaving(false)
    }
  }
  const remove = async (testCase: TestCaseOut) => {
    if (!canDeleteTestCase(d.cases.length) || readOnly) return
    if (!window.confirm(`Delete the test case “${testCase.name}”?`)) return
    setSaving(true); clearWriteError()
    try {
      await api.deleteTestCase(workflowId, subId, testCase.id, d.sha256)
      await refetch()
    } catch (writeError) {
      failedWrite(writeError)
    } finally {
      setSaving(false)
    }
  }
  const reload = async () => { clearWriteError(); await refetch() }
  return (
    <>
      <dl className="kv inline">
        <div><dt>Version</dt><dd className="mono">{d.version}</dd></div>
        <div><dt>Cases</dt><dd>{d.cases.length}</dd></div>
        <div><dt>Data</dt><dd>{d.edited_by_fde ? 'Edited by you' : 'Synthetic, generated'}</dd></div>
        <div><dt>Hash</dt><dd><Copy value={d.sha256} display={d.sha256.slice(0, 12)} label="test data hash" /></dd></div>
        <div><dt>Created</dt><dd><Time iso={d.created_at} /></dd></div>
      </dl>
      {stale && <div className="tp-stale" role="alert"><span>{"Someone else changed these test cases. Reload to see their version; nothing was overwritten."}</span><button className="btn btn-secondary sm" onClick={() => void reload()}>Reload</button></div>}
      {writeMessage && <div className="tp-write-error" role="alert">{writeMessage}</div>}
      <Cases cases={d.cases} readOnly={readOnly} disabled={saving || editing !== null} onAdd={() => { clearWriteError(); setEditing({ kind: 'add' }) }} onEdit={testCase => { clearWriteError(); setEditing({ kind: 'edit', testCase }) }} onDelete={testCase => void remove(testCase)} />
      {editing && <CaseEditor key={editing.kind === 'edit' ? editing.testCase.id : 'add'} editing={editing} schema={data.input_schema ?? null} saving={saving} problems={fieldProblems} onSave={draft => void save(draft)} onCancel={() => { setEditing(null); clearWriteError() }} />}
    </>
  )
}

function Trace({ t }: { t: HarnessTrace }) {
  return (
    <section className="tp-trace" aria-label={`Trace of ${t.case_id}`}>
      <header><strong>{t.case_id}</strong><span className="muted xs">{t.terminal ?? 'no end state'} · {t.iterations} iteration{t.iterations === 1 ? '' : 's'} · {t.handoff_rows} handoff row{t.handoff_rows === 1 ? '' : 's'}</span></header>
      {t.error && <Banner tone="err" icon="alert"><strong>{t.error.category.replace(/_/g, ' ').toLowerCase()}</strong> in the {t.error.step} step of pass {t.error.pass}: {t.error.message}</Banner>}
      <ol className="tp-passes" aria-label={`Passes of ${t.case_id}`}>
        {t.passes.map(p => (
          <li key={p.pass}>
            <span className="mono xs">pass {p.pass}</span>
            <span className={`pill tone-${p.gate_eval.success ? 'ok' : p.gate_eval.escalation ? 'err' : 'warn'}`}>{p.gate_eval.success ? 'Gate passed' : p.gate_eval.escalation ? 'Escalated' : 'Gate not met'}</span>
            <span className="muted xs">action {p.action_ms} ms · check {p.check_ms} ms</span>
            {p.ui_update && <span className="tp-ui xs">{p.ui_update}</span>}
          </li>
        ))}
      </ol>
    </section>
  )
}

function Traces({ workflowId, subId, runId }: { workflowId: string; subId: string; runId: string }) {
  const { traces, error, isLoading, refetch } = useTestRunTraces(workflowId, subId, runId)
  if (error) return isForbidden(error) ? <Forbidden /> : <ErrorState title="Could not load the traces" action={retryAction(refetch)}>{problemText(error)}</ErrorState>
  if (isLoading || !traces) return <Skeleton rows={3} label="Loading the traces" />
  if (traces.length === 0) return <p className="muted xs">No trace was recorded for this run.</p>
  return <div className="tp-traces">{traces.map(t => <Trace key={t.case_id} t={t} />)}</div>
}

function Run({ run, workflowId, subId, projectId }: { run: TestRunOut; workflowId: string; subId: string; projectId?: string }) {
  const [traces, setTraces] = useState(false)
  const cases = resultsByCase(run)
  return (
    <li className="tp-run" data-run={run.id}>
      <div className="tp-run-head">
        <span className={`pill tone-${runTone(run.state)}`}>{RUN_LABEL[run.state]}</span>
        <strong>{passText(run)}</strong>
        <span className="muted xs"><Time iso={run.created_at} /></span>
        <Copy value={run.suite_sha256} display={run.suite_sha256.slice(0, 10)} label="suite hash" />
        {projectId && <a className="btn btn-secondary sm" href={sandboxLogsUrl(projectId, workflowId, run.sandbox_run_id)} download aria-label={`Download the sandbox log of the run from ${run.created_at}`}><Icon name="download" size={12} />Sandbox log</a>}
      </div>
      {run.non_certifying && <Banner tone="info" icon="alert">This run does not certify: it ran on a sandbox whose result never counts toward certification.</Banner>}
      {cases.length > 0 && (
        <ul className="tp-results" aria-label="Results by case">
          {cases.map(c => (
            <li key={c.name}>
              <StatusPill status={c.passed ? 'pass' : 'fail'} /><strong className="xs">{c.name}</strong>
              <span className="muted xs">{c.results.map(r => `${r.type.replace(/_/g, ' ')} ${r.passed ? 'passed' : 'failed'}${r.message ? ` (${r.message})` : ''}`).join(' · ')}</span>
            </li>
          ))}
        </ul>
      )}
      <button type="button" className="btn btn-secondary sm" aria-expanded={traces} onClick={() => setTraces(t => !t)}><Icon name={traces ? 'down' : 'chevron'} size={12} />{traces ? 'Hide the traces' : 'Show the traces'}</button>
      {traces && <Traces workflowId={workflowId} subId={subId} runId={run.id} />}
    </li>
  )
}

function Runs({ workflowId, subId }: { workflowId: string; subId: string }) {
  const { runs, error, isLoading, refetch } = useTestRuns(workflowId, subId)
  const projectId = typeof window === 'undefined' ? undefined : projectIdOfPath(window.location.pathname)
  if (error) return isForbidden(error) ? <Forbidden /> : <ErrorState title="Could not load the test runs" action={retryAction(refetch)}>{problemText(error)}</ErrorState>
  if (isLoading || !runs) return <Skeleton rows={4} label="Loading the test runs" />
  if (runs.length === 0) return <Empty icon="file" title="Tests not run yet">The build runs the test cases in the sandbox once the Sub-Skill&apos;s code passes its gates.</Empty>
  return <ul className="tp-runs" aria-label="Test runs">{runs.map(r => <Run key={r.id} run={r} workflowId={workflowId} subId={subId} projectId={projectId} />)}</ul>
}

/** The panel body: pick a Sub-Skill, then its test data and runs. Loading, empty, error and forbidden are shown. */
export function TestsPanel({ workflowId }: { workflowId?: string }) {
  const builds = useBuilds(workflowId)
  const [sub, setSub] = useState<string>()
  if (!workflowId) return <Empty icon="file" title="No tests yet">The tests appear here once the build has started.</Empty>
  if (builds.error) return isForbidden(builds.error) ? <Forbidden /> : <ErrorState title="Could not load the Sub-Skills" action={retryAction(builds.refetch)}>{problemText(builds.error)}</ErrorState>
  if (builds.isLoading || !builds.data) return <Skeleton rows={5} label="Loading the Sub-Skills" />
  const rows = builds.data.sub_skills
  if (rows.length === 0) return <Empty icon="file" title="Nothing is building">This workflow has no Sub-Skills to test yet.</Empty>
  const id = rows.some(r => r.sub_skill_id === sub) ? sub! : rows[0]!.sub_skill_id
  return (
    <div className="tp" aria-label="Tests" data-testid="tests">
      <div className="tp-pick">
        <label className="xs muted" htmlFor="tp-sub">Sub-Skill</label>
        <select id="tp-sub" value={id} onChange={e => setSub(e.target.value)}>{rows.map(r => <option key={r.sub_skill_id} value={r.sub_skill_id}>{r.skill_name} ({r.skill_id})</option>)}</select>
      </div>
      <Section title="Test runs"><Runs key={`r-${id}`} workflowId={workflowId} subId={id} /></Section>
      <Section title="Test data"><TestData key={`d-${id}`} workflowId={workflowId} subId={id} state={rows.find(r => r.sub_skill_id === id)?.state} /></Section>
      <p className="muted xs">Test data starts with generated cases. FDE edits are versioned and never change a certified or frozen Sub-Skill.</p>
    </div>
  )
}
