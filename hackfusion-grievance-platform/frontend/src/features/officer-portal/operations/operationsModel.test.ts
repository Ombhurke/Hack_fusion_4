import { describe, expect, it } from 'vitest'
import {
  ANCHORS, clusterPoints, confirmedIncident, createAnimationGate, crewOnSite, currentStage, filterCases, infraFor, NO_FILTERS, operationalState, placeCases, visualFor,
} from './cityModel'
import { REPLAY_OFF, replayReducer } from './replayClock'
import { cityCase, contractor, event } from './testData'
import { backoffMs, feedStatus, mergeEvents } from './useOperationsFeed'

describe('live feed', () => {
  it('drops redelivered events and keeps time order when they arrive late', () => {
    const [a, b, c] = [event(), event(), event()]
    const first = mergeEvents([], [c, a])
    const second = mergeEvents(first.events, [b, c])
    expect(second.events.map((e) => e.event_id)).toEqual([a, b, c].map((e) => e.event_id))
    expect(second.added).toEqual([b])
  })
  it('keeps only the newest events', () => {
    const all = Array.from({ length: 6 }, () => event())
    expect(mergeEvents([], all, 4).events).toEqual(all.slice(2))
  })
  it('never reports live without a recent confirmed sync', () => {
    expect(feedStatus(null, 0, 0)).toBe('delayed')
    expect(feedStatus(null, 1, 0)).toBe('unavailable')
    expect(feedStatus(1000, 0, 2000)).toBe('live')
    expect(feedStatus(1000, 1, 2000)).toBe('delayed')
    expect(feedStatus(0, 0, 100_000)).toBe('stale')
    expect(feedStatus(0, 4, 130_000)).toBe('failed')
  })
  it('backs off up to two minutes', () => {
    expect([0, 1, 2, 9].map(backoffMs)).toEqual([10_000, 20_000, 40_000, 120_000])
  })
})

describe('replay', () => {
  it('starts, steps within bounds and pauses on a manual move', () => {
    let s = replayReducer(REPLAY_OFF, { type: 'start', count: 3 })
    expect(s).toMatchObject({ active: true, playing: true, index: 0 })
    s = replayReducer(s, { type: 'step', by: 1, count: 3 })
    expect(s).toMatchObject({ playing: false, index: 1 })
    expect(replayReducer(s, { type: 'step', by: 9, count: 3 }).index).toBe(2)
    expect(replayReducer(s, { type: 'seek', index: -4, count: 3 }).index).toBe(0)
  })
  it('restarts from the first event when played at the end, and does nothing without history', () => {
    expect(replayReducer({ ...REPLAY_OFF, active: true, index: 2 }, { type: 'toggle', count: 3 })).toMatchObject({ playing: true, index: 0 })
    expect(replayReducer(REPLAY_OFF, { type: 'start', count: 0 })).toEqual(REPLAY_OFF)
  })
})

describe('city placement', () => {
  it.each([
    ['Water Supply', 'water'], ['Water leakage', 'water'], ['Drainage and Flooding', 'drainage'], ['Roads and Infrastructure', 'road'],
    ['Street Lighting and Electricity', 'streetlight'], ['Sanitation and Waste', 'sanitation'], ['Animal Husbandry', 'animal'],
    ['Municipal Civic Services', 'environment'], ['Education', 'facility'],
  ])('maps %s to %s', (category, kind) => expect(infraFor(category)).toBe(kind))

  it('puts one area in one district, on matching infrastructure, without stacking', () => {
    const cases = Array.from({ length: 12 }, (_, i) => cityCase({ grievance_id: `g${i}` }))
    const { placed, districts } = placeCases(cases)
    expect(districts).toHaveLength(1)
    expect(new Set(placed.map((p) => `${p.x}:${p.z}`)).size).toBe(12)
    expect(placed.every((p) => ANCHORS.water.includes(p.anchor))).toBe(true)
    expect(placeCases([...cases].reverse()).placed).toEqual(placed)
  })
  it('never guesses a place for a case without a location', () => {
    const { placed, districts } = placeCases([cityCase({ location_basis: 'unavailable', area_label: null })])
    expect(districts).toHaveLength(0)
    expect(placed[0].hasArea).toBe(false)
    expect(placed[0].anchor.id).toMatch(/^INTAKE/)
  })
  it('clusters near markers but keeps the selected one apart', () => {
    const points = [{ id: 'a', x: 0, y: 0 }, { id: 'b', x: 5, y: 0 }, { id: 'c', x: 200, y: 0 }]
    expect(clusterPoints(points, 40).map((c) => c.ids)).toEqual([['a', 'b'], ['c']])
    expect(clusterPoints(points, 40, 'a').map((c) => c.ids)).toEqual([['a'], ['b'], ['c']])
    expect(clusterPoints(points, 40, 'b').map((c) => c.ids)).toEqual([['a'], ['b'], ['c']])
  })
})

