import { Fragment, useState } from 'react'
import { api } from '../api/adapter'
import type { Assertion, Snapshot, Tests } from '../api/types'
import type { StepProps } from '../Workbench'
import { useAction, useSkills } from '../lib/data'
import { goScreen } from '../lib/route'
import { currentTests } from '../lib/certification'
import { DemoTag } from '../components/release'
import { Banner, Copy, Empty, GateButton, Icon, Kpis, Pane, Section, Skeleton, StageList, StatusPill, Time, shortHash } from '../components/ui'
import { tips } from '../lib/actionTips'
import { approve, useApprovals } from '../lib/approvals'

const running = (s?: { status: string }) => s?.status === 'running' || s?.status === 'queued'

// Validation (15 Oct 2026, BuLLM confirmed workflow): Sandbox · Check · Certify · Commit over the SAME backend step 4
// and gates. Fully human-gated (18 Oct 2026, per user): every step ends with the FDE's Start / Approve / Retry and
// nothing advances by itself. The backend runs the sandbox and then the checks as ONE run (runTests), so Sandbox shows
// the environment stage and Check the assertion stage of that run; Sandbox and Check approvals are client-side
// (lib/approvals.ts) until the backend records them. Sandbox runs the isolated environment (runTests), Check shows the
// results and evidence. Certify, Commit and Staging complete are steps/Release.tsx on the real backend (#824, #994).
// One primary action per step, in the pinned footer.
type Part = 'sandbox' | 'check'
const PART: Record<Part, { kicker: string; title: string }> = {
  sandbox: { kicker: 'Create the isolated validation environment', title: 'Sandbox' },
  check: { kicker: 'Validation evidence', title: 'Check' },
}
export const SandboxCenter = (p: StepProps) => <Center {...p} part="sandbox" />
export const TestCenter = (p: StepProps) => <Center {...p} part="check" />

function useValidation(snap: Snapshot) {
  const m = snap.workflow?.manifest
  // Only results for THIS manifest hash count; an older run is shown as stale history.
  const t = currentTests(snap)
  const p = snap.persist
  const testing = running(t?.sandbox) || running(t?.promptfoo)
  const testsPassed = t?.promptfoo.status === 'succeeded'
  const testsFailed = t?.sandbox.status === 'failed' || t?.promptfoo.status === 'failed'
  return { m, t, p, testing, testsPassed, testsFailed, reviewed: !!t?.reviewedAt && testsPassed, committing: p.artifacts.some(running),
    isCommitted: !!m && p.committed?.hash === m.hash, deploying: running(p.deploy), isDeployed: !!m && p.deployed?.hash === m.hash }
}

