// #1197 (BUG-06): what a zip will add to the project, worked out in the browser before it is uploaded. The server takes at
// most 20 members from one archive and stops at the project's 20 files (the zip itself is one of them); the rest are
// left out. The FDE is told that before the upload, not after. The server still decides: this only predicts it.
import { ACCEPTED_TYPES, MAX_BATCH_FILES, MAX_UPLOAD_BYTES } from './types'

/** Members the server takes from one archive (sbam_contracts.documents.MAX_ARCHIVE_MEMBERS). */
export const MAX_ARCHIVE_MEMBERS = MAX_BATCH_FILES

export interface ZipMember { path: string; size: number }

const EOCD = 0x06054b50, ENTRY = 0x02014b50
const TAIL = 22 + 0xffff // the end record and the longest zip comment

/** A member as the central directory records it: what `unzip` needs to read it back. */
export interface ZipEntry extends ZipMember { method: number; flags: number; packed: number; local: number }

/** The file members of a zip (folders skipped), in the order the server reads them (the central directory), or null
 *  when the file is not a zip this reader can list (damaged, zip64): then nothing is predicted. Reads only the end of
 *  the file and the central directory, never the members. */
export async function zipEntries(file: Blob): Promise<ZipEntry[] | null> {
  try {
    const tailStart = Math.max(0, file.size - TAIL)
    const tail = new DataView(await file.slice(tailStart).arrayBuffer())
    let end = -1
    for (let i = tail.byteLength - 22; i >= 0; i--) if (tail.getUint32(i, true) === EOCD) { end = i; break }
    if (end < 0) return null
    const count = tail.getUint16(end + 10, true), size = tail.getUint32(end + 12, true), offset = tail.getUint32(end + 16, true)
    if (count === 0xffff || size === 0xffffffff || offset === 0xffffffff || offset + size > file.size) return null // zip64
    const dir = new DataView(await file.slice(offset, offset + size).arrayBuffer())
    const utf8 = new TextDecoder()
    const out: ZipEntry[] = []
    for (let p = 0, n = 0; n < count; n++) {
      if (p + 46 > dir.byteLength || dir.getUint32(p, true) !== ENTRY) return null
      const nameLen = dir.getUint16(p + 28, true), extra = dir.getUint16(p + 30, true), comment = dir.getUint16(p + 32, true)
      const path = utf8.decode(new Uint8Array(dir.buffer, dir.byteOffset + p + 46, nameLen))
      if (!path.endsWith('/')) out.push({
        path, size: dir.getUint32(p + 24, true),
        flags: dir.getUint16(p + 8, true), method: dir.getUint16(p + 10, true), packed: dir.getUint32(p + 20, true), local: dir.getUint32(p + 42, true),
      })
      p += 46 + nameLen + extra + comment
    }
    return out
  } catch {
    return null
  }
}

/** The file members of a zip, path and size only (see `zipEntries`). */
export async function zipMembers(file: Blob): Promise<ZipMember[] | null> {
  const entries = await zipEntries(file)
  return entries && entries.map(({ path, size }) => ({ path, size }))
}

// #1214: the browser unzips the members the FDE chose, so they upload as files of their own. Stored and deflated members
// (what every common zip tool writes) are read with the browser's own DecompressionStream: no zip library is added.
const LOCAL = 0x04034b50, STORED = 0, DEFLATED = 8

/** Whether the browser can unzip this member: stored or deflated, and not encrypted. */
export const canUnzip = (e: ZipEntry) => (e.flags & 1) === 0 && (e.method === STORED || e.method === DEFLATED)

/** The name a member uploads under: its file name, or its folders joined with `_` when another chosen member has the
 *  same file name (the server takes plain file names, no folders). */
export function memberNames(paths: string[]): string[] {
  const base = (p: string) => p.slice(Math.max(p.lastIndexOf('/'), p.lastIndexOf('\\')) + 1)
  const key = (p: string) => base(p).toLowerCase()
  const seen = new Map<string, number>()
  for (const p of paths) seen.set(key(p), (seen.get(key(p)) ?? 0) + 1)
  return paths.map(p => ((seen.get(key(p)) ?? 0) > 1 ? p.replace(/[\\/]+/g, '_') : base(p)))
}

