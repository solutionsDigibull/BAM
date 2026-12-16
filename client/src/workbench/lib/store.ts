import { useSyncExternalStore } from 'react'
import Uppy from '@uppy/core'
import { api, type BamApi } from '../api/adapter'
import { browserDraftKey } from '@/lib/browser-drafts'
import { ACCEPTED_TYPES, MAX_UPLOAD_BYTES } from '../api/types'
import { initialStatuses, type Statuses } from '../tracker/trackerConfig'
import { localTrackerStorage, TRACKER_KEY, type TrackerStorage } from '../tracker/trackerStorage'
import { addFilesLocked, clearGoalContext } from './goal'

// UI-only state: what the viewer is looking at. Process state lives in the backend snapshot.
export interface Ui {
  theme: 'dark' | 'light'
  env: 'FDE' | 'Staging'
  settingsOpen: boolean
  passage?: string
  codeFocus?: { file: string; line?: number }
  /** Collapsed side panes in the 3-pane workbench screens. */
  collapsed: { left: boolean; right: boolean }
  tracker: TrackerState
  /** Files refused at intake in this session (type/size limits, upload errors), with the reason. Shown in 1.2 and 1.4. */
  rejected: { name: string; reason: string; at: string }[]
  /** Files discarded from Upload in this session (Discard / Delete file / Replace), with the reason. Shown collapsed as Archive in 1.1. Discarding never deletes file data. */
  archived: { name: string; reason: string; at: string }[]
  /** Upload retry notes by file id: set when a retry was refused because the file had already recovered. */
  retryNotes: Record<string, string>
  /** Set by Review's Add files (5 Nov 2026): Upload opens this picker as soon as its intake handler is registered. */
  armPicker?: 'files' | 'folder' | 'zip'
  /** Upload record selected in 1.3 File detail. */
  fileDetail?: string
  /** Skill selected in 3.3 Skills/code review. */
  reviewSkill?: string
  /** FDE Intake Objectives & Scope Directives (typed or Windows Voice-to-Text). */
  fdeGoals?: string
  /** v3 shell: collapsed NAVIGATE and Enterprise Assistant panes (saved as `bam-shell-v2`). */
  shell: { nav: boolean; assistant: boolean }
  /** Narrow screens: which shell pane is open as an overlay drawer. */
  drawer: 'nav' | 'assistant' | null
  /** Usage & improvement filters (kept while you move around the app). */
  usage: { client: string; workflow: string; range: '7d' | '30d' | '90d' }
  /** Improvement notes (Usage & improvement). Proposals only: they never change the workflow. Saved as `bam-improvement-notes`. */
  notes: { id: string; text: string; at: string }[]
  /** Schemas: the schema open on screen (field edits typed in the assistant apply to it). */
  ragSchema?: string
  /** A question a screen puts to the assistant (a graph node click): appended to the thread once per id. */
  assistantAsk?: { id: number; text: string }
}

// Manual progress tracker; lives in the same store the stepper navigates with.
export interface TrackerState {
  /** Manual statuses; shown only while `basis` matches the evidence (effectiveStatuses). */
  statuses: Statuses
  basis: Partial<Statuses>
  /** Workflow evidence per screen (tracker/evidence.ts), not persisted. */
  evidence: Statuses
  /** Screens whose evidence is from a previous RAG run. */
  previous: string[]
  openTask: string | null
  selected: string | null
  /** Edits stay disabled until saved progress has loaded. */
  loaded: boolean
  storageError?: string
}
let currentTrackerStorage = localTrackerStorage()
export const trackerStorage: TrackerStorage = {
  load: () => currentTrackerStorage.load(),
  save: (statuses, basis) => currentTrackerStorage.save(statuses, basis),
}

const saved = (() => { try { return localStorage.getItem('bam-theme') } catch { return null } })()
const savedPanes = (() => { try { return JSON.parse(localStorage.getItem('bam-panes-v3') ?? 'null') as Ui['collapsed'] | null } catch { return null } })()
// `bam-shell-v2` (21 Oct 2026): the old `bam-shell` held states written by the removed stage auto-collapse, so it is ignored
// and everyone starts expanded; from now on only the person's own Hide / Show choice is saved.
const savedShell = (() => { try { localStorage.removeItem('bam-shell'); return JSON.parse(localStorage.getItem('bam-shell-v2') ?? 'null') as Ui['shell'] | null } catch { return null } })()
let state: Ui = {
  // v3: light is the default visual target; a saved choice (dark or light) still wins.
  theme: saved === 'light' || saved === 'dark' ? saved : 'light',
  env: 'FDE', settingsOpen: false,
  // v3: the 3 panes sit inside Results & edits, so the side panes start collapsed (rails) until the user opens them.
  collapsed: { left: savedPanes ? savedPanes.left : true, right: savedPanes ? savedPanes.right : true },
  tracker: { statuses: initialStatuses(), basis: {}, evidence: initialStatuses(), previous: [], openTask: null, selected: null, loaded: false },
  rejected: [],
  archived: [],
  retryNotes: {},
  fdeGoals: '',
  shell: { nav: savedShell?.nav === true, assistant: savedShell?.assistant === true },
  drawer: null,
  usage: { client: 'all', workflow: 'all', range: '30d' },
  notes: [],
}
const subs = new Set<() => void>()