function Center({ snap, part }: StepProps & { part: Part }) {
  const { rows } = useSkills(snap.skillsRevision)
  const v = useValidation(snap)
  const { m, t } = v
  const staleRun = !t ? snap.tests : undefined
  const shown = t ?? staleRun
  const name = (id: string) => rows?.find(r => r.id === id)?.name ?? id
  const passed = shown?.assertions.filter(a => a.status === 'pass').length ?? 0
  const P = PART[part]
  const row = (icon: string, label: string, detail: string, pill: string, tone?: string) =>
    <li key={label}><Icon name={icon} size={15} /><div><strong>{label}</strong><span className="muted xs">{detail}</span></div><span className={`dc-pill ${tone ?? ''}`}>{pill}</span></li>
  const sb = t?.sandbox
  return (
    <Pane id="center-title" kicker={P.kicker} title={P.title} className="center"
      actions={m && <span className="mono xs muted">manifest {m.version} · {shortHash(m.hash)}</span>}>
      {part === 'sandbox' && <>
        <ul className="dc-list">
          {row('tb-box', 'Sandbox environment', sb ? `Isolated sandbox · ${sb.status}${sb.error ? `: ${sb.error}` : ''}` : 'Created for each run, isolated from BAM_db and Staging',
            !sb ? 'Not run' : running(sb) ? 'Running' : sb.status === 'succeeded' ? 'Complete' : sb.status === 'failed' ? 'Failed' : sb.status, sb?.status === 'succeeded' ? 'tone-ok' : sb?.status === 'failed' ? 'tone-err' : running(sb) ? 'tone-info' : undefined)}
          {row('tb-code', 'Artifact version', m ? `Current Translate output · ${m.version} · ${shortHash(m.hash)}` : 'No translated artifact yet',
            m && snap.workflow?.approval?.hash === m.hash ? 'Attached' : 'Not approved', m && snap.workflow?.approval?.hash === m.hash ? 'tone-ok' : undefined)}
          {row('tb-list-check', 'Test inputs', t ? `${t.assertions.length} validation fixtures and assertions` : 'Validation fixtures and assertions run with the sandbox',
            !t ? 'With the run' : t.assertions.length ? 'Attached' : '0 fixtures - add one to enable testing', !t ? undefined : t.assertions.length ? 'tone-ok' : 'tone-warn')}
        </ul>
        {staleRun && <Banner tone="warn" icon="refresh"><strong>Earlier run is for another artifact.</strong> It tested {staleRun.manifestVersion} ({shortHash(staleRun.manifestHash)}); run the sandbox for {m?.version}.</Banner>}
        {t && <StageList stages={[t.sandbox]} />}
        <Section title="Run boundary"><p className="muted sm">Creates an isolated environment and deploys the generated skills into it. The checks on them follow on Check. Nothing is committed to BAM_db.</p></Section>
      </>}
      {part === 'check' && <>
        <Kpis label="Check summary" items={[
          { value: shown ? shown.assertions.length : '—', label: 'Checks' },
          { value: shown ? passed : '—', label: 'Passed', tone: shown && passed === shown.assertions.length && shown.assertions.length ? 'ok' : undefined },
          { value: shown ? shown.assertions.length - passed : '—', label: 'Failed', tone: shown && shown.assertions.length - passed ? 'err' : undefined },
        ]} />
        {!shown ? <Empty icon="tb-list-check" title="No results for this artifact">{m ? `Run the sandbox for ${m.version} (${shortHash(m.hash)}) first.` : 'Results appear after the sandbox run.'}</Empty> : <>
          {staleRun && <Banner tone="warn" icon="refresh"><strong>Stale results.</strong> This run tested manifest {staleRun.manifestVersion} ({shortHash(staleRun.manifestHash)}); the current manifest is {m?.version} ({m ? shortHash(m.hash) : '—'}). They are kept as history and cannot certify the edited artifact. Run the sandbox again.</Banner>}
          <dl className="kv inline">
            <div><dt>Run</dt><dd><Copy value={shown.runId} label="test run ID" /></dd></div>
            <div><dt>Tested manifest</dt><dd><span className="mono">{shown.manifestVersion}</span> · <Copy value={shown.manifestHash} display={shortHash(shown.manifestHash)} label="tested hash" /></dd></div>
            <div><dt>Approved SOW</dt><dd className="mono">v{shown.sowVersion}</dd></div>
            <div><dt>Started</dt><dd><Time iso={shown.startedAt} /></dd></div>
          </dl>
          <StageList stages={[shown.promptfoo]} />
          <Assertions t={shown} name={name} testing={v.testing} />
        </>}
        <div className="dc-rows">
          {snap.testHistory.length > 0 && <details>
            <summary><strong>Earlier runs</strong><span className="dc-count">{snap.testHistory.length}</span><Icon name="down" size={13} /></summary>
            <ul className="run-history">{snap.testHistory.map(h => (
              <li key={h.runId}><span className="mono xs">{h.runId}</span><span className="mono xs">{h.manifestVersion} · {h.manifestHash.slice(0, 8)}</span>
                <StatusPill status={h.promptfoo.status === 'succeeded' ? 'pass' : h.promptfoo.status === 'failed' ? 'fail' : h.promptfoo.status} text={h.promptfoo.status === 'succeeded' ? `Passed${h.reviewedAt ? ' · certified' : ''}` : undefined} />
                <Time iso={h.startedAt} /></li>
            ))}</ul>
          </details>}
        </div>
      </>}
    </Pane>
  )
}

