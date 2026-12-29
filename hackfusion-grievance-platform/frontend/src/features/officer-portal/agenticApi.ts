import { featureAuthFetch } from '../sharedAuthFetch'
import { extractApiErrorDetail } from '../../utils/apiError'

export type SourceGroup = 'group2_approval' | 'group3_agent' | 'group4_work_order'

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
