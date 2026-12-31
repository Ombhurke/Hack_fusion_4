import type { SharedDomainEvent } from './agenticApi'

export type StationId =
  | 'acceptance'
  | 'ai_understanding'
  | 'assignment_notice'
  | 'contractor_discovery'
  | 'contractor_comms'
  | 'field_ops'
  | 'evidence_verification'
  | 'officer_approval'
  | 'citizen_notification'

export type StationState =
  | 'idle'
  | 'processing'
  | 'completed'
  | 'waiting'
  | 'failed'
  | 'review_required'
  | 'escalated'

export interface WorkflowStationMeta {
  id: StationId
  order: number
  label: string
  shortLabel: string
  role: string
  pos: [number, number, number]
  accent: string
}

export const WORKFLOW_STATIONS: WorkflowStationMeta[] = [
  { id: 'ai_understanding', order: 1, label: 'Analyze Grievance', shortLabel: 'Analysis', role: 'Department AI execution', pos: [-6.5, 0, -2.15], accent: '#0e7490' },
  { id: 'contractor_discovery', order: 2, label: 'Select Contractor', shortLabel: 'Selection', role: 'Contractor selection and assignment records', pos: [-3.25, 0, -2.15], accent: '#0e7490' },
  { id: 'contractor_comms', order: 3, label: 'Automated Contractor Message', shortLabel: 'Dispatch', role: 'Email, WhatsApp and phone attempts', pos: [0.0, 0, -2.15], accent: '#0e7490' },
  { id: 'acceptance', order: 4, label: 'Contractor Acceptance', shortLabel: 'Response', role: 'Acceptance, refusal or timeout', pos: [3.25, 0, -2.15], accent: '#0e7490' },
  { id: 'assignment_notice', order: 5, label: 'Citizen Assignment Notification', shortLabel: 'Citizen update', role: 'Contractor confirmation message', pos: [6.5, 0, -2.15], accent: '#0e7490' },
  { id: 'field_ops', order: 6, label: 'Work Execution', shortLabel: 'Fieldwork', role: 'Work started and progress', pos: [4.875, 0, 2.15], accent: '#0e7490' },
  { id: 'evidence_verification', order: 7, label: 'Evidence Submission', shortLabel: 'Evidence', role: 'Completion evidence uploaded', pos: [1.625, 0, 2.15], accent: '#0e7490' },
  { id: 'officer_approval', order: 8, label: 'Evidence Approval', shortLabel: 'Approval', role: 'Recorded officer or agent decisions', pos: [-1.625, 0, 2.15], accent: '#0e7490' },
  { id: 'citizen_notification', order: 9, label: 'Resolution Notification', shortLabel: 'Resolution', role: 'Citizen completion message', pos: [-4.875, 0, 2.15], accent: '#0e7490' },
]

export interface StationRuntimeState {
  meta: WorkflowStationMeta
  state: StationState
  eventCount: number
  lastEventAt: string | null
  lastSummary: string
  events: SharedDomainEvent[]
  deliveryStatus: string | null
  contractorResponse: string | null
}

function transition(ev: SharedDomainEvent) {
  return String(ev.payload?.to_status ?? ev.contractor_response ?? ev.status ?? '').toUpperCase()
}

/** A case gets one of these only after its category and department are confirmed. */
const PAST_TRIAGE = ['ASSIGNED', 'IN_PROGRESS', 'RESOLUTION_PENDING_REVIEW', 'RESOLVED', 'CLOSED', 'REOPENED']

