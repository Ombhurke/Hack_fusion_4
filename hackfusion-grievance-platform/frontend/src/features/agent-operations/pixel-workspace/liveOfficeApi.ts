import { getCurrentAccessToken } from '../../../services/authService'
import { extractApiErrorDetail } from '../../../utils/apiError'

const API_BASE = `${((import.meta.env.VITE_API_BASE_URL as string | undefined)?.trim() ?? '').replace(/\/+$/, '')}/api/v1`

export type CapabilityAvailability = 'ready' | 'not_configured' | 'not_available' | 'degraded'

export type StationId =
  | 'intake'
  | 'evidence'
  | 'memory'
  | 'contacts'
  | 'field_ops'
  | 'comms'
  | 'queue'
  | 'feedback'
  | 'officer_review'
  | 'avatar'

export type WorkerFreshness = 'active' | 'idle' | 'stale' | 'offline' | 'unknown'

export interface CapabilityAdapterDescriptor {
  capability_id: string
  station_id: StationId
  label: string
  contract_version: string
  availability: CapabilityAvailability
  reason: string | null
  channel: string | null
  provider: string | null
}

export interface ProviderNeutralCommunicationRecord {
  record_id: string
  case_id: string | null
  tracking_ref: string | null
  department_id: string
  epoch: number | null
  dispatch_id: string | null
  work_order_id: string | null
  attempt: number | null
  channel: string
  provider: string
  direction: 'outbound' | 'inbound' | 'draft'
  message_id: string | null
  receipt_id: string | null
  status: string
  timestamp: string | null
  sent_at: string | null
  recipient_masked: string | null
  subject: string | null
  assessment_ref: string | null
  interpretation: string | null
  interpretation_summary: string | null
  attachment_refs: string[]
  blocker: string | null
  next_wake_condition: string | null
  source_table: string
}

export interface LiveOfficeDepartmentOption {
  department_id: string
  department_code: string
  department_name: string
  service_scope: string | null
  is_active: boolean
  employee_name: string | null
  employee_status: string
  active_revision_number: number | null
  grievance_count: number
  active_task_count: number
  waiting_count: number
  officer_review_count: number
}

export interface LiveOfficeDepartmentsResponse {
  items: LiveOfficeDepartmentOption[]
  snapshot_watermark: string
}

export interface LiveOfficeGrievanceRow {
  case_id: string
  tracking_ref: string
  title: string
  priority: string
  canonical_status: string
  workflow_phase: string | null
  workflow_status: string | null
  epoch: number | null
  worker_job_state: string | null
  activity_label: string
  station_id: StationId
  sla_due_at: string | null
  is_sensitive: boolean
  identity_hiding: boolean
  updated_at: string | null
}

export interface LiveOfficeStationSummary {
  station_id: StationId
  label: string
  availability: CapabilityAvailability
  unavailable_reason: string | null
  active_count: number
  queue_count: number
  waiting_count: number
  history_count: number
  archived_count: number
  is_employee_here: boolean
  current_activity_label: string
  active_tracking_ref: string | null
  capabilities: CapabilityAdapterDescriptor[]
}

export interface LiveOfficeActiveTask {
  job_id: string
  job_type: string
  case_id: string | null
  tracking_ref: string | null
  station_id: StationId
  activity_label: string
  worker_job_state: string
  lease_owner: string | null
  heartbeat_at: string | null
  lease_until: string | null
  attempt_count: number
  started_at: string | null
}

export interface LiveOfficeActivityStripItem {
  event_id: string
  timestamp: string
  station_id: StationId
  activity_label: string
  actor_kind: string
  tracking_ref: string | null
  case_id: string | null
  run_id: string | null
  status: string | null
  summary: string
  source_table: string
  source_id: string
}

export interface LiveOfficeEmployeeState {
  employee_id: string | null
  employee_name: string
  status: string
  model_provider: string | null
  model_name: string | null
  active_revision_id: string | null
  active_revision_number: number | null
  worker_freshness: WorkerFreshness
  daemon_heartbeat_available: boolean
  last_heartbeat_at: string | null
  heartbeat_age_seconds: number | null
  last_job_activity_at: string | null
  job_activity_age_seconds: number | null
  current_station_id: StationId
  current_activity_label: string
  current_case_id: string | null
  current_tracking_ref: string | null
  active_tasks: LiveOfficeActiveTask[]
  instrumentation_note: string | null
}

