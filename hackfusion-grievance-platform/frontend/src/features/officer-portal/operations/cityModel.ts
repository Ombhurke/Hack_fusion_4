import { deriveStationStates, workflowStage, WORKFLOW_STATIONS, type StationId } from '../agenticEventMapper'
import layout from './nandedLayout.json'
import type { CityCase, OperationsEvent } from './operationsApi'

/**
 * One shared city: the real streets, buildings and terrain around Hazur Sahib, Nanded, in metres.
 * +X is east and +Z is south. Records carry no coordinates, so every grievance position is still
 * illustrative: cases of the same area share a district and stand next to matching infrastructure.
 */
export type InfraKind =
  | 'water' | 'road' | 'streetlight' | 'drainage' | 'sanitation' | 'environment' | 'animal' | 'facility'

export const INFRA_LABELS: Record<InfraKind, string> = {
  water: 'Water pipeline', road: 'Road segment', streetlight: 'Streetlight and power line',
  drainage: 'Drainage and sewer line', sanitation: 'Waste collection point',
  environment: 'Park and green space', animal: 'Animal welfare location', facility: 'Public facility',
}
export const INFRA_COLORS: Record<InfraKind, string> = {
  water: '#1f7fc4', road: '#c26a12', streetlight: '#a87900', drainage: '#4f6f8f',
  sanitation: '#2f8a4e', environment: '#3d8f5a', animal: '#96613a', facility: '#1d5b79',
}

const INFRA_RULES: [RegExp, InfraKind][] = [
  [/drain|sewer|flood|disaster/i, 'drainage'],
  [/water/i, 'water'],
  [/street ?light|electric|lighting|power/i, 'streetlight'],
  [/sanit|waste|garbage/i, 'sanitation'],
  [/animal|veterin/i, 'animal'],
  [/road|transport|bridge|footpath/i, 'road'],
  [/environment|park|tree|municipal civic|agricultur|garden/i, 'environment'],
]

export function infraFor(category: string): InfraKind {
  return INFRA_RULES.find(([rule]) => rule.test(category))?.[1] ?? 'facility'
}

export interface Point { x: number; z: number }
export interface Road { id: number; a: number; b: number; w: number; points: Point[]; length: number }
export interface Building extends Point { h: number; area: number; rings: Point[][] }

const points = (flat: number[]): Point[] => Array.from({ length: flat.length / 2 }, (_, i) => ({ x: flat[i * 2] / 10, z: flat[i * 2 + 1] / 10 }))
const gap = (a: Point, b: Point) => Math.hypot(a.x - b.x, a.z - b.z)

export const CITY_HALF = layout.half / 10
export const ROADS: Road[] = layout.roads.map((r, id) => {
  const path = points(r.p)
  return { id, a: r.a, b: r.b, w: r.w / 10, points: path, length: path.slice(1).reduce((s, p, i) => s + gap(p, path[i]), 0) }
})
export const BUILDINGS: Building[] = layout.buildings.map((b) => {
  const rings = b.p.map(points)
  const [outer] = rings
  const area = Math.abs(outer.reduce((s, p, i) => { const q = outer[(i + 1) % outer.length]; return s + p.x * q.z - q.x * p.z }, 0)) / 2
  return { h: b.h / 10, area, rings, x: outer.reduce((s, p) => s + p.x, 0) / outer.length, z: outer.reduce((s, p) => s + p.z, 0) / outer.length }
})
/** The ring of buildings around the shrine: its outer and its inner line. */
export const ENCLOSURE = layout.enclosure.map(points)
export const TREES = points(layout.trees)

const heights = Uint8Array.from(atob(layout.ground.heights), (c) => c.charCodeAt(0))
/** Height of the terrain in metres. Outside the area the nearest edge counts. */
export function groundAt(x: number, z: number) {
  const n = layout.ground.n
  const [u, v] = [x, z].map((m) => Math.min(n - 1.001, Math.max(0, ((m + CITY_HALF) / (CITY_HALF * 2)) * (n - 1))))
  const [i, j] = [Math.floor(u), Math.floor(v)]
  const [s, t] = [u - i, v - j]
  const at = (a: number, b: number) => heights[b * n + a] / 10
  return (at(i, j) * (1 - s) + at(i + 1, j) * s) * (1 - t) + (at(i, j + 1) * (1 - s) + at(i + 1, j + 1) * s) * t
}