// ---- pinned footers: one primary action each ------------------------------------------------------------------
const FootIn = ({ title, line, children }: { title: string; line?: string; children: React.ReactNode }) => (
  <div className="ws-foot-in" role="status" aria-live="polite">
    <div className="ws-foot-text"><strong>{title}</strong>{line && <span className="muted xs">{line}</span>}</div>{children}
  </div>
)
export function SandboxFooter({ snap, info }: StepProps) {
  const v = useValidation(snap)
  const a = useApprovals()
  const { busy, run } = useAction()
  const ro = info.editable ? undefined : 'This screen is read-only'
  const sb = v.t?.sandbox
  const start = () => void run('Run sandbox', () => api.runTests(), { step: 4 })
  if (sb && running(sb) || busy === 'Run sandbox') return <FootIn title="Setting up the sandbox..." line="Deploying the generated skills into an isolated environment">{null}</FootIn>
  if (sb?.status === 'failed') return <FootIn title="The sandbox could not be set up" line={sb.error ?? 'No reason reported'}>
    <GateButton icon="refresh" {...tips('4.8', 'Retry')} reason={ro} onClick={start}>Retry</GateButton></FootIn>
  // Approve accepts the sandbox for this hash and opens Check. It stays after approval (same handler; approving the
  // same hash again is a no-op) so the approved footer still leads on to Check (4-word rule: no "Continue" button).
  const approveBtn = <GateButton icon="tb-box" {...tips('4.8', 'Approve')} reason={ro} onClick={() => { approve({ sandbox: v.m!.hash }); goScreen('4.4') }}>Approve</GateButton>
  if (sb?.status === 'succeeded') return a.sandbox === v.m?.hash
    ? <FootIn title="Approved" line="The sandbox is ready; the checks run on Check">{approveBtn}</FootIn>
    : <FootIn title="Sandbox ready" line={`Isolated environment for ${v.m?.version} · ${v.m ? shortHash(v.m.hash) : ''}`}>{approveBtn}</FootIn>
  return <FootIn title="Ready" line="Uses the current Translate output and its test inputs">
    <GateButton icon="tb-box" {...tips('4.8', 'Start')} reason={ro ?? (!v.m ? 'No translated artifact yet' : snap.workflow?.approval?.hash !== v.m.hash ? 'Approve the generated skills in Translate first' : undefined)} onClick={start}>Start</GateButton></FootIn>
}
/** Check: the checks of the approved sandbox's run. Approve (aria-disabled until every check passes) opens Certify;
 *  Retry runs the sandbox and the checks again (one backend run). No Start of its own: see the note at the top. */
export function CheckFooter({ snap, info }: StepProps) {
  const v = useValidation(snap)
  const a = useApprovals()
  const { busy, run } = useAction()
  const ro = info.editable ? undefined : 'This screen is read-only'
  const t = v.t, pf = t?.promptfoo
  const sandboxOk = !!t && a.sandbox === v.m?.hash && t.sandbox.status === 'succeeded'
  if (!sandboxOk) return <FootIn title="Waiting for the sandbox" line="Start and approve the sandbox first">{null}</FootIn>
  if (running(pf) || busy === 'Run sandbox') return <FootIn title="Running checks..." line={`${t!.assertions.length} results so far`}>{null}</FootIn>
  const passed = t!.assertions.filter(x => x.status === 'pass').length
  if (pf?.status === 'failed') return <FootIn title="Some checks failed" line={`${passed} of ${t!.assertions.length} checks passed`}>
    <GateButton icon="refresh" {...tips('4.4', 'Retry')} reason={ro} onClick={() => void run('Run sandbox', () => api.runTests(), { step: 4 })}>Retry</GateButton></FootIn>
  if (a.check === t!.runId) return <FootIn title="Approved" line={`${passed} of ${t!.assertions.length} checks passed · Certify is next`}>{null}</FootIn>
  return <FootIn title="Checks finished" line={`${passed} of ${t!.assertions.length} checks passed`}>
    <GateButton icon="tb-list-check" {...tips('4.4', 'Approve')} reason={ro ?? (pf?.status === 'succeeded' ? undefined : 'Available once all checks pass.')}
      onClick={() => { approve({ check: t!.runId }); goScreen('4.5') }}>Approve</GateButton></FootIn>
}