export function classifyEventToStation(ev: SharedDomainEvent): StationId | null {
  const type = ev.event_type.toLowerCase()
  if (type === 'citizen_contractor_confirmed') return 'assignment_notice'
  if (type === 'citizen_completed') return 'citizen_notification'
  if (ev.source_group === 'group2_approval') {
    return !ev.payload?.action_type || ev.payload.action_type === 'VERIFY_RESOLUTION' ? 'officer_approval' : null
  }
  if (/evidence_(approved|rejected)/.test(type)) return 'officer_approval'
  if (ev.source_group === 'group3_agent') {
    return /^agent\.execution\.|^grievance\.(classification_|routing_reviewed$)/.test(type) ? 'ai_understanding' : null
  }
  const status = transition(ev)
  if (type === 'grievance.status_changed') {
    const sentBack = ['REOPENED', 'RESOLUTION_PENDING_REVIEW'].includes(String(ev.payload?.from_status))
    return ['ASSIGNED', 'IN_PROGRESS'].includes(status) && !sentBack ? 'ai_understanding' : null
  }
  if (type === 'whatsapp_dispatch') return ev.payload?.flow === 'contractor_coordination' ? 'contractor_comms' : null
  if (type === 'contractor.assignment.updated') {
    if (status === 'COMPLETION_SUBMITTED') return 'evidence_verification'
    if (['IN_PROGRESS', 'ON_HOLD', 'COMPLETED', 'OVERDUE'].includes(status)) return 'field_ops'
  }
  if (type === 'contractor.assignment.timeout' && ev.payload?.to_status === 'OVERDUE') return 'field_ops'
  if (/work_started|fieldwork/.test(type)) return 'field_ops'
  if (/evidence_submitted|completion_submitted/.test(type)) return 'evidence_verification'
  if (/assignment[._](accepted|declined|rejected|timeout)|acknowledgement.received|confirmation_expired/.test(type)
    || ['ACCEPTED', 'DECLINED', 'REJECTED', 'TIMEOUT', 'EXPIRED'].includes(status)) return 'contractor_comms'
  if (/assignment_dispatch|phone_fallback|invite_sent|acknowledgement.requested/.test(type)) return 'contractor_comms'
  if (/discover|reassigned|assignment[._](created|updated)/.test(type)) return 'contractor_discovery'
  return null
}

// Contractor replies belong to the communications history but have a separate model.
export function workflowStage(ev: SharedDomainEvent): StationId | null {
  const id = classifyEventToStation(ev)
  if (id === 'contractor_comms' && (/accepted|declined|rejected|timeout|expired|acknowledgement.received/i.test(ev.event_type)
    || ['ACCEPTED', 'DECLINED', 'REJECTED', 'TIMEOUT', 'EXPIRED'].includes(transition(ev)))) return 'acceptance'
  return id
}

function eventState(ev: SharedDomainEvent, id: StationId): StationState {
  const status = id === 'acceptance' ? transition(ev) : (ev.delivery_status || transition(ev)).toUpperCase()
  const type = ev.event_type.toLowerCase()
  if (/FAIL|REJECT|DECLIN|TIMEOUT|EXPIRED|OVERDUE|CANCEL|DENIED/.test(status)
    || /failed|declined|rejected|timeout|expired/.test(type)) return 'failed'
  if (id === 'contractor_comms' || id === 'assignment_notice' || id === 'citizen_notification') {
    if (status === 'DELIVERED' || status === 'READ') return 'completed'
    if (status === 'SENT') return 'processing'
    return 'waiting'
  }
  if (id === 'acceptance') return status === 'ACCEPTED' || type.endsWith('accepted') ? 'completed' : 'waiting'
  if (id === 'officer_approval') return ['APPROVED', 'EXECUTED'].includes(status) || type.endsWith('evidence_approved') ? 'completed' : 'review_required'
  if (type === 'grievance.classification_needs_review') return 'review_required'
  if (/^grievance\.(classification_validated|routing_reviewed|status_changed)$/.test(type)) return 'completed'
  if (id === 'evidence_verification') return 'completed'
  if (id === 'contractor_discovery' && (ev.contractor_id || ev.assignment_id)) return 'completed'
  if (status === 'COMPLETED' || type === 'agent.execution.completed') return 'completed'
  if (status === 'ON_HOLD' || status.includes('PENDING')) return 'waiting'
  return 'processing'
}

/** Track confirmed completions across overlapping polls, including status updates to an existing event. */
export function trackWorkflowCompletions() {
  let activeCase: string | null = null
  let inReplay = false
  const seen = new Set<string>()

  return (caseId: string | null, events: readonly SharedDomainEvent[], replaying: boolean): StationId[] => {
    const baseline = caseId !== activeCase || replaying || inReplay
    if (caseId !== activeCase) seen.clear()
    activeCase = caseId
    inReplay = replaying
    if (!caseId) return []

    const completed = new Set<StationId>()
    for (const event of events) {
      if (event.grievance_id !== caseId) continue
      const stage = workflowStage(event)
      if (!stage || eventState(event, stage) !== 'completed') continue
      const key = JSON.stringify([stage, event.event_type, event.event_id])
      if (seen.has(key)) continue
      seen.add(key)
      if (!baseline) completed.add(stage)
    }
    return [...completed]
  }
}

