// #1197 (BUG-06): the review dialog's warning for a zip with more files than the project can take. It names what would be
// left out, and Upload stays off until the FDE says to go on without those files: nothing is half-uploaded silently.
// #1214: when the browser can unzip it, the FDE chooses the members to upload instead.
import { useEffect, useState } from 'react'
import { MAX_BATCH_FILES } from '../api/types'
import { MAX_ARCHIVE_MEMBERS, unzip, zipChoices, type ZipChoice, type ZipPlan } from '../api/zipMembers'
import { plural } from '../lib/bamUi'
import { Icon } from '../components/ui'

const isZip = (f: File) => /\.zip$/i.test(f.name)
type Chosen = Record<string, string[]> // zip name -> chosen member paths, in the zip's order

/** The zips in `picked` that would lose members, given `used` files already in the project. #1214: the FDE chooses which
 *  members of an over-full zip to upload; `send` unzips them so they upload as files of their own, in the zip's place.
 *  A zip the browser cannot unzip keeps the #1197 warning. `blocked` is true while the zips are being read or unzipped,
 *  while a zip would lose files that the FDE has not agreed to leave out, and while the choice does not fit the room.
 *  `extra` is how many more files are sent than were picked (the chosen members, less the zips they replace). */
export function useZipLimit(picked: File[], used: number) {
  const key = `${used}#${picked.filter(isZip).map(f => `${f.name}|${f.size}|${f.lastModified}`).join('/')}`
  const [read, setRead] = useState<{ key: string; plans: ZipPlan[]; choices: ZipChoice[]; room: number; chosen: Chosen }>({ key: '', plans: [], choices: [], room: 0, chosen: {} })
  const [ack, setAck] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  useEffect(() => {
    if (!picked.some(isZip)) return
    let live = true
    void zipChoices(picked, used).then(({ plans, choices, room }) => {
      if (!live) return
      // The first members that fit the room are preselected, zip after zip.
      let left = room
      const chosen: Chosen = {}
      for (const c of choices) { chosen[c.file.name] = c.offered.slice(0, Math.max(0, left)); left -= chosen[c.file.name]!.length }
      setRead({ key, plans, choices, room, chosen })
      setError('')
    })
    return () => { live = false }
  }, [key]) // eslint-disable-line react-hooks/exhaustive-deps -- `key` names the zips and the count
  const zips = picked.some(isZip)
  const fresh = zips && read.key === key
  const plans = fresh ? read.plans : [], choices = fresh ? read.choices : []
  const reading = zips && !fresh
  const count = choices.reduce((n, c) => n + (read.chosen[c.file.name]?.length ?? 0), 0)
  const empty = choices.filter(c => !read.chosen[c.file.name]?.length).map(c => c.file.name)
  const reason = choices.length && read.room === 0
    ? 'The project has no room for more files. Remove files from the project or from this selection.'
    : count > read.room
    ? `You chose ${plural(count, 'file')}; the project has room for ${read.room}. Untick ${count - read.room} to upload.`
    : empty.length ? `Choose at least one file from ${empty.join(', ')}, or remove it from the selection.` : ''
  const blocked = reading || busy || (plans.length > 0 && ack !== key) || (choices.length > 0 && !!reason)
  const toggle = (zip: string, path: string, on: boolean) => setRead(r => {
    const c = r.choices.find(x => x.file.name === zip)
    if (!c) return r
    const was = new Set(r.chosen[zip] ?? [])
    if (on) was.add(path); else was.delete(path)
    return { ...r, chosen: { ...r.chosen, [zip]: c.offered.filter(p => was.has(p)) } }
  })
  /** Hands `done` the files to upload: each over-full zip the FDE chose from is replaced by its chosen members, unzipped
   *  here. Without such a zip, `done` runs at once with `files`. When a member cannot be unzipped, the reason is shown and
   *  `done` is not called: nothing is uploaded. */
  const send = (files: File[], done: (files: File[]) => void) => {
    if (!choices.length) { done(files); return }
    setBusy(true)
    setError('')
    void (async () => {
      const out: File[] = []
      for (const f of files) {
        const c = choices.find(x => x.file === f)
        if (c) out.push(...await unzip(f, read.chosen[f.name] ?? []))
        else out.push(f)
      }
      return out
    })().then(done, (e: unknown) => {
      setError(`The chosen files could not be unzipped here (${e instanceof Error ? e.message : 'unknown error'}). Upload the zip as it is, or split it.`)
    }).finally(() => setBusy(false))
  }
  const notice = <>
    {choices.length > 0 && <ZipChooser choices={choices} chosen={read.chosen} room={read.room} count={count} reason={reason} error={error} busy={busy} onToggle={toggle} />}
    {plans.length > 0 && <ZipLimitNotice plans={plans} agreed={ack === key} onAgree={on => setAck(on ? key : '')} />}
  </>
  return { notice: choices.length || plans.length ? notice : null, blocked, reading, send, extra: count - choices.length }
}