export interface LiveOfficeCounts {
  total_grievances: number
  active_tasks: number
  queued_jobs: number
  deferred_retry_jobs: number
  failed_or_dlq_jobs: number
  closed_case_failed_jobs: number
  waiting_cases: number
  armed_waits: number
  officer_review_cases: number
  pending_approvals: number
  trusted_memories: number
  pending_memories: number
  active_knowledge_docs: number
}

export interface LiveOfficeSnapshotResponse {
  department_id: string
  department_code: string
  department_name: string
  service_scope: string | null
  employee: LiveOfficeEmployeeState
  counts: LiveOfficeCounts
  stations: LiveOfficeStationSummary[]
  capabilities: CapabilityAdapterDescriptor[]
  grievances: LiveOfficeGrievanceRow[]
  grievances_total: number
  recent_activity: LiveOfficeActivityStripItem[]
  snapshot_watermark: string
  read_only: boolean
}

export interface StationLiveEntry {
  item_id: string
  title: string
  case_id: string | null
  tracking_ref: string | null
  canonical_status: string | null
  workflow_phase: string | null
  epoch: number | null
  worker_job_state: string | null
  activity_label: string
  status: string
  started_at: string | null
  updated_at: string | null
  blocker: string | null
  source_table: string
  source_id: string
  link_path: string | null
  metadata: Record<string, unknown>
}

export interface StationDecisionEntry {
  decision_id: string
  case_id: string | null
  tracking_ref: string | null
  explanation: string
  summary_excerpt: string | null
  is_markdown: boolean
  evidence_summary: string | null
  source_refs: string[]
  uncertainty: string | null
  policy_result: string | null
  recommended_next_action: string | null
  timestamp: string | null
  source_table: string
  source_id: string
  link_path: string | null
}

export interface StationQueueEntry {
  item_id: string
  kind: string
  title: string
  case_id: string | null
  tracking_ref: string | null
  priority: string | null
  status: string
  dependency: string | null
  attempt_count: number
  next_wake_at: string | null
  sla_due_at: string | null
  blocker: string | null
  is_archived: boolean
  canonical_status: string | null
  source_table: string
  source_id: string
}

export interface StationHistoryEntry {
  event_id: string
  action: string
  status: string
  case_id: string | null
  tracking_ref: string | null
  actor_kind: string
  timestamp: string | null
  duration_ms: number | null
  summary: string
  tool_name: string | null
  call_id: string | null
  is_tool_receipt: boolean
  source_table: string
  source_id: string
  link_path: string | null
}

export interface StationDetailResponse {
  department_id: string
  department_code: string
  station_id: StationId
  label: string
  availability: CapabilityAvailability
  unavailable_reason: string | null
  capabilities: CapabilityAdapterDescriptor[]
  live: StationLiveEntry[]
  decisions: StationDecisionEntry[]
  queue: StationQueueEntry[]
  history: StationHistoryEntry[]
  communications: ProviderNeutralCommunicationRecord[]
  history_total: number
  limit: number
  offset: number
  snapshot_watermark: string
  read_only: boolean
}

export interface DigitalTwinEvent {
  event_id: string
  timestamp: string
  epoch: number | null
  execution_group: string
  station_id: StationId
  activity_label: string
  category:
    | 'status'
    | 'workflow'
    | 'investigation'
    | 'tool'
    | 'memory'
    | 'evidence'
    | 'assignment'
    | 'schedule'
    | 'communication'
    | 'approval'
    | 'consultation'
    | 'notification'
    | 'job'
    | 'wait'
    | 'work_order'
    | 'audit'
  actor_kind: string
  status: string
  title: string
  summary: string
  memory_kind: 'recall' | 'proposal' | 'approved' | 'other' | null
  memory_review_status: string | null
  retrieved_count: number | null
  tool_name: string | null
  call_id: string | null
  is_tool_receipt: boolean
  source_table: string
  source_id: string
  duration_ms: number | null
  source_refs: string[]
  link_path: string | null
  is_replay_safe: boolean
}