export function hasRejectionOrReassignment(events: SharedDomainEvent[]): boolean {
  for (const ev of [...events].reverse()) {
    const stage = workflowStage(ev)
    if (stage === 'acceptance') return eventState(ev, stage) === 'failed'
    if (stage === 'contractor_discovery') return Boolean(ev.payload?.previous_work_order_id) || /reassigned/i.test(ev.event_type) || transition(ev) === 'REASSIGNED'
  }
  return false
}

export function deriveStationStates(
  events: SharedDomainEvent[],
  canonicalStatus?: string | null,
) {
  const map = {} as Record<StationId, StationRuntimeState>
  for (const meta of WORKFLOW_STATIONS) {
    map[meta.id] = {
      meta,
      state: 'idle',
      eventCount: 0,
      lastEventAt: null,
      lastSummary: 'No recorded events for this station yet.',
      events: [],
      deliveryStatus: null,
      contractorResponse: null,
    }
  }

  for (const ev of events) {
    const sid = workflowStage(ev)
    if (!sid) continue
    const bucket = map[sid]
    bucket.events.push(ev)
    bucket.eventCount += 1
    bucket.lastEventAt = ev.occurred_at
    bucket.deliveryStatus = ev.delivery_status
    bucket.contractorResponse = sid === 'acceptance' ? ev.contractor_response : null

    bucket.state = eventState(ev, sid)
    if (sid === 'acceptance' && bucket.state === 'failed') {
      map.contractor_comms.state = 'waiting'
      map.contractor_comms.contractorResponse = ev.contractor_response
      map.contractor_comms.lastSummary = 'Contractor response requires follow-up.'
    }
    if (sid === 'acceptance' && bucket.state === 'completed') {
      map.contractor_comms.contractorResponse = ev.contractor_response
    }


    const summaryRaw = ev.payload?.summary
    bucket.lastSummary =
      typeof summaryRaw === 'string' && summaryRaw.trim()
        ? summaryRaw
        : `${ev.event_type} (${ev.status || 'recorded'})`
  }

  // Older cases can lack the event for this step, but their status shows that it was taken.
  if (map.ai_understanding.state === 'idle' && canonicalStatus && PAST_TRIAGE.includes(canonicalStatus)) {
    map.ai_understanding.state = 'completed'
    map.ai_understanding.lastSummary = 'Category and department confirmed.'
  }

  // Retain the intake lookup for consumers of the original mapper.
  const intake = {
    state: canonicalStatus ? 'completed' : 'idle',
    status: canonicalStatus ?? null,
  }
  return { ...map, intake }
}

export const STATE_VISUALS: Record<
  StationState,
  { label: string; colorHex: number; badgeClass: string; icon: string }
> = {
  idle: {
    label: 'Idle',
    colorHex: 0x94a3b8,
    badgeClass: 'border-[var(--ls-divider)] bg-[var(--ls-surface-subtle)] text-[var(--ls-muted)]',
    icon: '○',
  },
  processing: {
    label: 'In progress',
    colorHex: 0x06b6d4,
    badgeClass: 'border-cyan-300 bg-cyan-50 text-cyan-800',
    icon: '◎',
  },
  completed: {
    label: 'Completed',
    colorHex: 0x206444,
    badgeClass: 'border-emerald-300 bg-emerald-50 text-emerald-800',
    icon: '✓',
  },
  waiting: {
    label: 'Waiting / Retry',
    colorHex: 0xd97706,
    badgeClass: 'border-amber-300 bg-amber-50 text-amber-800',
    icon: '◷',
  },
  failed: {
    label: 'Failed',
    colorHex: 0xa52a32,
    badgeClass: 'border-red-300 bg-red-50 text-red-800',
    icon: '!',
  },
  review_required: {
    label: 'Human Review',
    colorHex: 0xd9822b,
    badgeClass: 'border-amber-400 bg-amber-50 text-amber-900',
    icon: '◆',
  },
  escalated: {
    label: 'Escalated',
    colorHex: 0xdc2626,
    badgeClass: 'border-red-400 bg-red-100 text-red-900',
    icon: '▲',
  },
}