/** A place on a road, `side` metres to its right. `angle` is the direction of the road. */
export function alongRoad(road: Road, metres: number, side = 0) {
  let left = Math.min(road.length, Math.max(0, metres))
  for (let i = 1; i < road.points.length; i += 1) {
    const [p, q] = [road.points[i - 1], road.points[i]]
    const d = gap(p, q)
    if (left <= d || i === road.points.length - 1) {
      const angle = Math.atan2(q.z - p.z, q.x - p.x)
      const t = d ? Math.min(1, left / d) : 0
      return { x: p.x + (q.x - p.x) * t - Math.sin(angle) * side, z: p.z + (q.z - p.z) * t + Math.cos(angle) * side, angle }
    }
    left -= d
  }
  return { ...road.points[0], angle: 0 }
}

export function nearestRoad(from: Point) {
  let best = { road: ROADS[0], x: 0, z: 0, at: 0, distance: Infinity }
  for (const road of ROADS) {
    let before = 0
    for (let i = 1; i < road.points.length; i += 1) {
      const [p, q] = [road.points[i - 1], road.points[i]]
      const d = gap(p, q)
      const t = Math.min(1, Math.max(0, ((from.x - p.x) * (q.x - p.x) + (from.z - p.z) * (q.z - p.z)) / (d * d || 1)))
      const [x, z] = [p.x + (q.x - p.x) * t, p.z + (q.z - p.z) * t]
      const distance = Math.hypot(x - from.x, z - from.z)
      if (distance < best.distance) best = { road, x, z, at: before + d * t, distance }
      before += d
    }
  }
  return best
}

const stretch = (road: Road, from: number, to: number): Point[] => {
  let sum = 0
  const inner = road.points.filter((p, i) => { sum += i ? gap(p, road.points[i - 1]) : 0; return sum > Math.min(from, to) + 0.1 && sum < Math.max(from, to) - 0.1 })
  return [alongRoad(road, from), ...(from <= to ? inner : inner.reverse()), alongRoad(road, to)].map(({ x, z }) => ({ x, z }))
}
/** The shortest way along the streets. It is an illustration, not navigation or GPS. */
export function streetRoute(from: Point, to: Point): Point[] {
  const [s, e] = [nearestRoad(from), nearestRoad(to)]
  if (s.road === e.road) return [from, ...stretch(s.road, s.at, e.at), to]
  const cost = new Map<number, number>([[s.road.a, s.at], [s.road.b, s.road.length - s.at]])
  const via = new Map<number, Road>()
  const open = new Set(cost.keys())
  while (open.size) {
    const n = [...open].reduce((a, b) => ((cost.get(b) as number) < (cost.get(a) as number) ? b : a))
    open.delete(n)
    for (const road of ROADS) {
      if (road.a !== n && road.b !== n) continue
      const next = road.a === n ? road.b : road.a
      const total = (cost.get(n) as number) + road.length
      if (total < (cost.get(next) ?? Infinity) - 1e-6) { cost.set(next, total); via.set(next, road); open.add(next) }
    }
  }
  const toA = (cost.get(e.road.a) ?? Infinity) + e.at
  const toB = (cost.get(e.road.b) ?? Infinity) + e.road.length - e.at
  // A road that the tracing left unconnected is reached in a straight line.
  if (Math.min(toA, toB) === Infinity) return [from, to]
  let n = toA < toB ? e.road.a : e.road.b
  const back: Point[][] = [stretch(e.road, n === e.road.a ? 0 : e.road.length, e.at)]
  for (let road = via.get(n); road; road = via.get(n)) {
    const start = road.a === n ? road.b : road.a
    back.push(stretch(road, start === road.a ? 0 : road.length, start === road.a ? road.length : 0))
    n = start
  }
  back.push(stretch(s.road, s.at, n === s.road.a ? 0 : s.road.length))
  return [from, ...back.reverse().flat(), to]
}

export const insideRing = (p: Point, ring: Point[]) => ring.reduce((odd, a, i) => {
  const b = ring[(i + 1) % ring.length]
  return (a.z > p.z) !== (b.z > p.z) && p.x < ((b.x - a.x) * (p.z - a.z)) / (b.z - a.z) + a.x ? !odd : odd
}, false)

