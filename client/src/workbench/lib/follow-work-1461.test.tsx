// #1461: when a step's backend work finishes and the pipeline moves on, the workbench follows it to the next step,
// but only for the person watching the finished work, only forward, and never on the first snapshot.
import { renderHook } from '@testing-library/react'
import { afterEach, describe, expect, it } from 'vitest'
import type { WorkflowSummary } from '@/contracts'
import { workScreenOf } from '../http/snapshot'
import { SCREEN_ROUTES } from '../tracker/trackerConfig'
import { followTo, useFollowWork } from './route'

const wf = (state: WorkflowSummary['state']) => ({ state }) as WorkflowSummary
const hash = () => location.hash.replace(/^#/, '')
const open = (id: string) => history.replaceState(null, '', `#${SCREEN_ROUTES[id]!.path}`)

afterEach(() => history.replaceState(null, '', '#/'))

function follow(screen: string, works: (string | undefined)[]) {
  open(screen)
  const r = renderHook(({ work }) => useFollowWork(true, work, screen), { initialProps: { work: works[0] } })
  for (const work of works.slice(1)) r.rerender({ work })
}

describe('#1461 follow the work', () => {
  it('t01: on Index, the knowledge build finishing and the SOW starting opens Scope', () => {
    follow('2.1', [workScreenOf('KNOWLEDGE_BUILDING', undefined), workScreenOf('SOW_GENERATING', undefined)])
    expect(hash()).toBe(SCREEN_ROUTES['3.1']!.path)
  })

  it('t01b: Context readiness also watches the knowledge build', () => {
    follow('2.4', ['2.1', '3.1'])
    expect(hash()).toBe(SCREEN_ROUTES['3.1']!.path)
  })

  it('t02: on Scope, the SOW approved and the Workflow being made opens Grid', () => {
    follow('3.1', [workScreenOf('SOW_REVIEW', undefined), workScreenOf('SOW_APPROVED', undefined)])
    expect(hash()).toBe(SCREEN_ROUTES['3.2']!.path)
  })

  it('t02b: Grid to Template when the build starts, Translate to Validation when certification starts', () => {
    follow('3.2', [workScreenOf('WORKFLOW_CREATED', wf('ISATVON_REVIEW')), workScreenOf('WORKFLOW_CREATED', wf('BUILDING'))])
    expect(hash()).toBe(SCREEN_ROUTES['4.2']!.path)
    follow('4.3', ['4.2', workScreenOf('WORKFLOW_CREATED', wf('CERTIFYING'))])
    expect(hash()).toBe(SCREEN_ROUTES['4.9']!.path)
  })

  it('t03: a person on another screen stays where they are', () => {
    follow('1.1', ['2.1', '3.1'])
    expect(hash()).toBe(SCREEN_ROUTES['1.1']!.path)
  })

  it('t04: the first snapshot never moves the view (reload, deep link)', () => {
    follow('2.1', ['3.1'])
    expect(hash()).toBe(SCREEN_ROUTES['2.1']!.path)
  })

  it('t04b: never backward, never from ingestion, never into a failure', () => {
    expect(followTo('3.1', '2.1', '3.1')).toBeUndefined() // a knowledge rebuild from Scope
    expect(followTo(undefined, '2.1', '1.9')).toBeUndefined() // Parse keeps its own move to Review
    expect(followTo('2.1', undefined, '2.1')).toBeUndefined() // the knowledge build failed
    expect(followTo('3.1', '3.1', '3.1')).toBeUndefined()
  })

  it('t05: workScreenOf maps each pipeline and Workflow state to its screen', () => {
    expect(workScreenOf('IDLE', undefined)).toBeUndefined()
    expect(workScreenOf('INGESTING', undefined)).toBeUndefined()
    expect(workScreenOf('KNOWLEDGE_FAILED', undefined)).toBeUndefined()
    expect(workScreenOf('KNOWLEDGE_BUILDING', undefined)).toBe('2.1')
    expect(workScreenOf('SOW_GENERATION_FAILED', undefined)).toBe('3.1')
    expect(workScreenOf('WORKFLOW_CREATED', wf('EXTRACTION_FAILED'))).toBe('3.2')
    expect(workScreenOf('WORKFLOW_CREATED', wf('FROZEN'))).toBe('4.9')
    expect(workScreenOf('WORKFLOW_CREATED', wf('CANCELLED'))).toBeUndefined()
  })
})
