import { deriveStationStates, workflowStage, WORKFLOW_STATIONS, type StationId } from '../agenticEventMapper'
import { NONE_LOCATED, type LocatedCases } from './caseLocations'
import { alongRoad, insideRing, MAPS, type CityMap, type Point } from './cityMap'
import type { CityCase, OperationsEvent } from './operationsApi'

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

/** Drawn as lines in a 24 by 24 box. */
export const INFRA_ICONS: Record<InfraKind, string> = {
  water: 'M12 3c3 4 6 7.2 6 10.6A6 6 0 0 1 6 13.6C6 10.2 9 7 12 3Z',
  road: 'M9 4 5 20M15 4l4 16M12 5v3M12 11v3M12 17v3',
  streetlight: 'M7 21V7a4 4 0 0 1 8 0v1M11 8h8l-1.5 3h-5L11 8Z',
  drainage: 'M4 8h16M4 12h16M4 16h16M7 5v14M12 5v14M17 5v14',
  sanitation: 'M5 7h14M9 7V4h6v3M7 7l1 13h8l1-13M10.5 11v5M13.5 11v5',
  environment: 'M12 21v-7M12 14c-5 0-6-3-6-5s2-6 6-6 6 4 6 6-1 5-6 5Z',
  animal: 'M12 12c-3 0-5 2.5-5 5 0 2 2 2.5 5 2.5s5-.5 5-2.5c0-2.5-2-5-5-5ZM6 9.5v1M10 5.5v1.5M14 5.5v1.5M18 9.5v1',
  facility: 'M4 20h16M5 20V10l7-5 7 5v10M10 20v-5h4v5',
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
  /** True when the place comes from the written address, not from a point that the citizen confirmed. */
  approximate: boolean
  /** True when the place lies beside the city model, on the street map around it. */
  away?: boolean
  infra: InfraKind
  /** Direction of the nearest street, and that street when the complaint concerns it. */
  anchor: { id: string; angle: number; road?: number }
  /** Where the illustrative props stand: the exact point, or the street when that point is inside a building. */
  site: Point
}
export interface District extends Point { label: string }

/** The map that holds a case, or null. The point that the citizen confirmed comes before the written address. */
export const mapOf = (c: CityCase, located: LocatedCases = NONE_LOCATED): CityMap | null => {
  const spot = c.position ?? located.get(c.grievance_id)
  return (spot && MAPS.find((m) => m.holds(spot.latitude, spot.longitude))) || null
}

/** An address such as "Waghala, Pangri Tarf Asadwan, Nanded, Maharashtra, 431603" is too long for a map. */
export const shortArea = (label: string) => label.split(',').slice(0, 2).map((p) => p.trim()).join(', ')

const ON_STREET: Partial<Record<InfraKind, string>> = { water: 'WATER', drainage: 'DRAIN', road: 'ROAD' }
/** A street further away than this is not taken for the one that the complaint is about. */
const STREET_REACH = 40

/** Places the cases that this map holds. A case with neither a confirmed point nor a found address is left out. */
export function placeCases(cases: CityCase[], map: CityMap, located: LocatedCases = NONE_LOCATED): { placed: PlacedCase[]; districts: District[] } {
  const areas = new Map<string, Point[]>()
  const placed = cases.flatMap((record): PlacedCase[] => {
    const spot = record.position ?? located.get(record.grievance_id)
    if (!spot || mapOf(record, located) !== map) return []
    const approximate = !record.position
    const at = map.locate(spot.latitude, spot.longitude)
    if (record.area_label) areas.set(shortArea(record.area_label), [...(areas.get(shortArea(record.area_label)) ?? []), at])
    const infra = infraFor(record.category_name)
    const near = map.nearestRoad(at)
    const { angle } = alongRoad(near.road, near.at)
    // An address is not exact enough to name the street.
    const prefix = !approximate && near.distance <= STREET_REACH ? ON_STREET[infra] : undefined
    const indoors = map.buildings.some((b) => insideRing(at, b.rings[0]))
    return [{
      record, approximate, infra, ...at, site: indoors ? { x: near.x, z: near.z } : at,
      anchor: prefix ? { id: `${prefix}-${near.road.id + 1}`, angle, road: near.road.id } : { id: '', angle },
    }]
  })
  const districts = [...areas].map(([label, points]) => ({ label, x: points.reduce((s, p) => s + p.x, 0) / points.length, z: points.reduce((s, p) => s + p.z, 0) / points.length }))
  return { placed, districts }
}