describe('filters and state', () => {
  const now = Date.parse('2026-12-10T00:00:00Z')
  it('ranks a missed deadline above the work status', () => {
    expect(operationalState(cityCase({ contractor: contractor() }), now)).toBe('working')
    expect(operationalState(cityCase({ contractor: contractor({ resolution_deadline: '2026-12-09T00:00:00Z' }) }), now)).toBe('delayed')
    expect(operationalState(cityCase({ status: 'CLOSED', sla_due_at: '2026-12-01T00:00:00Z' }), now)).toBe('closed')
  })
  it('combines filters and includes the whole last day', () => {
    const cases = [cityCase({ created_at: new Date(2026, 11, 5, 23, 30).toISOString() }), cityCase({ grievance_id: 'g2', priority: 'LOW' })]
    expect(filterCases(cases, { ...NO_FILTERS, from: '2026-12-05', to: '2026-12-05' }, now)).toEqual([cases[0]])
    expect(filterCases(cases, { ...NO_FILTERS, priority: 'LOW', department: 'other' }, now)).toEqual([])
  })
  it('reports no stage when no event belongs to one', () => {
    expect(currentStage([event()])).toBeNull()
    expect(currentStage([event({ event_type: 'agent.execution.completed', source_group: 'group3_agent', category: 'ai_execution' })])).toBe('ai_understanding')
  })
})

describe('event animation', () => {
  const started = { event_type: 'contractor.assignment.updated', source_group: 'group4_work_order', category: 'contractor', status: 'IN_PROGRESS' } as const
  it('animates recorded types only', () => {
    expect(visualFor(event())?.label).toBe('Grievance received')
    expect(visualFor(event(started))?.label).toBe('Work started')
    expect(visualFor(event({ event_type: 'something.unknown' }))).toBeNull()
  })
  it('does not show an accepted message as delivered', () => {
    const message = (delivery_status: string) => visualFor(event({ event_type: 'ASSIGNMENT_DISPATCH', category: 'communication', delivery_status, payload: { audience: 'CONTRACTOR' } }))?.label
    expect(message('SENT')).toBe('Contractor message not confirmed')
    expect(message('UNKNOWN')).toBe('Contractor message not confirmed')
    expect(message('DELIVERED')).toBe('Contractor message delivered')
    expect(message('PROVIDER_NOT_CONFIGURED')).toBe('Message failed')
  })
  it('plays each event once, also when two sources record the same step', () => {
    const gate = createAnimationGate()
    const one = event(started)
    const twin = event({ ...started, event_type: 'work_order.status_changed', category: 'work_order', occurred_at: one.occurred_at })
    expect(gate([one, twin])).toEqual([one])
    expect(gate([one, twin])).toEqual([])
    expect(gate([event({ ...started, occurred_at: '2026-12-03T00:00:00Z' })])).toHaveLength(1)
  })
  it('shows a crew in replay only after work started', () => {
    expect(crewOnSite([event()])).toBe(false)
    expect(crewOnSite([event(started)])).toBe(true)
  })
})

describe('taluka and confirmed incidents', () => {
  it('filters by taluka and leaves out a case that has none', () => {
    const cases = [cityCase({ taluka: 'North' }), cityCase({ grievance_id: 'g2', taluka: 'South' }), cityCase({ grievance_id: 'g3' })]
    expect(filterCases(cases, { ...NO_FILTERS, taluka: 'North' }).map((c) => c.grievance_id)).toEqual(['g1'])
  })
  it('calls cases one incident only when a person linked every one of them', () => {
    const a = cityCase({ shared_incident_id: 'inc' })
    const b = cityCase({ grievance_id: 'g2', shared_incident_id: 'inc' })
    expect(confirmedIncident([a, b])).toBe('inc')
    expect(confirmedIncident([a, b, cityCase({ grievance_id: 'g3' })])).toBeNull()
    expect(confirmedIncident([cityCase(), cityCase({ grievance_id: 'g2' })])).toBeNull()
    expect(confirmedIncident([a])).toBeNull()
  })
})
