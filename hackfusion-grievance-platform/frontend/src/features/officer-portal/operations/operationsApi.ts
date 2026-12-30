import { extractApiErrorDetail } from '../../../utils/apiError'
import { featureAuthFetch } from '../../sharedAuthFetch'
import type { SharedDomainEvent } from '../agenticApi'

export type Severity = 'LOW' | 'MEDIUM' | 'HIGH' | 'CRITICAL'
export type SyncStatus = 'live' | 'delayed' | 'stale' | 'unavailable' | 'failed'
export type IncidentStatus = 'OPEN' | 'ACKNOWLEDGED' | 'RECOVERY_REQUESTED' | 'ESCALATED' | 'RESOLVED'
export type RecoveryOperation = 'RETRY_JOB' | 'STOP_JOB' | 'PAUSE_CHANNEL' | 'LOWER_CONCURRENCY'
export type IncidentOperation = 'ACKNOWLEDGE' | RecoveryOperation | 'ESCALATE' | 'RESOLVE'
export const EVENT_CATEGORIES = [
  'grievance', 'ai_execution', 'tool', 'contractor', 'work_order',
  'communication', 'evidence', 'approval', 'community', 'incident',
] as const
export type EventCategory = (typeof EVENT_CATEGORIES)[number]

export interface OperationsEvent extends SharedDomainEvent {
  category: EventCategory
  severity: Severity | null
  tracking_ref: string | null
  department_id: string | null
  workflow_id: string | null
  source_table: string
}

export interface Incident {
  incident_id: string
  dedup_key: string
  category: string
  severity: Severity
  status: IncidentStatus
  title: string
  grievance_id: string | null
  tracking_ref: string | null
  department_id: string | null
  department_name: string | null
  workflow_id: string | null
  work_order_id: string | null
  source_table: string
  source_record_id: string
  source_event: string
  detected_at: string
  last_successful_activity_at: string | null
  evidence: { label: string; value: string }[]
  recommended_action: string
  authority_level: 1 | 2 | 3
  recovery_operation: RecoveryOperation | null
  recovery_target_id: string | null
  condition_active: boolean
  /** 0 when not escalated, 2 is the highest. */
  escalation_level: number
  review_due_at: string | null
  assigned_reviewer_role: string | null
  human_intervention_required: boolean
  recorded: boolean
  history: {
    sequence: number
    event_type: string
    occurred_at: string
    actor_kind: string
    status: IncidentStatus
    note: string | null
    operation: string | null
    outcome: string | null
    audit_reference: string | null
  }[]
}

export interface IncidentList {
  generated_at: string
  total: number
  items: Incident[]
  unavailable_sources: string[]
  scope_truncated: boolean
}

export interface IncidentActionResult {
  operation: IncidentOperation
  target: string
  occurred_at: string
  audit_reference: string | null
  message: string
  next_step_path: string | null
  escalation_packet?: Record<string, unknown> | null
}

export interface Overview {
  generated_at: string
  scope: 'platform_admin' | 'department_staff'
  metrics: { key: string; label: string; value: number | null; source: string; status: SyncStatus }[]
  channels: {
    channel: string
    status: SyncStatus
    note: string
    last_success_at: string | null
    last_failure_at: string | null
    uncertain_count: number
  }[]
  contractors: {
    contractor_id: string
    name: string
    active_work_orders: number
    overdue_work_orders: number
    capacity: number | null
  }[]
  sources: { source: string; status: SyncStatus; last_record_at: string | null; note: string }[]
  scope_truncated: boolean
}

export interface Briefing {
  generated_at: string
  summary: string[]
  bottlenecks: { label: string; count: number; oldest_at: string | null; incident_ids: string[] }[]
  sla_risks: {
    grievance_id: string
    tracking_ref: string
    priority: string
    risk: 'HIGH' | 'CRITICAL'
    remaining_hours: number
    factors: string[]
  }[]
  sla_unknown_count: number
  recommendations: {
    rank: number
    incident_id: string
    title: string
    action: string
    authority_level: 1 | 2 | 3
    score: number
    score_factors: string[]
  }[]
  unavailable_sources: string[]
}

export interface AnalyticMetric {
  key: string
  label: string
  value: number | null
  unit: 'percent' | 'hours' | 'minutes' | 'count' | 'per_run'
  denominator: number
  denominator_label: string
  note: string | null
  breakdown: Record<string, unknown>[]
}

