// #1197 (BUG-06): what a zip will add to the project, worked out in the browser before it is uploaded. The server takes at
// most 20 members from one archive and stops at the project's 20 files (the zip itself is one of them); the rest are
// left out. The FDE is told that before the upload, not after. The server still decides: this only predicts it.
import { ACCEPTED_TYPES, MAX_BATCH_FILES, MAX_UPLOAD_BYTES } from './types'

/** Members the server takes from one archive (sbam_contracts.documents.MAX_ARCHIVE_MEMBERS). */
export const MAX_ARCHIVE_MEMBERS = MAX_BATCH_FILES

export interface ZipMember { path: string; size: number }

const EOCD = 0x06054b50, ENTRY = 0x02014b50
const TAIL = 22 + 0xffff // the end record and the longest zip comment

/** The file members of a zip (folders skipped), in the order the server reads them (the central directory), or null
 *  when the file is not a zip this reader can list (damaged, zip64): then nothing is predicted. Reads only the end of
 *  the file and the central directory, never the members. */
export async function zipMembers(file: Blob): Promise<ZipMember[] | null> {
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
    const out: ZipMember[] = []
    for (let p = 0, n = 0; n < count; n++) {
      if (p + 46 > dir.byteLength || dir.getUint32(p, true) !== ENTRY) return null
      const nameLen = dir.getUint16(p + 28, true), extra = dir.getUint16(p + 30, true), comment = dir.getUint16(p + 32, true)
      const path = utf8.decode(new Uint8Array(dir.buffer, dir.byteOffset + p + 46, nameLen))
      if (!path.endsWith('/')) out.push({ path, size: dir.getUint32(p + 24, true) })
      p += 46 + nameLen + extra + comment
    }
    return out
  } catch {
    return null
  }
}

const ARCHIVES = new Set(['.zip', '.gz', '.tar', '.tgz', '.7z', '.rar', '.bz2', '.xz'])
const TYPES = new Set(ACCEPTED_TYPES.filter(t => !ARCHIVES.has(t)))
const extOf = (path: string) => { const name = path.slice(path.lastIndexOf('/') + 1).toLowerCase(); const i = name.lastIndexOf('.'); return i > 0 ? name.slice(i) : '' }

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
  const fits = members.filter(m => TYPES.has(extOf(m.path)) && m.size <= MAX_UPLOAD_BYTES)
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