export interface CaseEpochGroup {
  epoch: number | null
  label: string
  event_count: number
  first_at: string | null
  last_at: string | null
}

export interface CaseTimelineResponse {
  department_id: string
  department_code: string
  case_id: string
  tracking_ref: string
  title: string
  priority: string
  canonical_status: string
  workflow_phase: string | null
  workflow_status: string | null
  epoch: number | null
  worker_job_state: string | null
  activity_label: string
  sla_due_at: string | null
  is_sensitive: boolean
  identity_hiding: boolean
  effective_citizen_outcome: string | null
  epoch_groups: CaseEpochGroup[]
  events: DigitalTwinEvent[]
  events_total: number
  latest_cursor: string | null
  has_more: boolean
  truncated_sources: string[]
  active_wait_summary: string | null
  communications: ProviderNeutralCommunicationRecord[]
  snapshot_watermark: string
  read_only: boolean
  missing_instrumentation: string[]
}

async function requestLiveOffice<T>(path: string, signal?: AbortSignal): Promise<T> {
  const token = await getCurrentAccessToken()
  if (!token) {
    throw new Error('Authentication session expired. Please sign in again.')
  }
  const resp = await fetch(`${API_BASE}${path}`, {
    method: 'GET',
    headers: {
      Authorization: `Bearer ${token}`,
      Accept: 'application/json',
    },
    signal,
  })
  if (!resp.ok) {
    const body = await resp.json().catch(() => null)
    throw new Error(extractApiErrorDetail(body, `Request failed (${resp.status})`))
  }
  return (await resp.json()) as T
}

export function fetchLiveOfficeDepartments(
  signal?: AbortSignal,
): Promise<LiveOfficeDepartmentsResponse> {
  return requestLiveOffice('/admin/live-office/departments', signal)
}

export function fetchLiveOfficeSnapshot(
  departmentId: string,
  params: { search?: string; status?: string; limit?: number } = {},
  signal?: AbortSignal,
): Promise<LiveOfficeSnapshotResponse> {
  const qs = new URLSearchParams()
  if (params.search?.trim()) qs.set('search', params.search.trim())
  if (params.status && params.status !== 'all') qs.set('status', params.status)
  if (params.limit) qs.set('limit', String(params.limit))
  const suffix = qs.toString() ? `?${qs.toString()}` : ''
  return requestLiveOffice(
    `/admin/live-office/departments/${encodeURIComponent(departmentId)}${suffix}`,
    signal,
  )
}

export function fetchLiveOfficeStationDetail(
  departmentId: string,
  stationId: StationId,
  params: { caseId?: string | null; limit?: number; offset?: number } = {},
  signal?: AbortSignal,
): Promise<StationDetailResponse> {
  const qs = new URLSearchParams()
  if (params.caseId) qs.set('case_id', params.caseId)
  qs.set('limit', String(params.limit ?? 20))
  qs.set('offset', String(params.offset ?? 0))
  return requestLiveOffice(
    `/admin/live-office/departments/${encodeURIComponent(departmentId)}/stations/${encodeURIComponent(stationId)}?${qs.toString()}`,
    signal,
  )
}

export function fetchLiveOfficeCaseTimeline(
  departmentId: string,
  caseId: string,
  optionsOrSignal?: AbortSignal | { afterCursor?: string | null; limit?: number; signal?: AbortSignal },
): Promise<CaseTimelineResponse> {
  const isSignal = optionsOrSignal && 'aborted' in optionsOrSignal
  const signal = isSignal ? optionsOrSignal : optionsOrSignal?.signal
  const qs = new URLSearchParams()
  if (!isSignal && optionsOrSignal?.afterCursor) {
    qs.set('after_cursor', optionsOrSignal.afterCursor)
  }
  if (!isSignal && optionsOrSignal?.limit) {
    qs.set('limit', String(optionsOrSignal.limit))
  }
  const suffix = qs.toString() ? `?${qs.toString()}` : ''
  return requestLiveOffice(
    `/admin/live-office/departments/${encodeURIComponent(departmentId)}/cases/${encodeURIComponent(caseId)}/timeline${suffix}`,
    signal,
  )
}
