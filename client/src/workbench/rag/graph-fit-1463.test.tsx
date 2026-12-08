// #1463: the Index knowledge graph was cramped (41 type chips over a ~220px canvas), clipped (one ring of radius
// nodes x 14) and could not be panned. A compact layout, free pan and zoom, and a short chip row fix it.
import { fireEvent, render, screen } from '@testing-library/react'
import { beforeAll, describe, expect, it } from 'vitest'
import { RAG_ROUTES } from '../lib/route'
import { setRagState, type KnowledgeGraph } from './ragPipeline'
import { CHIPS_SHOWN, RagScreen, ZOOM_LIMITS, chipClass, layout, zoomAround } from './RagScreens'

// 362 nodes over 41 types, as in the reported project.
function bigGraph(): KnowledgeGraph {
  const types = Array.from({ length: 41 }, (_, i) => (i === 5 ? 'database table' : `type ${i}`))
  const nodes = Array.from({ length: 362 }, (_, i) => ({ id: `n${i}`, label: `Entity ${i}`, type: types[i % 41]!, degree: 1 }))
  const edges = nodes.slice(1).map(n => ({ source: 'n0', target: n.id, label: 'mentions' }))
  return { nodes, edges }
}

beforeAll(() => {
  // jsdom has no ResizeObserver; with no measured size the canvas stays empty and only the chips render.
  globalThis.ResizeObserver ??= class { observe() {} unobserve() {} disconnect() {} } as unknown as typeof ResizeObserver
})

describe('#1463 the knowledge graph fits and can be explored', () => {
  it('t01: 362 nodes lay out compactly, with no two nodes overlapping', () => {
    const { all } = layout(bigGraph())
    const xs = all.map(n => n.x), ys = all.map(n => n.y)
    const across = Math.max(Math.max(...xs) - Math.min(...xs), Math.max(...ys) - Math.min(...ys))
    expect(across).toBeLessThan(2200) // one ring was 361 x 14 x 2 ≈ 10,100px across
    for (let i = 0; i < all.length; i++)
      for (let j = i + 1; j < all.length; j++)
        expect(Math.hypot(all[i]!.x - all[j]!.x, all[i]!.y - all[j]!.y)).toBeGreaterThanOrEqual(all[i]!.r + all[j]!.r)
  })

  it('t02: the chips show the largest types plus "+N more", which toggles all of them', () => {
    setRagState({ loaded: true, runId: 'kv1', version: 1, status: 'READY', graphData: bigGraph(), counts: { documents: 1, entities: 362, relations: 361, chunks: 9 } })
    render(<RagScreen path={RAG_ROUTES.graph} />)
    const group = screen.getByRole('group', { name: 'Filter by entity type' })
    expect(group.querySelectorAll('[aria-pressed]')).toHaveLength(CHIPS_SHOWN)
    fireEvent.click(screen.getByRole('button', { name: `+${41 - CHIPS_SHOWN} more` }))
    expect(group.querySelectorAll('[aria-pressed]')).toHaveLength(41)
    fireEvent.click(screen.getByRole('button', { name: 'Show fewer' }))
    expect(group.querySelectorAll('[aria-pressed]')).toHaveLength(CHIPS_SHOWN)
  })

  it('t03: a type with a space gives one hyphenated class, never the global `table` class', () => {
    expect(chipClass('database table')).toBe('c-database-table')
    expect(chipClass('Table')).toBe('c-Table')
    expect(chipClass('settings tab').split(' ')).toHaveLength(1)
  })

  it('t04: zoom scales around the canvas centre and stays within the limits', () => {
    const v = { x: 100, y: 50, zoom: 0.2 }
    const z = zoomAround(v, 2, 800, 400)
    expect(z.zoom).toBeCloseTo(0.4)
    // The graph point under the canvas centre stays under it.
    expect((400 - z.x) / z.zoom).toBeCloseTo((400 - v.x) / v.zoom)
    expect((200 - z.y) / z.zoom).toBeCloseTo((200 - v.y) / v.zoom)
    expect(zoomAround(v, 1000, 800, 400).zoom).toBe(ZOOM_LIMITS.max)
    expect(zoomAround(v, 0.0001, 800, 400).zoom).toBe(ZOOM_LIMITS.min)
  })
})
