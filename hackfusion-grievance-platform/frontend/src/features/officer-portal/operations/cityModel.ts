import { deriveStationStates, workflowStage, WORKFLOW_STATIONS, type StationId } from '../agenticEventMapper'
import type { CityCase, OperationsEvent } from './operationsApi'

/**
 * One shared city. Records carry no coordinates, so every position here is illustrative:
 * cases of the same area share a district and stand next to matching infrastructure.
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

export const PITCH = 56
export const BLOCK = 44
export const ROAD = 12
export const SPAN = [-2, -1, 0, 1, 2] as const
export const ROAD_LINES = [-140, -84, -28, 28, 84, 140]
export const CITY_HALF = 146

export type BlockKind = 'apartments' | 'offices' | 'shops' | 'houses' | 'park' | 'lake' | 'civic' | 'works'
export const BLOCKS: BlockKind[][] = [
  ['apartments', 'apartments', 'park', 'offices', 'works'],
  ['houses', 'shops', 'offices', 'shops', 'apartments'],
  ['houses', 'park', 'civic', 'offices', 'works'],
  ['houses', 'shops', 'apartments', 'shops', 'park'],
  ['lake', 'houses', 'houses', 'apartments', 'works'],
]

export interface Point { x: number; z: number }
export interface Anchor extends Point { id: string; axis: 'x' | 'z' }

export const HALL: Point = { x: 0, z: -4 }

/** Buildings that stand for departments, nearest to the civic centre first. */
export const DEPARTMENT_SITES: Point[] = [
  { x: 56, z: 0 }, { x: 0, z: -56 }, { x: 112, z: 0 }, { x: 56, z: -112 },
  { x: 112, z: -112 }, { x: 112, z: 112 }, { x: 0, z: 56 }, { x: -56, z: -56 },
]

function segments(axis: 'x' | 'z', offset: number, prefix: string): Anchor[] {
  return ROAD_LINES.flatMap((line, i) =>
    SPAN.flatMap((s) => [-11, 11].map((shift) => {
      const along = s * PITCH + shift
      return {
        id: `${prefix}-${axis}${i + 1}-${s + 3}`,
        axis,
        x: axis === 'x' ? along : line + offset,
        z: axis === 'x' ? line + offset : along,
      }
    })),
  )
}

const blockPoints = (kinds: BlockKind[], spots: [number, number][], prefix: string): Anchor[] =>
  BLOCKS.flatMap((row, r) => row.flatMap((kind, c) =>
    kinds.includes(kind)
      ? spots.map(([dx, dz], i) => ({ id: `${prefix}-${r + 1}${c + 1}-${i + 1}`, axis: 'x' as const, x: (c - 2) * PITCH + dx, z: (r - 2) * PITCH + dz }))
      : [],
  ))

export const POLES: Anchor[] = ROAD_LINES.flatMap((line, i) =>
  SPAN.flatMap((s) => [-14, 14].map((shift, n) => ({
    id: `POLE-${i + 1}${s + 3}${n + 1}`, axis: 'x' as const, x: s * PITCH + shift, z: line - 7.2,
  }))),
)

export const ANCHORS: Record<InfraKind, Anchor[]> = {
  water: segments('x', 2.6, 'WATER'),
  drainage: segments('z', 2.6, 'DRAIN'),
  road: [...segments('x', -2.6, 'ROAD'), ...segments('z', -2.6, 'ROAD')],
  streetlight: POLES,
  sanitation: blockPoints(['apartments', 'shops', 'houses', 'works', 'offices'], [[-17, 19.4], [6, 19.4], [17, -19.4]], 'BIN'),
  environment: blockPoints(['park', 'lake'], [[-14, 14], [14, 14], [-14, -14], [14, -14], [0, 17], [0, -17]], 'GREEN'),
  animal: blockPoints(['houses', 'park', 'shops'], [[-8, 19.4], [19.4, -8], [19.4, 10]], 'ANIMAL'),
  facility: blockPoints(['offices', 'works', 'shops', 'apartments'], [[-9, 19.6], [10, 19.6], [-19.6, 6]], 'FACILITY'),
}

/** Cases without a usable area wait on the municipal plaza, never at a guessed address. */
const PLAZA: Anchor[] = Array.from({ length: 40 }, (_, i) => ({
  id: `INTAKE-${i + 1}`, axis: 'x' as const, x: -18 + (i % 10) * 4, z: 11.5 + Math.floor(i / 10) * 2.6,
}))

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
    return { label, x: ((cell % 5) - 2) * PITCH, z: (Math.floor(cell / 5) - 2) * PITCH }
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
    const from = district ?? { x: -20, z: 11 }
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
    const x = best.x + (best.axis === 'x' ? stacked * 3 : 0)
    const z = best.z + (best.axis === 'z' ? stacked * 3 : 0)
    return { record, infra, anchor: best, x, z, hasArea: Boolean(district) }
  })
  return { placed, districts }
}

export function placeDepartments(cases: CityCase[]) {
  const names = new Map(cases.map((c) => [c.department_id, c.department_name]))
  return [...names].sort((a, b) => a[1].localeCompare(b[1])).map(([id, name], i) => {
    const site = DEPARTMENT_SITES[i % DEPARTMENT_SITES.length]
    return { id, name, x: site.x + Math.floor(i / DEPARTMENT_SITES.length) * 12, z: site.z }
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
