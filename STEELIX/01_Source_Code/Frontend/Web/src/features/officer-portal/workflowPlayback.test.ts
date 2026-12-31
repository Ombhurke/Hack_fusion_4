import { describe, expect, it } from 'vitest'
import { WORKFLOW_STATIONS, type StationId } from './agenticEventMapper'
import { event } from './operations/testData'
import { createPlayback, followLiveCase } from './workflowPlayback'

const ids = WORKFLOW_STATIONS.map((s) => s.id)
const only = (...done: number[]) => (id: StationId) => done.includes(ids.indexOf(id) + 1)

describe('workflow playback', () => {
  it('completes recorded stages one after another, joined by their route', () => {
    const play = createPlayback()
    const finished: StationId[] = []
    for (let i = 0; i < 200; i += 1) {
      finished.push(...play.step('g1', only(1, 2, 3), 0.05))
      const [a, b] = [play.stage(ids[0]), play.stage(ids[1])]
      if (b.fill > 0) expect([a.fill, a.route]).toEqual([1, 1])
    }
    expect(finished).toEqual(ids.slice(0, 3))
    expect(play.stage(ids[2])).toEqual({ fill: 1, route: 1 })
    expect(play.stage(ids[3])).toEqual({ fill: 0, route: 0 })
  })
  it('never fills a stage that the backend has not completed, and does not wait for one', () => {
    const play = createPlayback()
    for (let i = 0; i < 100; i += 1) play.step('g1', only(1, 4), 0.05)
    expect(ids.map((id) => play.stage(id).fill)).toEqual([1, 0, 0, 1, 0, 0, 0, 0, 0])
  })
  it('empties a stage that is no longer complete and starts again for another case', () => {
    const play = createPlayback()
    play.step('g1', only(1), Infinity)
    play.step('g1', only(), 0.05)
    expect(play.stage(ids[0]).fill).toBe(0)
    play.step('g1', only(1), Infinity)
    play.step('g2', only(1), 0.05)
    expect(play.stage(ids[0]).fill).toBeLessThan(0.5)
  })
  it('shows everything at once when time is infinite, for reduced motion', () => {
    const play = createPlayback()
    play.step('g1', () => true, Infinity)
    expect(ids.every((id) => play.stage(id).fill === 1)).toBe(true)
  })
})

describe('following live activity', () => {
  const at = (grievance_id: string, second: number, event_type = 'agent.execution.completed') =>
    event({ grievance_id, event_type, source_group: 'group3_agent', occurred_at: new Date(Date.UTC(2026, 11, 1, 0, 0, second)).toISOString() })
  it('stays with a busy case and moves on when it goes quiet', () => {
    expect(followLiveCase([at('a', 0), at('b', 5), at('a', 10)], ['a', 'b'])).toBe('a')
    expect(followLiveCase([at('a', 0), at('b', 5), at('b', 60)], ['a', 'b'])).toBe('b')
  })
  it('ignores events outside the workflow and cases that are not shown', () => {
    expect(followLiveCase([at('a', 0), at('b', 90, 'agent.note')], ['a', 'b'])).toBe('a')
    expect(followLiveCase([at('hidden', 0)], ['a'])).toBeNull()
    expect(followLiveCase([], ['a'])).toBeNull()
  })
})
