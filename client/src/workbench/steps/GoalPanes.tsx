// Goal screen (4 Nov 2026, approved assistant redesign): one large typeable input with a cycling example as ghost text,
// no dropdown sentence and no What / Who / Where cards. Sending the goal saves it on the project (lib/goal.ts, #720) and
// shows it as the first chat message; that opens the files pane, and adding files opens the outputs pane. No approval step.
// The goal screen has its own address, #/goal (#720); once a goal is saved, the Upload screen (#/ingestion/upload) takes over.
// Caret fix (5 Nov 2026, screenshot): the fixed phrase "Build an AI agent that automates " is real text the box starts
// with and the caret starts right after it; typing replaces the cycling example tail.
import './goal.css'
import { useEffect, useRef, useState } from 'react'
import { setUi } from '../lib/store'
import { GOAL_MAX, NEUTRAL_WHERE, NEUTRAL_WHO, goalSpans, saveGoal, useGoal, type GoalSpan } from '../lib/goal'
import { Icon } from '../components/ui'
import { ChromaticButton } from '../components/chromatic/chromatic-button'
import bull from '../assets/login/bull-head-transparent.png'

export const GOAL_PREFIX = 'Build an AI agent that automates '
const EXAMPLES = ['Quoting for Sales managers at SMB manufacturers in India', 'RFQ responses for Procurement and sourcing teams in Europe', 'Quality engineering for Plant and maintenance managers in Southeast Asia']

/** The cycling example: types out, holds, deletes, moves to the next. Ghost text only: it is never the input's value. */
function useMarquee(active: boolean): string {
  const [text, setText] = useState<string>(EXAMPLES[0]!)
  const reduce = typeof matchMedia !== 'undefined' && matchMedia('(prefers-reduced-motion: reduce)').matches
  useEffect(() => {
    if (!active || reduce) return
    let i = 0, n = 0, dir: 1 | -1 = 1, t: ReturnType<typeof setTimeout>
    const tick = () => {
      const full = EXAMPLES[i]
      n += dir
      setText(full!.slice(0, n))
      if (dir === 1 && n >= full!.length) { dir = -1; t = setTimeout(tick, 1800); return }
      if (dir === -1 && n <= 0) { dir = 1; i = (i + 1) % EXAMPLES.length; t = setTimeout(tick, 350); return }
      t = setTimeout(tick, dir === 1 ? 38 : 18)
    }
    setText(''); t = setTimeout(tick, 300)
    return () => clearTimeout(t)
  }, [active, reduce])
  return text
}

/** Sends a typed goal: saved on the project and shown as the first chat message. */
export function sendGoal(raw: string) {
  const text = raw.trim()
  if (!text) return
  void saveGoal(text)
  setUi({ fdeGoals: /^build an ai agent/i.test(text) ? text : GOAL_PREFIX + (/^[A-Z][a-z]/.test(text) ? text.charAt(0).toLowerCase() + text.slice(1) : text) })
}

/** Option A motion: a copy of the goal card flies from the start screen to the chat composer slot (700ms, ease-in-out),
 *  its text crossfading to the composer placeholder; the real composer owns the slot at the end. The workspace starts
 *  fading in 100ms after the hero, so there is never a blank frame. */
