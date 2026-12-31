import { describe, expect, it } from 'vitest'
import { buildingTiles } from './cityBuildings'
import { alongRoad, insideRing, MAPS } from './cityMap'
import {
  confirmedIncident, createAnimationGate, crewOnSite, currentStage, filterCases, infraFor, mapOf, nearbyCases, NO_FILTERS, operationalState,
  placeCases, placeDepartments, shortArea, standApart, visualFor,
} from './cityModel'
import { REPLAY_OFF, replayReducer } from './replayClock'
import { surroundings } from './surroundings'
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

  const at = (latitude: number, longitude: number, accuracy_metres: number | null = 10) => ({ position: { latitude, longitude, accuracy_metres } })
  const [hazur, sggs, nanded] = MAPS
  it('puts a confirmed point on the map that holds it, and nowhere else', () => {
    const shrine = cityCase({ ...at(19.15238, 77.31896), area_label: 'Hazur Sahib, Nanded, Maharashtra' })
    const campus = cityCase({ grievance_id: 'g2', ...at(19.11157, 77.29307) })
    const mumbai = cityCase({ grievance_id: 'g3', ...at(19.076, 72.8777) })
    const police = cityCase({ grievance_id: 'g4', ...at(19.154569, 77.3090285) })
    expect([shrine, campus, mumbai, police].map((c) => mapOf(c))).toEqual([hazur, sggs, null, nanded])
    expect(placeCases([shrine, campus, mumbai], hazur).placed.map((p) => p.record.grievance_id)).toEqual(['g1'])
    expect(placeCases([shrine, campus, mumbai], sggs).placed.map((p) => p.record.grievance_id)).toEqual(['g2'])
    expect(placeCases([shrine], hazur).districts.map((d) => d.label)).toEqual(['Hazur Sahib, Nanded'])
  })
  it('never invents a place for a case that has only an area name', () => {
    expect(MAPS.flatMap((m) => placeCases([cityCase({ area_label: 'Hazur Sahib, Nanded' })], m).placed)).toEqual([])
  })
  it('names the street only when the complaint is about it and it is near', () => {
    const road = hazur.roads.find((r) => r.length > 30)!
    const point = road.points[1]
    const [latitude, longitude] = [19.155408833524973 - ((point.z + hazur.half.z) / (2 * hazur.half.z)) * (19.155408833524973 - 19.150018966475024), 77.31586545421942 + ((point.x + hazur.half.x) / (2 * hazur.half.x)) * (77.32157114578058 - 77.31586545421942)]
    const place = (category_name: string) => placeCases([cityCase({ category_name, ...at(latitude, longitude) })], hazur).placed[0]
    expect(place('Road damage').anchor.id).toMatch(/^ROAD-/)
    expect(place('Garbage collection').anchor.id).toBe('')
    expect(Math.hypot(place('Road damage').x - point.x, place('Road damage').z - point.z)).toBeLessThan(0.5)
  })
  it('puts the point of a named place inside its own building on the joined map', () => {
    // An independent check of the joining: the position comes from OpenStreetMap, the building from the tile.
    const office = nanded.locate(19.154569, 77.3090285)
    expect(nanded.buildings.some((b) => insideRing(office, b.rings[0]))).toBe(true)
  })
  it('lifts a pin on a bridge to the deck, above the river', () => {
    const river = nanded.bridges.find((b) => b.length > 200)!
    const middle = alongRoad({ id: 0, a: 0, b: 0, w: river.w, points: river.points, length: river.length }, river.length / 2)
    expect(nanded.groundAt(middle.x, middle.z) - nanded.terrainAt(middle.x, middle.z)).toBeGreaterThan(4)
    expect(nanded.groundAt(middle.x + 60, middle.z)).toBe(nanded.terrainAt(middle.x + 60, middle.z))
  })
  it('keeps departments beside the map, because their addresses are not recorded', () => {
    for (const d of placeDepartments([cityCase()], sggs)) expect(d.x).toBeGreaterThan(sggs.half.x)
  })
  it('shortens an address to an area name', () => expect(shortArea('Waghala, Pangri Tarf Asadwan, Nanded, Maharashtra, 431603, India')).toBe('Waghala, Pangri Tarf Asadwan'))
  it('keeps an issue beside the city at its real place, and leaves out one far away', () => {
    const campus = cityCase({ ...at(19.11157, 77.29307) })
    const others = [cityCase({ grievance_id: 'in', ...at(19.15, 77.3) }), cityCase({ grievance_id: 'far', ...at(19.076, 72.8777) }), cityCase({ grievance_id: 'none' })]
    const [beside, ...rest] = nearbyCases([campus, ...others], nanded)
    expect(rest).toEqual([])
    expect(nanded.coordinates(beside)).toEqual({ latitude: expect.closeTo(19.11157, 6), longitude: expect.closeTo(77.29307, 6) })
    expect(placeCases([campus], nanded).placed).toEqual([])
    expect(nearbyCases([campus], hazur)).toEqual([])
  })
  it('lays the street map in the right place around the model', () => {
    const spot = nanded.locate(19.11157, 77.29307)
    const under = surroundings(nanded, [spot]).filter((t) => Math.abs(t.x - spot.x) <= t.width / 2 && Math.abs(t.z - spot.z) <= t.depth / 2)
    // Tile numbers for this place, from the published formula for zoom 14 and 16.
    expect(under.map((t) => t.url.match(/\d+\/\d+\/\d+/)?.[0])).toEqual(['14/11709/7305', '16/46838/29222'])
    expect(surroundings(nanded, [])).toEqual([])
  })
  it('groups similar issues at one spot, and keeps other kinds and places apart', () => {
    const here = at(19.15, 77.3)
    const kinds = (i: number) => (i < 8 ? 'Water Supply' : 'Road Repair')
    const twelve = placeCases(Array.from({ length: 12 }, (_, i) => cityCase({ grievance_id: `s${i}`, category_name: kinds(i), ...here })), nanded).placed
    const pins = (cases: typeof twelve, selected?: string) => standApart(cases.map((p) => ({ p, gap: 20 })), selected)
    const [water, road] = pins(twelve)
    expect([water.ids.length, road.ids.length]).toEqual([8, 4])
    expect({ x: water.x, z: water.z }).toEqual({ x: twelve[0].x, z: twelve[0].z })
    expect(Math.hypot(water.x - road.x, water.z - road.z)).toBeGreaterThan(19.9)
    // The group with the selection leads, on the exact place of the selection.
    const moved = twelve.map((p) => (p.record.grievance_id === 's9' ? { ...p, x: p.x + 5 } : p))
    const [chosen, other] = pins(moved, 's9')
    expect(chosen).toMatchObject({ key: 's9', x: moved[9].x, z: moved[9].z })
    expect([chosen.ids.length, other.ids.length]).toEqual([4, 8])
    expect(pins([twelve[0], { ...twelve[1], x: twelve[1].x + 30 }]).map((m) => m.ids)).toEqual([['s0'], ['s1']])
    const linked = [twelve[0], twelve[9]].map((p) => ({ ...p, record: { ...p.record, shared_incident_id: 'inc' } }))
    expect(pins(linked).map((m) => m.ids)).toEqual([['s0', 's9']])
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

describe.each(MAPS.map((m) => [m.name, m] as const))('map of %s', (_, map) => {
  const span = (a: { x: number; z: number }, b: { x: number; z: number }) => Math.hypot(a.x - b.x, a.z - b.z)
  it('measures distances as they are on the ground', () => {
    // 0.002 degrees north is 221 m, and 0.002 degrees east is 210 m at this latitude.
    const [lat, lon] = { hazur: [19.1515, 77.3175], sggs: [19.1115, 77.2925], nanded: [19.15, 77.3] }[map.id] as [number, number]
    const from = map.locate(lat, lon)
    expect(span(from, map.locate(lat + 0.002, lon))).toBeCloseTo(221.3, -0.5)
    expect(span(from, map.locate(lat, lon + 0.002))).toBeCloseTo(210.3, -0.5)
    expect(map.locate(lat + 0.002, lon).z).toBeLessThan(from.z) // north is up
  })
  it('sends every route along the streets, from the edge of the map to the right place', () => {
    for (const side of [-1, 1]) for (const road of map.roads.filter((r) => r.length > 20).filter((_, i) => i % 9 === 0)) {
      const to = road.points[1]
      const route = map.routeFromOutside({ x: side * map.half.x, z: map.half.z }, to)
      expect(route.at(-1)).toEqual(to)
      const [start] = route
      expect(Math.min(map.half.x - Math.abs(start.x), map.half.z - Math.abs(start.z))).toBeLessThan(8)
      for (const p of route.slice(1, -1)) expect(map.nearestRoad(p).distance).toBeLessThan(0.2)
    }
  })
  it('joins the streets into one network', () => {
    const seen = new Set([map.roads.reduce((a, b) => (b.w > a.w ? b : a)).a])
    for (let size = 0; size !== seen.size;) { size = seen.size; for (const r of map.roads) if (seen.has(r.a) || seen.has(r.b)) { seen.add(r.a); seen.add(r.b) } }
    const joined = map.roads.filter((r) => seen.has(r.a)).reduce((s, r) => s + r.length, 0)
    expect(joined / map.roads.reduce((s, r) => s + r.length, 0)).toBeGreaterThan(0.7)
  })
  it('builds walls that face outwards, on the terrain', () => {
    const { tiles } = buildingTiles(map)
    // Six tiles of a large map are enough, and quick.
    const parts = tiles.slice(0, 6).flatMap((t) => [...t.build(true), ...t.build(false)])
    for (const { geometry } of parts) for (const v of geometry.attributes.position.array) if (!Number.isFinite(v)) throw new Error('broken wall')
    expect(map.buildings.length).toBeGreaterThan(200)
    const door = parts.find((p) => p.facade === 'door')!.geometry.attributes
    // A step along the normal of a ground-floor wall must leave the building.
    let wrong = 0
    for (let i = 0; i < 600; i += 6) {
      const at = { x: (door.position.getX(i) + door.position.getX(i + 1)) / 2 + door.normal.getX(i) * 0.1, z: (door.position.getZ(i) + door.position.getZ(i + 1)) / 2 + door.normal.getZ(i) * 0.1 }
      const back = { x: at.x - door.normal.getX(i) * 0.2, z: at.z - door.normal.getZ(i) * 0.2 }
      // A courtyard is outside as well.
      const within = (q: typeof at, rings: (typeof at)[][]) => insideRing(q, rings[0]) && !rings.slice(1).some((r) => insideRing(q, r))
      if (!map.buildings.some((b) => within(back, b.rings) && !within(at, b.rings))) wrong += 1
    }
    expect(wrong).toBe(0)
  })
})