export interface MetricsReport {
  generated_at: string
  period_start: string
  period_end: string
  period_days: number
  metrics: AnalyticMetric[]
  unavailable_sources: string[]
  scope_truncated: boolean
}

export interface TimelinePage {
  generated_at: string
  order: 'newest_first' | 'oldest_first'
  events: OperationsEvent[]
  next_cursor: string | null
  has_more: boolean
  unavailable_sources: string[]
  scope_truncated: boolean
}

export interface TimelineQuery {
  grievance?: string
  department_id?: string
  event_type?: string
  category?: string
  status?: string
  severity?: string
  correlation_id?: string
  workflow_id?: string
  date_from?: string
  date_to?: string
  before?: string
  after?: string
  limit?: number
}

export interface ExecutionStage {
  order: number
  key: string
  label: string
  state: 'recorded' | 'in_progress' | 'failed' | 'no_record'
  first_at: string | null
  last_at: string | null
  event_ids: string[]
}

export interface ExecutionTrace {
  execution_id: string
  kind: 'ai_run' | 'workflow_job'
  workflow_id: string | null
  department_name: string | null
  employee_name: string | null
  event_type: string
  tool_names: string[]
  started_at: string | null
  completed_at: string | null
  duration_ms: number | null
  result: string
  retry_count: number
  error_code: string | null
  error_detail: string | null
  correlation_id: string | null
  authorization_context: string
}

export interface ToolReceipt {
  tool_name: string
  call_id: string
  execution_id: string
  invoked_at: string
  result_at: string | null
  operation_category: 'read_only' | 'state_changing'
  result_status: 'started' | 'succeeded' | 'denied' | 'failed' | 'uncertain'
  error_detail: string | null
  retry_history: string[]
  authorization_status: string
}

export interface Execution {
  generated_at: string
  grievance_id: string
  tracking_ref: string
  status: string
  stages: ExecutionStage[]
  traces: ExecutionTrace[]
  receipts: ToolReceipt[]
  events: OperationsEvent[]
  history_truncated: boolean
  unavailable_sources: string[]
}

/** The exact place that the citizen confirmed. Never sent for a sensitive or identity-hidden case. */
export interface CityPosition { latitude: number; longitude: number; accuracy_metres: number | null }

export interface CityCase {
  grievance_id: string
  tracking_ref: string
  title: string
  category_id: string
  category_name: string
  department_id: string
  department_name: string
  priority: string
  status: string
  is_sensitive: boolean
  area_label: string | null
  taluka: string | null
  policy_version: string | null
  /** Set only for a link that a person confirmed. */
  shared_incident_id: string | null
  location_basis: 'confirmed_point' | 'assignment_location' | 'area_only' | 'unavailable'
  position: CityPosition | null
  sla_due_at: string | null
  created_at: string
  updated_at: string
  contractor: {
    name: string
    organization: string | null
    response: string
    work_order_id: string | null
    work_order_number: string | null
    work_order_status: string | null
    visit_date: string | null
    resolution_deadline: string | null
  } | null
  evidence: {
    citizen_attachments: number
    completion_items: number
    pending_review: number
    approved: number
    rejected: number
    last_submitted_at: string | null
  }
  pending_approvals: number
  incident_severity: Severity | null
  incident_count: number
  next_permitted_action: string
  recent_events: OperationsEvent[]
}

export interface City {
  generated_at: string
  total_in_scope: number
  returned: number
  grievances: CityCase[]
  unavailable_sources: string[]
  scope_truncated: boolean
}

/** Carries the HTTP status so the feed can stop retrying when access is refused. */
export class OperationsApiError extends Error {
  status: number
  constructor(message: string, status: number) {
    super(message)
    this.status = status
  }
}

const BASE = '/officer/operations'

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await featureAuthFetch(`${BASE}${path}`, init)
  if (!res.ok) {
    const body = await res.json().catch(() => null)
    throw new OperationsApiError(extractApiErrorDetail(body, `Request failed (${res.status})`), res.status)
  }
  return (await res.json()) as T
}

export const fetchCity = (signal?: AbortSignal) => request<City>('/city', { signal })
export const fetchOverview = (signal?: AbortSignal) => request<Overview>('/overview', { signal })
export const fetchIncidents = (signal?: AbortSignal) => request<IncidentList>('/incidents', { signal })
export const fetchBriefing = (signal?: AbortSignal) => request<Briefing>('/briefing', { signal })
export const fetchMetrics = (days: number, signal?: AbortSignal) =>
  request<MetricsReport>(`/metrics?period_days=${days}`, { signal })
