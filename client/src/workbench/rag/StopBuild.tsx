// Stop a running knowledge build (#1199). Asks first; the backend then ends the version FAILED within about 30-40 s,
// so the button reads "Stopping…" until it does. A build that already finished (409) is not an error: the next poll
// shows how it ended.
import { useState } from 'react'
import { Banner, Confirm } from '../components/ui'
import { ragPipeline, useRag } from './ragPipeline'

export function StopBuild() {
  const stopping = useRag(s => !!s.stopping)
  const can = useRag(() => ragPipeline.canStop())
  const [open, setOpen] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string>()
  if (!can) return null
  const close = () => { setOpen(false); setBusy(false); setError(undefined) }
  const confirm = async () => {
    if (busy) return
    setBusy(true)
    setError(undefined)
    try {
      await ragPipeline.stop()
      close()
    } catch (e) {
      setError(e instanceof Error ? e.message : 'The request failed.')
      setBusy(false)
    }
  }
  return (
    <>
      {/* aria-disabled, not disabled: focus stays on the button when the dialog closes */}
      <button type="button" className="btn btn-outline sm" aria-label={stopping ? 'Stopping the knowledge build' : 'Stop the knowledge build'}
        aria-disabled={stopping || undefined} onClick={() => { if (!stopping) setOpen(true) }}>
        {stopping ? 'Stopping…' : 'Stop'}
      </button>
      <Confirm open={open} title="Stop this knowledge build? You can rebuild afterwards." confirmLabel={busy ? 'Stopping…' : 'Stop build'}
        consequences={['The running build ends and this version is marked failed.', 'The previous knowledge version stays usable.', 'You can rebuild afterwards.']}
        onConfirm={() => void confirm()} onClose={close}>
        {error && <Banner tone="err" icon="alert">{error}</Banner>}
      </Confirm>
    </>
  )
}