/** #1214: the over-full zips' members, with a box each. The first ones that fit are ticked; the FDE can swap any. */
export function ZipChooser({ choices, chosen, room, count, reason, error, busy, onToggle }: {
  choices: ZipChoice[]; chosen: Chosen; room: number; count: number; reason: string; error: string; busy: boolean
  onToggle: (zip: string, path: string, on: boolean) => void
}) {
  return (
    <section className="multi-batch-card zip-limit" aria-label="Choose the files to upload from the zip">
      {choices.map(c => {
        const mine = new Set(chosen[c.file.name] ?? []), other = c.members - c.offered.length
        return <fieldset key={c.file.name} className="zip-choose">
          <legend className="sm"><Icon name="alert" size={12} /> <strong>{c.file.name}</strong> has {plural(c.members, 'file')}, more than the project has room for. Choose the ones to upload.</legend>
          {other > 0 && <p className="muted xs">{plural(other, 'file')} in it cannot be added (unsupported type, empty or over 15 MB).</p>}
          <ul className="xs" style={{ listStyle: 'none', paddingLeft: 0, maxHeight: 220, overflowY: 'auto' }}>
            {c.offered.map(path => <li key={path}><label>
              <input type="checkbox" checked={mine.has(path)} disabled={busy} onChange={e => onToggle(c.file.name, path, e.target.checked)} /> {path}
            </label></li>)}
          </ul>
        </fieldset>
      })}
      <p className="sm" role="status"><strong>{count}</strong> of {room} chosen.</p>
      {reason && <p className="sm" role="alert"><Icon name="lock" size={12} /> {reason}</p>}
      {error && <p className="sm" role="alert"><Icon name="alert" size={12} /> {error}</p>}
      <p className="muted xs">A project holds {MAX_BATCH_FILES} files. The chosen files are unzipped here and uploaded one by one, each scanned like any upload; the zip itself is not uploaded, and the others stay out.</p>
    </section>
  )
}

export function ZipLimitNotice({ plans, agreed, onAgree }: { plans: ZipPlan[]; agreed: boolean; onAgree: (on: boolean) => void }) {
  const left = plans.reduce((n, p) => n + p.left.length, 0)
  return (
    <section className="multi-batch-card zip-limit" role="alert" aria-label="Files that will be left out">
      {plans.map(p => <div key={p.name}>
        <p className="sm"><Icon name="alert" size={12} /> <strong>{p.name}</strong> has {plural(p.members, 'file')}.{' '}
          {p.taken ? <>Only <strong>{p.taken}</strong> {p.taken === 1 ? 'is' : 'are'} added; <strong>{plural(p.left.length, 'file')}</strong> will be left out.</>
            : <>The project has no room for them: <strong>{plural(p.left.length, 'file')}</strong> will be left out.</>}</p>
        <details>
          <summary className="xs">Files left out ({p.left.length})</summary>
          <ul className="xs">{p.left.map(path => <li key={path}>{path}</li>)}</ul>
        </details>
      </div>)}
      <p className="muted xs">A project holds {MAX_BATCH_FILES} files (the zip counts as one) and takes at most {MAX_ARCHIVE_MEMBERS} files from one zip. To keep the others, remove files from the zip or split it, then upload again.</p>
      <label className="sm"><input type="checkbox" checked={agreed} onChange={e => onAgree(e.target.checked)} /> Upload anyway and leave {plural(left, 'file')} out</label>
    </section>
  )
}
