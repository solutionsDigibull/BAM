// #1197 (BUG-06): the review dialog's warning for a zip with more files than the project can take. It names what would be
// left out, and Upload stays off until the FDE says to go on without those files: nothing is half-uploaded silently.
import { useEffect, useState } from 'react'
import { MAX_BATCH_FILES } from '../api/types'
import { MAX_ARCHIVE_MEMBERS, zipPlans, type ZipPlan } from '../api/zipMembers'
import { plural } from '../lib/bamUi'
import { Icon } from '../components/ui'

const isZip = (f: File) => /\.zip$/i.test(f.name)

/** The zips in `picked` that would lose members, given `used` files already in the project. `blocked` is true while the
 *  zips are being read and while a zip would lose files that the FDE has not agreed to leave out. */
export function useZipLimit(picked: File[], used: number) {
  const key = `${used}#${picked.filter(isZip).map(f => `${f.name}|${f.size}|${f.lastModified}`).join('/')}`
  const [read, setRead] = useState<{ key: string; plans: ZipPlan[] }>({ key: '', plans: [] })
  const [ack, setAck] = useState('')
  useEffect(() => {
    if (!picked.some(isZip)) return
    let live = true
    void zipPlans(picked, used).then(plans => { if (live) setRead({ key, plans }) })
    return () => { live = false }
  }, [key]) // eslint-disable-line react-hooks/exhaustive-deps -- `key` names the zips and the count
  const zips = picked.some(isZip)
  const plans = zips && read.key === key ? read.plans : []
  const reading = zips && read.key !== key
  const blocked = reading || (plans.length > 0 && ack !== key)
  const notice = plans.length ? <ZipLimitNotice plans={plans} agreed={ack === key} onAgree={on => setAck(on ? key : '')} /> : null
  return { notice, blocked, reading }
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
