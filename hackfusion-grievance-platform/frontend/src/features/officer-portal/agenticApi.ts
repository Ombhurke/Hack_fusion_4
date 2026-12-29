import type { ContractorWorkspaceResponse } from '../contractor-portal/contractorApi'
import { featureAuthFetch } from '../sharedAuthFetch'
import { extractApiErrorDetail } from '../../utils/apiError'

export type SourceGroup =
  | 'group2_approval'
  | 'group3_agent'
  | 'group4_work_order'
  | 'core_grievance'
  | 'manager_agent'

export interface SharedDomainEvent {
  event_id: string
  event_type: string
  event_version: string
  occurred_at: string
  correlation_id: string
  grievance_id: string
  work_order_id: string | null
  assignment_id: string | null
  contractor_id: string | null
  status: string | null
  /** Strictly separate from contractor acceptance! */
  delivery_status: string | null
  contractor_response: string | null
  source_group: SourceGroup
  payload: Record<string, unknown>
}

export interface UnifiedTimelineResponse {
  grievance_id: string
  tracking_ref: string
  total_events: number
  events: SharedDomainEvent[]
  data_available: boolean
  unavailable_reason: string | null
}

export interface IntegrationSubsystemStatus {
  subsystem: string
  status: 'operational' | 'configured_unverified' | 'not_configured' | 'unavailable'
  note: string
}

export interface IntegrationReadinessResponse {
  subsystems: IntegrationSubsystemStatus[]
  delivery_vs_acceptance_separated: true
  duplicate_tables_created: false
}

async function fetchJson<T>(path: string, signal?: AbortSignal): Promise<T> {
  const res = await featureAuthFetch(path, { signal })
  if (!res.ok) {
    const errPayload = await res.json().catch(() => null)
    throw new Error(extractApiErrorDetail(errPayload, `Request failed (${res.status})`))
  }
  return (await res.json()) as T
}

export function fetchUnifiedTimeline(
  grievanceRefOrId: string,
  signal?: AbortSignal,
): Promise<UnifiedTimelineResponse> {
  return fetchJson<UnifiedTimelineResponse>(
    `/officer/ai/unified-timeline/${encodeURIComponent(grievanceRefOrId)}`,
    signal,
  )
}

export function fetchIntegrationStatus(
  signal?: AbortSignal,
): Promise<IntegrationReadinessResponse> {
  return fetchJson<IntegrationReadinessResponse>('/officer/ai/integration-status', signal)
}

export function deduplicateAndSortEvents(events: SharedDomainEvent[]): SharedDomainEvent[] {
  const seen = new Set<string>()
  const out: SharedDomainEvent[] = []
  for (const ev of events) {
    const key = `${ev.event_id}::${ev.event_type}`
    if (seen.has(key)) continue
    seen.add(key)
    out.push(ev)
  }
  out.sort((a, b) => new Date(a.occurred_at).getTime() - new Date(b.occurred_at).getTime())
  return out
}

// Project only persisted milestones. Contact details and message bodies stay out of the timeline.
export function contractorMilestones(workspace: ContractorWorkspaceResponse, grievanceId: string, timeline: SharedDomainEvent[]): SharedDomainEvent[] {
  const events: SharedDomainEvent[] = []
  for (const assignment of workspace.assignments) {
    if (assignment.grievance_id !== grievanceId) continue
    const base = {
      event_version: '1.0',
      correlation_id: assignment.id,
      grievance_id: grievanceId,
      assignment_id: assignment.id,
      contractor_id: assignment.contractor_contact_id,
      work_order_id: null,
      source_group: 'group4_work_order' as const,
      contractor_response: null,
      delivery_status: null,
      payload: {},
    }
    const linked = timeline.filter((event) => event.assignment_id === assignment.id)
    function record(type: string, time: string, status: string, response: string | null = null) {
      events.push({
        ...base, event_id: assignment.id, event_type: type, occurred_at: time,
        status, contractor_response: response,
      })
    }
    if (!linked.some((event) => event.event_type === 'contractor.assignment.created' || event.payload?.previous_work_order_id)) {
      record(assignment.reassigned_from_id ? 'contractor.reassigned' : 'contractor.assignment_created', assignment.created_at, 'ASSIGNED')
    }
    if (assignment.confirmed_at && !linked.some((event) => /assignment[.](accepted|declined)|acknowledgement.received/.test(event.event_type))) {
      if (assignment.assignment_status === 'REJECTED') {
        record('contractor.assignment_rejected', assignment.confirmed_at, 'REJECTED', 'REJECTED')
      } else if (['ACCEPTED', 'IN_PROGRESS', 'COMPLETED'].includes(assignment.assignment_status)) {
        record('contractor.assignment_accepted', assignment.confirmed_at, 'ACCEPTED', 'ACCEPTED')
      }
    }
    if (assignment.started_at && !linked.some((event) => event.contractor_response === 'IN_PROGRESS')) {
      record('contractor.work_started', assignment.started_at, 'IN_PROGRESS')
    }
    for (const log of assignment.communications) {
      if (log.grievance_id !== grievanceId || log.assignment_id !== assignment.id) continue
      const allowed = log.audience === 'CITIZEN'
        ? ['CITIZEN_CONTRACTOR_CONFIRMED', 'CITIZEN_COMPLETED']
        : log.audience === 'CONTRACTOR' ? ['ASSIGNMENT_DISPATCH', 'PHONE_FALLBACK'] : []
      if (!allowed.includes(log.event_stage)) continue
      events.push({
        ...base, event_id: log.id, event_type: log.event_stage, occurred_at: log.attempted_at,
        status: log.delivery_status, delivery_status: log.delivery_status,
        payload: { channel: log.channel, audience: log.audience },
      })
    }
    for (const proof of assignment.evidence) {
      if (proof.grievance_id !== grievanceId || proof.assignment_id !== assignment.id) continue
      events.push({
        ...base, event_id: proof.id, event_type: 'completion_evidence_submitted',
        occurred_at: proof.submitted_at, status: 'SUBMITTED',
      })
      if (proof.reviewed_at && ['APPROVED', 'REJECTED'].includes(proof.verification_status)) {
        events.push({
          ...base, event_id: proof.id, event_type: 'contractor.evidence_' + proof.verification_status.toLowerCase(),
          occurred_at: proof.reviewed_at, status: proof.verification_status,
        })
      }
    }
  }
  return events
}