export const fetchExecution = (ref: string, signal?: AbortSignal) =>
  request<Execution>(`/grievances/${encodeURIComponent(ref)}/execution`, { signal })

export function fetchTimeline(query: TimelineQuery, signal?: AbortSignal) {
  const params = new URLSearchParams()
  for (const [key, value] of Object.entries(query)) if (value) params.set(key, String(value))
  return request<TimelinePage>(`/timeline?${params}`, { signal })
}

export const runIncidentAction = (incidentId: string, operation: IncidentOperation, reason: string) =>
  request<IncidentActionResult>(`/incidents/${encodeURIComponent(incidentId)}/actions`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ operation, reason }),
  })

export interface ReconcileResult {
  detected: number
  updated: number
  reopened: number
  resolved: number
  unchanged: number
  auto_resolution_skipped: boolean
}
export const reconcileIncidents = () => request<ReconcileResult>('/incidents/reconcile', { method: 'POST' })

const post = <T,>(path: string, body: unknown) =>
  request<T>(path, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })

export type ControlTarget = 'EMAIL' | 'WHATSAPP' | 'VOICE' | 'AI_JOBS'
export interface ControlRequest {
  operation: 'PAUSE_CHANNEL' | 'LOWER_CONCURRENCY' | 'LIFT'
  target: ControlTarget
  reason: string
  minutes?: number
  concurrency_limit?: number
}
export interface ControlList {
  generated_at: string
  items: {
    target: ControlTarget
    operation: 'PAUSE_CHANNEL' | 'LOWER_CONCURRENCY'
    concurrency_limit: number | null
    started_at: string
    expires_at: string
    reason: string
    audit_reference: string | null
  }[]
  may_change: boolean
  configured_concurrency: number
}
export const fetchControls = (signal?: AbortSignal) => request<ControlList>('/controls', { signal })
export const changeControl = (body: ControlRequest) => post<{ message: string; expires_at: string | null }>('/controls', body)

/** The bounds of the AI employee settings. The server checks them again. */
export const LIMIT_BOUNDS = {
  max_steps_per_run: [1, 25], max_tool_calls_per_run: [1, 50], max_daily_runs: [1, 5000],
  max_tokens_per_run: [512, 64000], timeout_seconds: [5, 300],
} as const
export type LimitName = keyof typeof LIMIT_BOUNDS
export interface ConfigChanges {
  model_name?: string
  instructions?: string
  remove_tools?: string[]
  limits?: Partial<Record<LimitName, number>>
}
export interface ConfigProposal {
  proposal_id: string
  department_id: string
  department_name: string | null
  status: 'PENDING' | 'APPROVED' | 'REJECTED' | 'FAILED' | 'ROLLED_BACK'
  reason: string
  differences: { field: string; before: string; after: string }[]
  previous_revision: number | null
  published_revision: number | null
  proposed_at: string
  decided_at: string | null
  decision_note: string | null
}
export interface ConfigEmployee {
  department_id: string
  department_name: string
  employee_name: string
  model_provider: string
  model_name: string
  instructions: string
  tools: string[]
  limits: Partial<Record<LimitName, number>>
  draft_version: number
  published_revision: number | null
}
export interface ProposalList {
  generated_at: string
  items: ConfigProposal[]
  employees: ConfigEmployee[]
  may_propose: boolean
  may_decide: boolean
}
export const fetchProposals = (signal?: AbortSignal) => request<ProposalList>('/config-proposals', { signal })
export const createProposal = (body: { department_id: string; changes: ConfigChanges; reason: string }) => post<ConfigProposal>('/config-proposals', body)
export const decideProposal = (id: string, decision: 'approve' | 'reject' | 'rollback', reason: string) =>
  post<ConfigProposal>(`/config-proposals/${encodeURIComponent(id)}/decision`, { decision, reason })

export interface CostReport {
  generated_at: string
  period_start: string
  period_days: number
  items: { key: string; label: string; value: number | null; unit: string; limit: number | null; note: string }[]
  unavailable_sources: string[]
}
export const fetchCosts = (days: number, signal?: AbortSignal) => request<CostReport>(`/costs?period_days=${days}`, { signal })