/** Unzips the members at `paths` (in that order) as files to upload one by one. Throws when one cannot be read. */
export async function unzip(file: Blob, paths: string[]): Promise<File[]> {
  const entries = await zipEntries(file)
  if (!entries) throw new Error('the zip cannot be read')
  const byPath = new Map(entries.map(e => [e.path, e]))
  const names = memberNames(paths)
  return Promise.all(paths.map(async (path, i) => {
    const e = byPath.get(path)
    if (!e || !canUnzip(e)) throw new Error(`${path} cannot be unzipped here`)
    const head = new DataView(await file.slice(e.local, e.local + 30).arrayBuffer())
    if (head.byteLength < 30 || head.getUint32(0, true) !== LOCAL) throw new Error(`${path} is damaged`)
    const start = e.local + 30 + head.getUint16(26, true) + head.getUint16(28, true)
    const packed = await file.slice(start, start + e.packed).arrayBuffer()
    // Plain bytes, not a Blob: a Blob from `Response.blob()` can belong to another realm than `File` (Node's
    // own Blob under jsdom), and `new File([blob])` then stores the text "[object Blob]".
    const data = e.method === STORED ? packed
      : await new Response(new Response(packed).body!.pipeThrough(new DecompressionStream('deflate-raw'))).arrayBuffer()
    if (data.byteLength !== e.size) throw new Error(`${path} is damaged`)
    return new File([data], names[i]!, { lastModified: Date.now() })
  }))
}

const ARCHIVES = new Set(['.zip', '.gz', '.tar', '.tgz', '.7z', '.rar', '.bz2', '.xz'])
const TYPES = new Set(ACCEPTED_TYPES.filter(t => !ARCHIVES.has(t)))
const extOf = (path: string) => { const name = path.slice(path.lastIndexOf('/') + 1).toLowerCase(); const i = name.lastIndexOf('.'); return i > 0 ? name.slice(i) : '' }

/** A member the server takes: a supported type, at most 15 MB. */
const takes = (m: ZipMember) => TYPES.has(extOf(m.path)) && m.size <= MAX_UPLOAD_BYTES

export interface ZipPlan {
  name: string
  /** File members in the zip. */
  members: number
  /** Members the server would take, and the ones it would leave out for the limits (by path, in order). */
  taken: number
  left: string[]
  /** Free slots in the project for this zip's members (20 minus the files already there, this zip and the others picked). */
  room: number
}

/** What the server would do with this zip's members: supported, at most 15 MB, the first 20, and no more than `room`. */
export function zipPlan(name: string, members: ZipMember[], room: number): ZipPlan {
  const fits = members.filter(takes)
  const taken = Math.max(0, Math.min(fits.length, MAX_ARCHIVE_MEMBERS, room))
  return { name, members: members.length, taken, left: fits.slice(taken).map(m => m.path), room: Math.max(0, room) }
}

/** The plans for every zip in the selection; `used` = files already in the project (or uploading). Each picked file,
 *  zips included, takes a slot first, then each zip's members fill what is left, in order. Only zips that would lose
 *  members are returned. */
export async function zipPlans(picked: File[], used: number): Promise<ZipPlan[]> {
  let room = MAX_BATCH_FILES - used - picked.length
  const plans: ZipPlan[] = []
  for (const f of picked) {
    if (extOf(f.name) !== '.zip') continue
    const members = await zipMembers(f)
    if (!members) continue
    const plan = zipPlan(f.name, members, room)
    room -= plan.taken
    if (plan.left.length) plans.push(plan)
  }
  return plans
}

/** #1214: an over-full zip the browser can unzip. Its members are offered one by one; the zip itself is not uploaded. */
export interface ZipChoice {
  file: File
  /** File members in the zip. */
  members: number
  /** The members that can be uploaded (supported, not empty, at most 15 MB), in the zip's order. */
  offered: string[]
}

/** What the review dialog offers for the zips in a selection. `plans`: over-full zips the browser cannot unzip (the #1197
 *  warning). `choices`: over-full zips whose members the FDE chooses. `room`: how many members may be chosen in all (20
 *  minus the files already in the project, the other picked files and the members the other zips bring). */
export async function zipChoices(picked: File[], used: number): Promise<{ plans: ZipPlan[]; choices: ZipChoice[]; room: number }> {
  let room = MAX_BATCH_FILES - used - picked.length
  const plans: ZipPlan[] = [], choices: ZipChoice[] = []
  let taken = 0 // members the zips that upload as zips bring
  for (const file of picked) {
    if (extOf(file.name) !== '.zip') continue
    const entries = await zipEntries(file)
    if (!entries) continue
    const plan = zipPlan(file.name, entries, room)
    room -= plan.taken
    const offered = entries.filter(e => takes(e) && e.size > 0)
    if (plan.left.length && offered.every(canUnzip)) choices.push({ file, members: entries.length, offered: offered.map(e => e.path) })
    else {
      taken += plan.taken
      if (plan.left.length) plans.push(plan)
    }
  }
  return { plans, choices, room: Math.max(0, MAX_BATCH_FILES - used - (picked.length - choices.length) - taken) }
}