function flyCard(box: HTMLElement, text: string, go: () => void) {
  const r = box.getBoundingClientRect(), cs = getComputedStyle(box)
  const fly = document.createElement('div')
  fly.className = 'fs-fly'
  Object.assign(fly.style, { left: `${r.left}px`, top: `${r.top}px`, width: `${r.width}px`, height: `${r.height}px`, background: cs.backgroundColor,
    border: cs.border, boxShadow: cs.boxShadow, borderRadius: cs.borderRadius })
  const t = document.createElement('div'), ph = document.createElement('div')
  t.className = 'fs-fly-text'; t.textContent = text
  ph.className = 'fs-fly-ph'; ph.textContent = 'Ask about this project...'
  fly.append(t, ph)
  document.body.append(fly)
  box.style.visibility = 'hidden'
  const ease = 'cubic-bezier(.65,0,.35,1)'
  setTimeout(() => {
    document.documentElement.dataset.fsLanding = '1' // hides the live composer until the card lands
    go() // the workspace takes over underneath (it fades in; the gradient fades out)
    let tries = 0
    const land = () => {
      const c = document.querySelector('.assist .as-composer') as HTMLElement | null
      const tr = c?.getBoundingClientRect()
      if (!tr || !tr.width) { if (++tries < 40) { requestAnimationFrame(land); return } fly.remove(); delete document.documentElement.dataset.fsLanding; return }
      const kf = { left: `${tr.left}px`, top: `${tr.top}px`, width: `${tr.width}px`, height: `${tr.height}px`, borderRadius: '18px' }
      const move = fly.animate([{ left: fly.style.left, top: fly.style.top, width: fly.style.width, height: fly.style.height, borderRadius: cs.borderRadius }, kf],
        { duration: 700, easing: ease, fill: 'forwards' })
      t.animate([{ opacity: 1 }, { opacity: 1, offset: .6 }, { opacity: 0 }], { duration: 700, fill: 'forwards' })
      ph.animate([{ opacity: 0 }, { opacity: 0, offset: .6 }, { opacity: 1 }], { duration: 700, fill: 'forwards' })
      move.onfinish = () => {
        // Hand off to the live composer over 140ms.
        const out = fly.animate([{ opacity: 1 }, { opacity: 0 }], { duration: 140, fill: 'forwards' })
        out.onfinish = () => { fly.remove(); delete document.documentElement.dataset.fsLanding }
      }
    }
    requestAnimationFrame(() => requestAnimationFrame(land))
  }, 100)
}

// `neutral`: what the card shows once the What is written but the goal does not name this part (BUG-01, #1192), the
// same wording parseGoal uses. Before anything is typed, the hints show.
const GOAL_PARTS = [{ label: 'What', hint: 'what it automates', neutral: '' }, { label: 'Who', hint: 'for who', neutral: NEUTRAL_WHO },
  { label: 'Where', hint: 'in where', neutral: NEUTRAL_WHERE }] as const