let privateKey: string | null = null
let privateScope = ''
let uploadEpoch = 0

/** Clear private module state before a new project/actor paints; layout preferences remain shared. */
export function setUiPrivateScope(owner: string | null, project: string | null) {
  const scope = JSON.stringify([owner, project])
  if (scope === privateScope) return
  privateScope = scope
  privateKey = owner && project ? browserDraftKey(owner, 'workbench-intake', project) : null
  uploadEpoch++
  const epoch = uploadEpoch
  clearGoalContext()
  const memory = new Map<string, string>()
  currentTrackerStorage = owner && project ? localTrackerStorage({
    getItem: key => sessionStorage.getItem(key), setItem: (key, value) => sessionStorage.setItem(key, value),
  }, browserDraftKey(owner, 'workbench-tracker', project)) : localTrackerStorage({
    getItem: key => memory.get(key) ?? null, setItem: (key, value) => { memory.set(key, value) },
  })
  uppy.cancelAll() // Already-sent requests stay bound to their original API; queued files stop here.
  let fdeGoals = '', notes: Ui['notes'] = []
  try {
    localStorage.removeItem(TRACKER_KEY)
    localStorage.removeItem('bam-fde-goals')
    localStorage.removeItem('bam-improvement-notes')
  } catch { /* Local storage may be blocked independently of session storage. */ }
  try {
    const parsed = privateKey ? JSON.parse(sessionStorage.getItem(privateKey) ?? 'null') as Partial<Ui> | null : null
    if (typeof parsed?.fdeGoals === 'string') fdeGoals = parsed.fdeGoals
    if (Array.isArray(parsed?.notes)) notes = parsed.notes.filter(note => note && typeof note.id === 'string' && typeof note.text === 'string' && typeof note.at === 'string')
  } catch { /* blocked or invalid storage */ }
  setUi({ fdeGoals, notes, rejected: [], archived: [], retryNotes: {}, passage: undefined,
    codeFocus: undefined, fileDetail: undefined, reviewSkill: undefined, armPicker: undefined,
    assistantAsk: undefined, ragSchema: undefined, drawer: null,
    usage: { client: 'all', workflow: 'all', range: '30d' },
    tracker: { statuses: initialStatuses(), basis: {}, evidence: initialStatuses(), previous: [], openTask: null, selected: null, loaded: false } })
  void trackerStorage.load().then(result => {
    if (epoch !== uploadEpoch) return
    setUi(s => ({ tracker: { ...s.tracker, statuses: result.statuses, basis: result.basis, loaded: true, storageError: result.error } }))
  })
}

/** No notification UI (removed 9 Oct 2026): ported repo code still calls toast(); failures are logged, the rest is dropped. */
export function toast(text: string, tone: 'info' | 'success' | 'error' = 'info', _screen?: string, _key?: string) {
  if (tone === 'error') console.error(text)
}

export function setUi(patch: Partial<Ui> | ((s: Ui) => Partial<Ui>)) {
  state = { ...state, ...(typeof patch === 'function' ? patch(state) : patch) }
  try {
    localStorage.setItem('bam-theme', state.theme)
    localStorage.setItem('bam-panes-v3', JSON.stringify(state.collapsed))
    localStorage.setItem('bam-shell-v2', JSON.stringify(state.shell))
    if (privateKey) sessionStorage.setItem(privateKey, JSON.stringify({ fdeGoals: state.fdeGoals, notes: state.notes }))
  } catch { /* storage blocked */ }
  subs.forEach(f => f())
}

export const getUi = () => state

// The third argument is for the server render: the host's ScopeHost renders under Next's SSR, and React refuses a store without it.
export const useUi = <T,>(select: (s: Ui) => T) =>
  useSyncExternalStore(cb => { subs.add(cb); return () => { subs.delete(cb) } }, () => select(state), () => select(state))