export interface Anchor extends Point { id: string; angle: number; road?: number }

const buildingNear = (x: number, z: number) => BUILDINGS.reduce((a, b) => (gap(b, { x, z }) < gap(a, { x, z }) ? b : a))
/** Stands for the city's operations office. It is not that office in reality. */
export const HALL: Point = { x: -124, z: 34 }
/** Buildings that stand for departments, nearest to the centre first. Illustrative as well. */
export const DEPARTMENT_SITES = ([[124, -38], [90, 128], [-70, 158], [32, -206], [-146, -190], [224, -30], [272, -240], [-268, 216]] as const).map(([x, z]) => buildingNear(x, z))

/** Two places on each piece of road. `side` is a share of the half width plus metres beyond it. */
const roadside = (prefix: string, shares: [number, number], share: number, beyond = 0): Anchor[] =>
  ROADS.filter((r) => r.length > 16).flatMap((r) => shares.map((t) => ({ id: `${prefix}-${r.id + 1}`, road: r.id, ...alongRoad(r, r.length * t, (r.w / 2) * share + beyond * Math.sign(share)) })))

export const POLES: Anchor[] = ROADS.filter((r) => r.length > 12).flatMap((r) =>
  [0.25, 0.75].map((t, n) => ({ id: `POLE-${r.id + 1}-${n + 1}`, road: r.id, ...alongRoad(r, r.length * t, -r.w / 2 - 0.9) })))

/** Open ground beside trees and beside buildings. No grievance is placed inside the shrine. */
const angleNear = (p: Point) => { const { road, at } = nearestRoad(p); return alongRoad(road, at).angle }
const beside = (prefix: string, list: Point[]): Anchor[] => list.map((p, i) => ({ id: `${prefix}-${i + 1}`, x: p.x, z: p.z, angle: angleNear(p) }))

export const ANCHORS: Record<InfraKind, Anchor[]> = {
  water: roadside('WATER', [0.3, 0.7], 0.5),
  drainage: roadside('DRAIN', [0.18, 0.58], -0.5),
  road: roadside('ROAD', [0.42, 0.84], 0),
  streetlight: POLES,
  sanitation: roadside('BIN', [0.12, 0.62], 1, 1.4),
  environment: beside('GREEN', TREES.filter((t, i) => i % 4 === 0 && !insideRing(t, ENCLOSURE[0]))),
  animal: roadside('ANIMAL', [0.36, 0.9], -1, 1.6),
  facility: beside('FACILITY', BUILDINGS.filter((b) => b.area > 160).map((b) => { const r = nearestRoad(b); const t = Math.min(0.9, (Math.sqrt(b.area) * 0.5 + 3) / Math.max(1, r.distance)); return { x: b.x + (r.x - b.x) * t, z: b.z + (r.z - b.z) * t } })),
}

/** Cases without a usable area wait on open ground at the operations office, never at a guessed address. */
const PLAZA: Anchor[] = Array.from({ length: 40 }, (_, i) => ({
  id: `INTAKE-${i + 1}`, angle: 0, x: -146 + (i % 10) * 4, z: -14 + Math.floor(i / 10) * 4,
}))

/** Recorded areas are spread over the map in cells of this size. The centre cell holds the shrine. */
const DISTRICT = 112

function hash(text: string) {
  let h = 2166136261
  for (let i = 0; i < text.length; i += 1) h = Math.imul(h ^ text.charCodeAt(i), 16777619)
  return h >>> 0
}

export interface PlacedCase extends Point {
  record: CityCase
  infra: InfraKind
  anchor: Anchor
  hasArea: boolean
}

export interface District extends Point { label: string }