/** How far around the middle of a map issues are still shown, on the street map around the model. */
const NEARBY_REACH: Record<string, number> = { nanded: 15_000, hazur: 3_000 }

/** Issues close to the map but not on it, at their real place in the metres of this map. */
export function nearbyCases(cases: CityCase[], map: CityMap, located: LocatedCases = NONE_LOCATED): PlacedCase[] {
  return cases.flatMap((record): PlacedCase[] => {
    const spot = record.position ?? located.get(record.grievance_id)
    if (!spot || map.holds(spot.latitude, spot.longitude)) return []
    const at = map.locate(spot.latitude, spot.longitude)
    if (Math.hypot(at.x, at.z) > (NEARBY_REACH[map.id] ?? 0)) return []
    return [{ record, approximate: !record.position, away: true, infra: infraFor(record.category_name), ...at, site: at, anchor: { id: '', angle: 0 } }]
  })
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

/** Places for `n` pins at one spot, at least `gap` apart: one on the spot, 6 around it, then 12, then 18. */
export function spreadOffsets(n: number, gap: number): Point[] {
  const places: Point[] = [{ x: 0, z: 0 }]
  for (let ring = 1; places.length < n; ring += 1) {
    const held = Math.min(ring * 6, n - places.length)
    // Six per step leave slightly less than one gap along the ring, so it is a little wider.
    const radius = gap * ring * 1.06
    for (let i = 0; i < held; i += 1) {
      const angle = (i / held) * 2 * Math.PI
      places.push({ x: Math.cos(angle) * radius, z: Math.sin(angle) * radius })
    }
  }
  return places.slice(0, n)
}

/** Pins at one spot stand this far apart on the screen, but never further than MAX_GAP metres on the ground. */
export const PIN_GAP = 46
export const MAX_GAP = 260

/** What grouping needs to know about an issue, on any map. */
type Pinned = Pick<PlacedCase, 'record' | 'infra' | 'x' | 'z'>
export interface Marker extends Point { key: string; ids: string[] }
/**
 * One marker for the issues of one kind at one place: closer than `gap` metres. Other kinds at that
 * place stand beside it. A confirmed incident shares one marker. The selection leads its group and
 * keeps its exact place.
 */
export function standApart(cases: { p: Pinned; gap: number }[], selectedId?: string | null): Marker[] {
  const chosen = cases.filter(({ p }) => p.record.grievance_id === selectedId)
  const spots: (Point & { gap: number; members: Pinned[] })[] = []
  for (const { p, gap } of [...chosen, ...cases.filter((c) => !chosen.includes(c))]) {
    const near = spots.find((s) => Math.hypot(s.x - p.x, s.z - p.z) < s.gap)
    if (near) near.members.push(p)
    else spots.push({ x: p.x, z: p.z, gap, members: [p] })
  }
  return spots.flatMap(({ x, z, gap, members }): Marker[] => {
    const kinds = confirmedIncident(members.map((m) => m.record)) ? [members]
      : [...new Set(members.map((m) => m.infra))].map((kind) => members.filter((m) => m.infra === kind))
    return spreadOffsets(kinds.length, gap).map((at, i) => {
      const ids = kinds[i].map((m) => m.record.grievance_id)
      return { key: ids[0], ids, x: x + at.x, z: z + at.z }
    })
  })
}

export const worstPriority = (cases: { record: CityCase }[]) =>
  ['CRITICAL', 'HIGH', 'MEDIUM'].find((level) => cases.some((p) => p.record.priority === level)) ?? 'LOW'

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