const initialTrackerEpoch = uploadEpoch
void trackerStorage.load().then(r => {
  if (initialTrackerEpoch !== uploadEpoch) return
  setUi(s => ({ tracker: { ...s.tracker, statuses: r.statuses, basis: r.basis, loaded: true, storageError: r.error } }))
})

// One Uppy instance for the app's lifetime, so uploads keep running when the modal closes.
export const uppy = new Uppy({
  id: 'bam-intake',
  restrictions: { maxFileSize: MAX_UPLOAD_BYTES, allowedFileTypes: ACCEPTED_TYPES },
})

uppy.addUploader(async fileIDs => {
  const files = fileIDs.map(id => uppy.getFile(id))
  uppy.emit('upload-start', files)
  // ponytail: 3 files at a time so a big batch never floods the server; raise if the backend scales.
  const queue = [...files]
  const epoch = uploadEpoch
  const upload = api.uploadFile
  const worker = async () => { for (let f = queue.shift(); f && epoch === uploadEpoch; f = queue.shift()) await send(f, upload, epoch) }
  await Promise.all([worker(), worker(), worker()])
})

async function send(f: ReturnType<typeof uppy.getFile>, upload: BamApi['uploadFile'], epoch: number) {
    try {
      const batchId = (f.meta as { batchId?: string } | undefined)?.batchId
      // #1217: a file from Choose folder keeps its path in the folder (display only; the server checks it again).
      const path = (f.meta as { relativePath?: string | null } | undefined)?.relativePath || undefined
      const rec = await upload({ name: f.name ?? 'file', size: f.size ?? 0, type: f.type, data: f.data as Blob, batchId, path }, (loaded, total) => {
        if (epoch === uploadEpoch && uppy.getFile(f.id)) uppy.emit('upload-progress', uppy.getFile(f.id), { uploadStarted: Date.now(), bytesUploaded: loaded, bytesTotal: total })
      })
      if (epoch !== uploadEpoch || !uppy.getFile(f.id)) return
      uppy.emit('upload-success', uppy.getFile(f.id), { status: 200, body: rec as never, uploadURL: rec.objectKey })
    } catch (e) {
      if (epoch !== uploadEpoch || !uppy.getFile(f.id)) return
      // A refusal (4xx) keeps its name, so the listener below lists it once as refused, not as an interrupted upload.
      uppy.emit('upload-error', uppy.getFile(f.id), { name: (e as Error).name === 'UploadRefused' ? 'UploadRefused' : 'UploadError', message: (e as Error).message })
    }
}

/** Browse/drop in 1.1: add files to the shared Uppy instance (type/size restrictions apply) and upload right away. */
export function uploadFiles(list: FileList | File[], batchId?: string) {
  if (addFilesLocked()) return // the last guard: nothing uploads before the goal is approved
  const done = uppy.getFiles().filter(f => f.progress.uploadComplete).map(f => f.id)
  if (done.length) uppy.removeFiles(done)
  uppy.setOptions({ restrictions: { maxNumberOfFiles: null } })
  let added = 0
  for (const f of list) {
    try {
      uppy.addFile({
        name: f.name,
        type: f.type,
        data: f,
        source: 'intake',
        // #1217: the folder path also tells same-name, same-size files of different folders apart (Uppy's file id).
        meta: { batchId: (f as { batchId?: string }).batchId || batchId, ...(f.webkitRelativePath ? { relativePath: f.webkitRelativePath } : {}) },
      })
      added++
    } catch { /* restriction-failed already reported */ }
  }
  if (added) void uppy.upload()
}

const reject = (name: string, reason: string) => setUi(s => ({ rejected: [...s.rejected, { name, reason, at: new Date().toISOString() }] }))
/** Archive a discarded file (5 Nov 2026): the row leaves the list, its name and reason stay visible under Archive. File data is never deleted. */
export const archive = (name: string, reason: string) => setUi(s => ({ archived: [...s.archived, { name, reason, at: new Date().toISOString() }] }))
// Refused and failed files are listed in 1.1/1.2/1.4 (no notices, removed 9 Oct 2026).
uppy.on('restriction-failed', (file, err) => reject(file?.name ?? 'File', err.message))
uppy.on('upload-error', (file, err) => {
  if (!file) return
  reject(file.name ?? 'File', err?.message ?? 'Upload failed')
  // The server refused the file (e.g. the project already has 20 files): retrying gets the same answer, so it leaves the
  // uploader and only the refused row stays (one card, with the server's reason; BUG-07).
  if (err?.name === 'UploadRefused') uppy.removeFile(file.id)
})