export function placeCases(cases: CityCase[]): { placed: PlacedCase[]; districts: District[] } {
  const areas = [...new Set(cases.flatMap((c) => (c.location_basis !== 'unavailable' && c.area_label ? [c.area_label] : [])))].sort()
  const taken = new Set<number>([12])
  const districts = areas.map((label) => {
    let cell = hash(label) % 25
    for (let tries = 0; taken.has(cell) && tries < 25; tries += 1) cell = (cell + 7) % 25
    taken.add(cell)
    return { label, x: ((cell % 5) - 2) * DISTRICT, z: (Math.floor(cell / 5) - 2) * DISTRICT }
  })
  const home = new Map(districts.map((d) => [d.label, d]))
  const used = new Map<string, number>()
  // Cases that a person linked to one incident stand together, so they form one group.
  const together = new Map<string, Anchor>()
  const ordered = [...cases].sort((a, b) => a.created_at.localeCompare(b.created_at) || a.grievance_id.localeCompare(b.grievance_id))
  const placed = ordered.map((record): PlacedCase => {
    const infra = infraFor(record.category_name)
    const district = record.location_basis === 'unavailable' ? undefined : home.get(record.area_label ?? '')
    const pool = district ? ANCHORS[infra] : PLAZA
    const from = district ?? PLAZA[0]
    const bond = record.shared_incident_id ? `${record.shared_incident_id}|${district?.label}|${infra}` : ''
    const held = together.get(bond)
    let best = held ?? pool[0]
    let bestScore = Infinity
    for (const anchor of held ? [] : pool) {
      const key = `${anchor.id}:${anchor.x}:${anchor.z}`
      const score = Math.hypot(anchor.x - from.x, anchor.z - from.z) + (used.get(key) ?? 0) * 1000
      if (score < bestScore) { best = anchor; bestScore = score }
    }
    const key = `${best.id}:${best.x}:${best.z}`
    if (bond) together.set(bond, best)
    const stacked = used.get(key) ?? 0
    used.set(key, stacked + 1)
    const x = best.x + Math.cos(best.angle) * stacked * 3
    const z = best.z + Math.sin(best.angle) * stacked * 3
    return { record, infra, anchor: best, x, z, hasArea: Boolean(district) }
  })
  return { placed, districts }
}

export function placeDepartments(cases: CityCase[]) {
  const names = new Map(cases.map((c) => [c.department_id, c.department_name]))
  return [...names].sort((a, b) => a[1].localeCompare(b[1])).map(([id, name], i) => {
    const site = DEPARTMENT_SITES[i % DEPARTMENT_SITES.length]
    return { id, name, x: site.x + Math.floor(i / DEPARTMENT_SITES.length) * 30, z: site.z, h: site.h }
  })
}
export type PlacedDepartment = ReturnType<typeof placeDepartments>[number]

export type OperationalState =
  | 'closed' | 'delayed' | 'pending_verification' | 'pending_approval' | 'working' | 'awaiting_contractor' | 'intake' | 'active'

export const OPERATIONAL_LABELS: Record<OperationalState, string> = {
  closed: 'Resolved or closed', delayed: 'Delayed', pending_verification: 'Evidence awaiting review',
  pending_approval: 'Approval pending', working: 'Work in progress', awaiting_contractor: 'Awaiting contractor',
  intake: 'Intake', active: 'Active',
}

export function operationalState(c: CityCase, now = Date.now()): OperationalState {
  if (['RESOLVED', 'CLOSED'].includes(c.status)) return 'closed'
  const deadline = c.contractor?.resolution_deadline
  if ((c.sla_due_at && Date.parse(c.sla_due_at) < now) || (deadline && Date.parse(deadline) < now)) return 'delayed'
  if (c.pending_approvals) return 'pending_approval'
  if (c.evidence.pending_review) return 'pending_verification'
  if (isWorking(c)) return 'working'
  if (c.contractor?.response === 'PENDING_CONFIRMATION') return 'awaiting_contractor'
  return ['SUBMITTED', 'TRIAGE_PENDING', 'NEEDS_CLARIFICATION'].includes(c.status) ? 'intake' : 'active'
}

export const isWorking = (c: CityCase) =>
  c.contractor?.response === 'IN_PROGRESS' || c.contractor?.work_order_status === 'IN_PROGRESS'

/** The stage of the newest recorded event that belongs to one of the nine stages. */
export function currentStage(events: OperationsEvent[]): StationId | null {
  for (let i = events.length - 1; i >= 0; i -= 1) {
    const stage = workflowStage(events[i])
    if (stage) return stage
  }
  return null
}

export const stageLabel = (id: StationId | null) =>
  WORKFLOW_STATIONS.find((s) => s.id === id)?.label ?? 'No recorded stage'

