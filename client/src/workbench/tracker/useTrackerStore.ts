import { useMemo } from 'react'
import { effectiveStatuses } from './trackerConfig'
import { setUi, useUi, type TrackerState } from '../lib/store'

/** What every tracker view shows and counts (one rule: effectiveStatuses). */
export const useStatuses = () => {
  const t = useUi(s => s.tracker)
  return useMemo(() => effectiveStatuses(t.evidence, t.statuses, t.basis), [t.evidence, t.statuses, t.basis])
}

export const setTracker = (patch: Partial<TrackerState>) => setUi(s => ({ tracker: { ...s.tracker, ...patch } }))
