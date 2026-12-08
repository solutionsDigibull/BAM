import { useEffect, useRef, useSyncExternalStore } from 'react'
import type { Snapshot, StepId } from '../api/types'
import { ROUTE_ALIASES, SCREEN_ROUTES, STEP_SCREEN } from '../tracker/trackerConfig'

// The workbench lives on one Next route (/projects/[projectId]); its screens are the URL hash (#/ingestion/upload).
// A hash change never starts a Next navigation, and deep links, reload and Back keep working.
const subs = new Set<() => void>()
const emit = () => subs.forEach(f => f())
// Browsed = the person picked this screen (left rail, back/forward). Automated steps reached by the flow, a reload or
// a redirect move on as soon as their work is done; a browsed one stays put so it can be looked at (no bounce).
let browsed = false
export const browsedHere = () => browsed
const read = (): string => (typeof location === 'undefined' ? '/' : location.hash.replace(/^#/, '') || '/')
if (typeof window !== 'undefined') window.addEventListener('popstate', () => { browsed = true; emit() })

export function navigate(path: string, { replace = false, browse = false } = {}) {
  if (read() === path) return
  browsed = browse
  const url = `${location.pathname}${location.search}#${path}`
  if (replace) history.replaceState(null, '', url)
  else history.pushState(null, '', url)
  emit()
}

export const usePath = () =>
  useSyncExternalStore(cb => { subs.add(cb); return () => { subs.delete(cb) } }, read, () => '/')

/** The current path for an old one (v3 moved or split some screens), or undefined. */
export const aliasOf = (path: string): string | undefined => ROUTE_ALIASES[path.replace(/\/+$/, '') || '/']

const pathOf = (id: string): string => SCREEN_ROUTES[id]?.path ?? '/'
export const RAG_ROUTES = { graph: pathOf('2.1'), schemas: pathOf('2.2'), quality: pathOf('2.3'), review: pathOf('2.4') } as const

export const goScreen = (id: string, browse = false) => { const r = SCREEN_ROUTES[id]; if (r) navigate(r.path, { browse }) }
/** Open the screen where a backend workbench step is worked on. */
export const goStep = (step: StepId) => goScreen(STEP_SCREEN[step])

/** Where the work is right now: Upload first, then Parse once the batch is ingested, then the active workbench step. */
export function activeScreen(snap: Snapshot): string {
  if (snap.activeStep === 1 && !snap.sow) return !snap.uploads.length || !snap.ingestion ? '1.1' : '1.9'
  return STEP_SCREEN[snap.activeStep]
}

// ---- follow the work (#1461) ---------------------------------------------------------------------------------------
/** The order the backend's work moves through its screens (Snapshot.work). */
const WORK_ORDER = ['2.1', STEP_SCREEN[1], STEP_SCREEN[2], STEP_SCREEN[3], STEP_SCREEN[4]]
/** The screens where a person is watching each piece of work: Index and Context readiness both show the knowledge
 *  build, and Template and Translate both show the build. */
const WATCHING: Readonly<Record<string, readonly string[]>> = { '2.1': ['2.1', '2.4'], [STEP_SCREEN[3]]: [STEP_SCREEN[3], '4.3'] }

/** Where the view should go when the work moves from `from` to `to` while the person is on `screen`: the new work's
 *  screen when the work moved forward and the person was watching the work that just finished, otherwise nowhere. */
export function followTo(from: string | undefined, to: string | undefined, screen: string | undefined): string | undefined {
  if (!from || !to || from === to || !screen) return undefined
  if (WORK_ORDER.indexOf(to) <= WORK_ORDER.indexOf(from)) return undefined // never backward (a rebuild, a reopen)
  return (WATCHING[from] ?? [from]).includes(screen) ? to : undefined
}

/** Moves the view along with the backend's work (#1461). Only a change seen in this session moves it: the first
 *  snapshot (a reload, a deep link) never does, and a person who opened another screen stays where they are. */
export function useFollowWork(loaded: boolean, work: string | undefined, screen: string | undefined) {
  const last = useRef<{ work?: string } | undefined>(undefined)
  useEffect(() => {
    if (!loaded) return
    const from = last.current
    if (from && from.work === work) return // only the screen changed: a screen change alone never moves the view
    last.current = { work }
    const to = from && followTo(from.work, work, screen)
    if (to) goScreen(to)
  }, [loaded, work, screen])
}