/** During replay the crew is shown only once a work-start event has been reached. */
export function crewOnSite(events: OperationsEvent[]) {
  const states = deriveStationStates(events)
  return states.field_ops.state === 'processing' && states.evidence_verification.eventCount === 0
}

export interface CityFilters {
  taluka: string
  department: string
  category: string
  priority: string
  stage: string
  state: string
  contractor: string
  from: string
  to: string
}
export const NO_FILTERS: CityFilters = {
  taluka: '', department: '', category: '', priority: '', stage: '', state: '', contractor: '', from: '', to: '',
}

export function filterCases(cases: CityCase[], f: CityFilters, now = Date.now()) {
  // Date inputs are local calendar days, so the end day is included in full.
  const from = f.from ? new Date(`${f.from}T00:00:00`).getTime() : -Infinity
  const to = f.to ? new Date(`${f.to}T23:59:59.999`).getTime() : Infinity
  return cases.filter((c) => {
    const created = Date.parse(c.created_at)
    return (!f.taluka || c.taluka === f.taluka)
      && (!f.department || c.department_id === f.department)
      && (!f.category || c.category_name === f.category)
      && (!f.priority || c.priority === f.priority)
      && (!f.contractor || c.contractor?.name === f.contractor)
      && (!f.state || operationalState(c, now) === f.state)
      && (!f.stage || currentStage(c.recent_events) === f.stage)
      && created >= from && created <= to
  })
}

export interface ScreenPoint { id: string; x: number; y: number }
export interface Cluster { key: string; ids: string[]; x: number; y: number }

/** Greedy screen-space clustering. `pinned` (the selection) always stands alone. */
export function clusterPoints(points: ScreenPoint[], radius: number, pinned?: string | null): Cluster[] {
  const clusters: Cluster[] = []
  for (const p of points) {
    const near = p.id === pinned
      ? undefined
      : clusters.find((c) => c.ids[0] !== pinned && Math.hypot(c.x - p.x, c.y - p.y) < radius)
    if (near) {
      const n = near.ids.length
      near.x = (near.x * n + p.x) / (n + 1)
      near.y = (near.y * n + p.y) / (n + 1)
      near.ids.push(p.id)
    } else {
      clusters.push({ key: p.id, ids: [p.id], x: p.x, y: p.y })
    }
  }
  return clusters
}

/** The incident that every case shares, or null. Closeness on the map is never an incident. */
export function confirmedIncident(cases: CityCase[]): string | null {
  const id = cases[0]?.shared_incident_id ?? null
  return cases.length > 1 && cases.every((c) => c.shared_incident_id === id) ? id : null
}

export type Motion = 'arrive' | 'send' | 'success' | 'alert' | 'pulse'
export interface EventVisual { motion: Motion; origin: 'hall' | 'department' | 'site'; label: string; color: string }

const BLUE = '#1f7fc4'
const GREEN = '#2f8a4e'
const RED = '#c0392f'
const AMBER = '#c98311'

/** Repository event types only. An unknown type gets no animation. */
const VISUALS: [RegExp, Motion, EventVisual['origin'], string, string][] = [
  [/^grievance\.received$/, 'arrive', 'hall', 'Grievance received', BLUE],
  [/^agent\.execution\.started$|^department_employee\.work_(started|resumed)$/, 'pulse', 'department', 'AI analysis started', BLUE],
  [/^agent\.execution\.completed$/, 'success', 'department', 'AI analysis completed', GREEN],
  [/^agent\.(execution|tool)\.(failed|denied)$/, 'alert', 'department', 'AI execution failed', RED],
  [/^grievance\.(assigned|routing_reviewed)$/, 'send', 'hall', 'Department routed', BLUE],
  [/^contractor\.discovery\./, 'pulse', 'department', 'Contractor discovery', BLUE],
  [/^contractor\.assignment\.created$|^work_order\.(created|contractor_assigned)$/, 'send', 'department', 'Contractor assigned', BLUE],
  [/^(contractor|work_order)\.reassigned$/, 'send', 'department', 'Contractor reassigned', AMBER],
  [/^contractor\.assignment\.accepted$/, 'success', 'site', 'Contractor accepted', GREEN],
  [/^contractor\.assignment\.declined$/, 'alert', 'site', 'Contractor declined', RED],
  [/^contractor\.assignment\.timeout$/, 'alert', 'site', 'Assignment timed out', RED],
  [/^EVIDENCE_SUBMITTED$/, 'pulse', 'site', 'Evidence uploaded', BLUE],
  [/^EVIDENCE_APPROVED$/, 'success', 'site', 'Evidence verified', GREEN],
  [/^EVIDENCE_REJECTED$/, 'alert', 'site', 'Evidence rejected', RED],
  [/^community\./, 'pulse', 'site', 'Community feedback', AMBER],
  [/^agent\.approval\.requested$/, 'pulse', 'hall', 'Approval requested', AMBER],
  [/^(agent\.approval\.completed|resolution\.)/, 'success', 'hall', 'Officer decision recorded', GREEN],
  [/^manager\.incident\.(detected|reopened)$/, 'alert', 'site', 'Operational incident', RED],
]