/** Middle pane on Upload while the thread is empty and no goal is expanded yet. */
export function GoalCapture() {
  const PLEN = GOAL_PREFIX.length
  // The box starts with the fixed phrase as real text; the caret starts right after it (5 Nov 2026) and never goes inside it.
  const [value, setValue] = useState(GOAL_PREFIX)
  const [focus, setFocus] = useState(false)
  const [exit, setExit] = useState(false)
  const leaving = useRef(false)
  const ta = useRef<HTMLTextAreaElement>(null)
  // The examples cycle after the fixed phrase until the person types; they stop then and never write into the box.
  const example = useMarquee(value === GOAL_PREFIX)
  useEffect(() => { const e = ta.current; if (e) { e.focus(); e.setSelectionRange(PLEN, PLEN) } }, []) // focus when the goal pane first appears
  useEffect(() => { const e = ta.current; if (e) { e.style.height = 'auto'; e.style.height = `${Math.min(e.scrollHeight, 160)}px` } }, [value])
  const typed = value.slice(PLEN)
  const empty = !typed.trim()
  const spans = goalSpans(value)
  // The box holds at most GOAL_MAX characters, the fixed phrase included (what is saved). The counter shows how many are
  // used; at the limit a polite status says why typing stops (BUG-02, #1193).
  const full = value.length >= GOAL_MAX
  /** Click a What/Who/Where card: select its part in the box; a part not written yet puts the caret at the end. */
  const highlightPart = (span: GoalSpan) => {
    const e = ta.current
    if (!e) return
    e.focus()
    e.setSelectionRange(span ? span[0] : e.value.length, span ? span[1] : e.value.length)
  }
  const boxRef = useRef<HTMLDivElement>(null)
  const send = () => {
    if (empty || leaving.current) return
    const go = () => sendGoal(value)
    // Fade & Settle (5 Nov 2026, option A): the hero fades out while the goal card flies to the chat composer slot and
    // docks there as the workspace fades in around it - nothing vanishes in a hard cut. Reduced motion skips it.
    if (window.matchMedia('(prefers-reduced-motion: reduce)').matches || !boxRef.current) { go(); return }
    leaving.current = true
    setExit(true)
    flyCard(boxRef.current, value, go)
  }
  return <div className={`goal${exit ? ' goal-exit' : ''}`}>
    <h1 id="goal-title" className="goal-head" tabIndex={-1}>Name the agent and let the <img src={bull.src} alt="BuLLM" className="goal-bull" /> build it</h1>
    <p className="goal-lede">Type the goal. BuLL does the rest.</p>
    <div className="goal-box" ref={boxRef}>
      {value === GOAL_PREFIX && <div className="goal-ghost" aria-hidden><span className="goal-ghost-pre">{GOAL_PREFIX}</span><span className="goal-ghost-tail">{example}</span></div>}
      <textarea ref={ta} className="goal-input" rows={1} value={value} aria-label="Agent goal" maxLength={GOAL_MAX} aria-describedby="goal-count"
        onChange={e => {
          if (e.target.value.startsWith(GOAL_PREFIX)) { setValue(e.target.value); return }
          // An edit landed inside the fixed phrase (drop, spell-check, autofill): restore it and put the caret after it.
          requestAnimationFrame(() => ta.current?.setSelectionRange(PLEN, PLEN))
        }}
        onSelect={e => { const t = e.currentTarget; if (t.selectionStart < PLEN || t.selectionEnd < PLEN) t.setSelectionRange(Math.max(t.selectionStart, PLEN), Math.max(t.selectionEnd, PLEN)) }}
        onFocus={() => setFocus(true)} onBlur={() => setFocus(false)}
        onKeyDown={e => {
          const t = e.currentTarget
          if (e.key === 'Backspace' && t.selectionStart <= PLEN && t.selectionEnd <= PLEN) { e.preventDefault(); return }
          if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); send() }
        }} />
      <ChromaticButton type="button" className="goal-send" aria-label="Send goal" aria-disabled={empty || undefined} disabled={empty} onClick={send}><Icon name="tb-arrow-right" size={18} /></ChromaticButton>
    </div>
    <p className={`goal-count${full ? ' goal-count-full' : ''}`}>
      <span role="status">{full ? `Goal is limited to ${GOAL_MAX} characters.` : ''}</span>
      <span id="goal-count">{value.length} / {GOAL_MAX}</span>
    </p>
    <div className="goal-parts" role="group" aria-label="What, who and where in your goal">
      {GOAL_PARTS.map((p, i) => {
        const span = spans[i] ?? null
        const text = span ? value.slice(span[0], span[1]) : ''
        const neutral = !text && spans[0] ? p.neutral : ''
        return <button type="button" key={p.label} className={`goal-part${span ? '' : ' goal-part-empty'}`}
          aria-label={text ? `${p.label}: ${text}. Highlight it in the goal.`
            : neutral ? `${p.label} is not in the goal, so ${neutral} is used. Go to the end of the goal.`
              : `${p.label} is not in the goal yet. Go to the end of the goal.`}
          onClick={() => highlightPart(span)}>
          <span className="goal-part-label">{p.label}</span>
          <span className="goal-part-value">{text || neutral || p.hint}</span>
        </button>
      })}
    </div>
  </div>
}

/** The saved goal as the first chat message, with one line saying where it is kept. Nothing is generated from it. */
export function GoalExpansion() {
  const text = useGoal(s => s.text)
  const error = useGoal(s => s.error)
  const isatvon = useGoal(s => s.isatvon)
  if (!text) return null
  return <>
    <div className="as-urow"><div className="as-uline"><div className="as-msg as-user"><p>{text}</p></div></div></div>
    <div className="as-arow"><span className="as-avatar" aria-hidden><img src={bull.src} alt="" /></span><div className="as-abody"><div className="as-msg as-bot goal-draft">
      {isatvon.length > 0 && <>
        {/* The ISATVON template under the goal (#798): fixed text from the server, read-only, display only. */}
        <p className="goal-draft-title"><strong>ISATVON</strong><span>The template this agent works under</span></p>
        <dl className="goal-rows" aria-label="ISATVON template">{isatvon.map(s => <div key={s.key} className="goal-row">
          <dt><code>{s.key}</code>{s.label}</dt>
          <dd style={{ whiteSpace: 'pre-line' }}>{s.text}</dd>
        </div>)}</dl>
      </>}
      {error
        ? <p role="alert">{error}</p>
        : <p>Saved on the project. The knowledge graph and the SOW use it as context. Add your files on the left to start.</p>}
    </div></div></div>
  </>
}
