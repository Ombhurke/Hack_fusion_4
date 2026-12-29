import type { SharedDomainEvent } from './agenticApi'

export type StationId =
  | 'intake'
  | 'ai_understanding'
  | 'department_routing'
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
  { id: 'intake', order: 1, label: 'Grievance Intake Hub', shortLabel: 'Intake', role: 'Citizen report & metadata', pos: [-6.4, 0, -2.6], accent: '#1d5b79' },
  { id: 'ai_understanding', order: 2, label: 'AI Understanding Center', shortLabel: 'AI Analysis', role: 'Classification & sensitivity', pos: [-3.4, 0, -3.2], accent: '#0e7490' },
  { id: 'department_routing', order: 3, label: 'Department Routing Hub', shortLabel: 'Routing', role: 'Policy & SLA assignment', pos: [0.0, 0, -2.8], accent: '#1d5b79' },
  { id: 'contractor_discovery', order: 4, label: 'Contractor Discovery Center', shortLabel: 'Discovery', role: 'Proximity & skill match', pos: [3.4, 0, -2.4], accent: '#0e7490' },
  { id: 'contractor_comms', order: 5, label: 'Contractor Communication Hub', shortLabel: 'Comms', role: 'Email · WhatsApp · Call', pos: [5.4, 0, 0.8], accent: '#0891b2' },
  { id: 'field_ops', order: 6, label: 'Field Operations Zone', shortLabel: 'Fieldwork', role: 'Accepted repair execution', pos: [2.2, 0, 2.8], accent: '#1d5b79' },
  { id: 'evidence_verification', order: 7, label: 'Evidence Verification Center', shortLabel: 'Evidence', role: 'Photo, GPS & EXIF proof', pos: [-1.4, 0, 2.9], accent: '#0e7490' },
  { id: 'officer_approval', order: 8, label: 'Officer Approval Center', shortLabel: 'Officer Gate', role: 'Authoritative human review', pos: [-4.4, 0, 1.8], accent: '#8a5415' },
  { id: 'citizen_notification', order: 9, label: 'Citizen Notification Center', shortLabel: 'Citizen', role: 'Updates & verified closure', pos: [-6.6, 0, 0.2], accent: '#206444' },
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

function classifyEventToStation(ev: SharedDomainEvent): StationId {
  const t = ev.event_type.toLowerCase()
  if (ev.source_group === 'group2_approval' || t.includes('approval') || t.includes('verified')) {
    return 'officer_approval'
  }
  if (t.includes('evidence') || t.includes('photo') || t.includes('exif')) {
    return 'evidence_verification'
  }
  if (t.includes('notify') || t.includes('notification') || t.includes('closed') || t.includes('resolved')) {
    return 'citizen_notification'
  }
  if (t.includes('work_started') || t.includes('field') || t.includes('in_progress')) {
    return 'field_ops'
  }
  if (
    t.includes('email') ||
    t.includes('whatsapp') ||
    t.includes('call') ||
    t.includes('invite') ||
    t.includes('comm') ||
    t.includes('rejected') ||
    t.includes('accepted') ||
    ev.delivery_status !== null ||
    ev.contractor_response !== null
  ) {
    return 'contractor_comms'
  }
  if (t.includes('discover') || t.includes('assignment_created') || t.includes('work_order') || t.includes('contractor')) {
    return 'contractor_discovery'
  }
  if (t.includes('rout') || t.includes('department') || t.includes('sla')) {
    return 'department_routing'
  }
  if (ev.source_group === 'group3_agent' || t.includes('ai') || t.includes('agent') || t.includes('classif')) {
    return 'ai_understanding'
  }
  return 'intake'
}

export function deriveStationStates(
  events: SharedDomainEvent[],
  canonicalStatus?: string | null,
): Record<StationId, StationRuntimeState> {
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
    const sid = classifyEventToStation(ev)
    const bucket = map[sid]
    bucket.events.push(ev)
    bucket.eventCount += 1
    bucket.lastEventAt = ev.occurred_at
    if (ev.delivery_status) bucket.deliveryStatus = ev.delivery_status
    if (ev.contractor_response) bucket.contractorResponse = ev.contractor_response

    const statusLower = (ev.status || '').toLowerCase()
    const typeLower = ev.event_type.toLowerCase()
    if (typeLower.includes('fail') || statusLower.includes('fail') || statusLower.includes('reject')) {
      bucket.state = sid === 'contractor_comms' ? 'waiting' : 'failed'
    } else if (typeLower.includes('escalat') || statusLower.includes('escalat')) {
      bucket.state = 'escalated'
    } else if (statusLower.includes('pending') || statusLower.includes('waiting') || statusLower.includes('review')) {
      bucket.state = 'review_required'
    } else if (statusLower.includes('running') || statusLower.includes('progress')) {
      bucket.state = 'processing'
    } else {
      bucket.state = 'completed'
    }

    const summaryRaw = ev.payload?.summary
    bucket.lastSummary =
      typeof summaryRaw === 'string' && summaryRaw.trim()
        ? summaryRaw
        : `${ev.event_type} (${ev.status || 'recorded'})`
  }

  // Honest baseline illumination for the intake station when a real grievance record is selected
  if (canonicalStatus) {
    const statusUp = canonicalStatus.toUpperCase()
    if (map.intake.eventCount === 0) {
      map.intake.state = 'completed'
      map.intake.lastSummary = `Grievance record active (status: ${canonicalStatus}).`
    }
    if (
      (statusUp === 'PENDING_REVIEW' || statusUp === 'AWAITING_VERIFICATION') &&
      map.officer_approval.state === 'idle'
    ) {
      map.officer_approval.state = 'review_required'
      map.officer_approval.lastSummary = `Case is currently ${canonicalStatus.replace(/_/g, ' ')} — officer decision required.`
    }
    if (statusUp === 'IN_PROGRESS' && map.field_ops.state === 'idle') {
      map.field_ops.state = 'processing'
      map.field_ops.lastSummary = 'Grievance is marked IN_PROGRESS.'
    }
    if ((statusUp === 'RESOLVED' || statusUp === 'CLOSED') && map.citizen_notification.state === 'idle') {
      map.citizen_notification.state = 'completed'
      map.citizen_notification.lastSummary = `Grievance reached ${canonicalStatus}.`
    }
  }

  return map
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
    label: 'Processing',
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