export function visualFor(e: OperationsEvent): EventVisual | null {
  const status = String(e.payload?.to_status ?? e.contractor_response ?? e.status ?? '').toUpperCase()
  if (e.category === 'communication') {
    const delivery = (e.delivery_status ?? status).toUpperCase()
    const citizen = e.payload?.audience === 'CITIZEN'
    if (/FAIL|NOT_CONFIGURED|REJECT|TIMEOUT/.test(delivery)) return { motion: 'alert', origin: 'hall', label: 'Message failed', color: RED }
    return {
      motion: 'send', origin: 'hall', color: delivery === 'DELIVERED' ? GREEN : AMBER,
      label: `${citizen ? 'Citizen' : 'Contractor'} message ${delivery === 'DELIVERED' ? 'delivered' : 'not confirmed'}`,
    }
  }
  if (e.event_type === 'contractor.acknowledgement.received' && /ACCEPT|DECLIN|REJECT/.test(status)) {
    return status.startsWith('ACCEPT')
      ? { motion: 'success', origin: 'site', label: 'Contractor accepted', color: GREEN }
      : { motion: 'alert', origin: 'site', label: 'Contractor declined', color: RED }
  }
  if (e.event_type === 'grievance.status_changed') {
    return ['RESOLVED', 'CLOSED'].includes(status)
      ? { motion: 'success', origin: 'site', label: 'Final resolution', color: GREEN }
      : { motion: 'pulse', origin: 'site', label: 'Status changed', color: BLUE }
  }
  if (/^(contractor\.assignment\.updated|work_order\.status_\w+)$/.test(e.event_type)) {
    if (status === 'ACCEPTED') return { motion: 'success', origin: 'site', label: 'Contractor accepted', color: GREEN }
    if (status === 'IN_PROGRESS') return { motion: 'pulse', origin: 'site', label: 'Work started', color: BLUE }
    if (['COMPLETED', 'COMPLETION_SUBMITTED'].includes(status)) return { motion: 'success', origin: 'site', label: 'Work completed', color: GREEN }
    if (status === 'OVERDUE') return { motion: 'alert', origin: 'site', label: 'Work overdue', color: RED }
  }
  const rule = VISUALS.find(([pattern]) => pattern.test(e.event_type))
  return rule ? { motion: rule[1], origin: rule[2], label: rule[3], color: rule[4] } : null
}

/**
 * Remembers what was animated, so a redelivered event is never shown twice. One action can be
 * recorded by two sources, so the same step of one case within a minute also counts as one.
 */
export function createAnimationGate(limit = 2000) {
  const seen = new Set<string>()
  const steps = new Map<string, number>()
  return (events: OperationsEvent[]) => {
    const fresh = events.filter((e) => {
      const visual = visualFor(e)
      if (!e.grievance_id || !visual || seen.has(e.event_id)) return false
      const step = `${e.grievance_id}|${visual.label}`
      const at = Date.parse(e.occurred_at)
      const previous = steps.get(step)
      if (previous !== undefined && Math.abs(at - previous) < 60_000) return false
      steps.set(step, at)
      return true
    })
    for (const e of events) seen.add(e.event_id)
    for (const store of [seen, steps]) while (store.size > limit) store.delete(store.keys().next().value as string)
    return fresh
  }
}