// Assertions grouped by skill. The skill label is sticky while its rows scroll; every row expands into its evidence.
function Assertions({ t, name, testing }: { t: Tests; name: (id: string) => string; testing: boolean }) {
  const [open, setOpen] = useState<Set<string>>(() => new Set(t.assertions.filter(a => a.status === 'fail').map(a => a.id)))
  const toggle = (id: string) => setOpen(s => { const n = new Set(s); if (n.has(id)) n.delete(id); else n.add(id); return n })
  const passed = t.assertions.filter(a => a.status === 'pass').length
  const bySkill = [...new Set(t.assertions.map(a => a.skillId))]
  return (
    <Section title="Assertions" aside={t.assertions.length > 0 && <span className="muted sm">{passed} of {t.assertions.length} passed · select a row for its evidence</span>}>
      {t.assertions.length === 0 ? (testing ? <Skeleton rows={4} label="Running assertions" /> : <p className="muted sm">No assertion results reported.</p>) : (
        <div className="scroll-box assertions-box" tabIndex={0} aria-label="Assertion results">
          <table className="table assertions">
            <thead><tr><th scope="col">Assertion</th><th scope="col">Result</th></tr></thead>
            {bySkill.map(id => (
              <tbody key={id}>
                <tr className="skill-head"><th colSpan={2} scope="colgroup">{name(id)} <span className="mono xs muted">{id}</span></th></tr>
                {t.assertions.filter(a => a.skillId === id).map(a => (
                  <Fragment key={a.id}>
                    <tr className={`as-row ${a.status === 'fail' ? 'row-fail' : ''}`}>
                      <td>
                        <button className="as-toggle" aria-expanded={open.has(a.id)} aria-controls={`ev-${a.id}`} onClick={() => toggle(a.id)}>
                          <Icon name={open.has(a.id) ? 'down' : 'chevron'} size={12} />{a.name}
                        </button>
                        {a.message && <div className="stage-error xs">{a.message}</div>}
                      </td>
                      <td><StatusPill status={a.status} /></td>
                    </tr>
                    {open.has(a.id) && <tr className="as-evidence" id={`ev-${a.id}`}><td colSpan={2}><AssertionEvidence a={a} /></td></tr>}
                  </Fragment>
                ))}
              </tbody>
            ))}
          </table>
        </div>
      )}
    </Section>
  )
}

function AssertionEvidence({ a }: { a: Assertion }) {
  return (
    <dl className="evidence">
      <div><dt>Fixture</dt><dd><Copy value={a.fixture} label="fixture path" /></dd></div>
      <div><dt>Input</dt><dd className="mono xs pre">{a.input}</dd></div>
      <div><dt>Expected</dt><dd className="xs">{a.expected}</dd></div>
      <div><dt>Observed</dt><dd className={`mono xs pre ${a.status === 'fail' ? 'tone-err' : ''}`}>{a.observed}</dd></div>
      {a.message && <div><dt>Failure</dt><dd className="stage-error xs">{a.message}</dd></div>}
      <div><dt>Evidence</dt><dd><Copy value={a.evidence} display={`${a.evidence.slice(0, 34)}…`} label="evidence reference" /> <DemoTag /></dd></div>
    </dl>
  )
}
