// A running knowledge step in words: still working, and for how long. The backend reports no counts until the build
// finishes, so this is the only honest progress there is (#1187).
import { fmtTime } from '../components/ui'
import { useElapsed } from './ragPipeline'

export function StillWorking({ since }: { since?: string }) {
  const elapsed = useElapsed(since)
  return (
    <span title={since ? `Started ${fmtTime(since)}` : undefined}>
      Still working{elapsed && ` · ${elapsed} elapsed`}
    </span>
  )
}

/** Shown under a running build: why the counts stay empty until the end. */
export const COUNTS_AT_END = 'Chunks and entities are counted when the build finishes. Large document sets can take several minutes.'
