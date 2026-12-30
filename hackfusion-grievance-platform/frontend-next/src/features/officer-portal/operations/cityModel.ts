import { deriveStationStates, workflowStage, WORKFLOW_STATIONS, type StationId } from '../agenticEventMapper'
import { alongRoad, insideRing, MAPS, type CityMap, type Point } from './cityMap'
import type { CityCase, CityPosition, OperationsEvent } from './operationsApi'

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

export interface PlacedCase extends Point {
  record: CityCase
  infra: InfraKind
  /** Direction of the nearest street, and that street when the complaint concerns it. */
  anchor: { id: string; angle: number; road?: number }
  /** Where the illustrative props stand: the exact point, or the street when that point is inside a building. */
  site: Point
}
export interface District extends Point { label: string }

/** The map that holds the confirmed point of a case, or null. */
export const mapOf = (c: CityCase): CityMap | null =>
  (c.position && MAPS.find((m) => m.holds((c.position as CityPosition).latitude, (c.position as CityPosition).longitude))) || null

/** An address such as "Waghala, Pangri Tarf Asadwan, Nanded, Maharashtra, 431603" is too long for a map. */
export const shortArea = (label: string) => label.split(',').slice(0, 2).map((p) => p.trim()).join(', ')

const ON_STREET: Partial<Record<InfraKind, string>> = { water: 'WATER', drainage: 'DRAIN', road: 'ROAD' }
/** A street further away than this is not taken for the one that the complaint is about. */
const STREET_REACH = 40

/** Only a point that the citizen confirmed is placed. Every other case is left out, never guessed. */
export function placeCases(cases: CityCase[], map: CityMap): { placed: PlacedCase[]; districts: District[] } {
  const areas = new Map<string, Point[]>()
  const placed = cases.flatMap((record): PlacedCase[] => {
    if (!record.position || mapOf(record) !== map) return []
    const at = map.locate(record.position.latitude, record.position.longitude)
    if (record.area_label) areas.set(shortArea(record.area_label), [...(areas.get(shortArea(record.area_label)) ?? []), at])
    const infra = infraFor(record.category_name)
    const near = map.nearestRoad(at)
    const { angle } = alongRoad(near.road, near.at)
    const prefix = near.distance <= STREET_REACH ? ON_STREET[infra] : undefined
    const indoors = map.buildings.some((b) => insideRing(at, b.rings[0]))
    return [{
      record, infra, ...at, site: indoors ? { x: near.x, z: near.z } : at,
      anchor: prefix ? { id: `${prefix}-${near.road.id + 1}`, angle, road: near.road.id } : { id: '', angle },
    }]
  })
  const districts = [...areas].map(([label, points]) => ({ label, x: points.reduce((s, p) => s + p.x, 0) / points.length, z: points.reduce((s, p) => s + p.z, 0) / points.length }))
  return { placed, districts }
}

/** Departments stand beside the map, because no office address is recorded for them. */
export function placeDepartments(cases: CityCase[], map: CityMap) {
  const names = [...new Map(cases.map((c) => [c.department_id, c.department_name]))].sort((a, b) => a[1].localeCompare(b[1]))
  return names.map(([id, name], i) => ({ id, name, x: map.half.x * 1.15, z: (i / Math.max(6, names.length) - 0.45) * map.half.z * 1.6 }))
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
