export type InterventionKind =
  | 'pending_approval'
  | 'failed_investigation'
  | 'blocked_investigation'
  | 'employee_unavailable'
  | 'responsibility_conflict'
  | 'review_required'

export interface InterventionInboxItem {
  item_id: string
  kind: InterventionKind
  grievance_ref: string | null
  department_code: string | null
  department_name: string | null
  responsible_agent: string
  reason: string
  required_decision: string
  status: string
  urgency: 'CRITICAL' | 'HIGH' | 'MEDIUM' | 'LOW'
  approval_id: string | null
  work_item_id: string | null
  created_at: string | null
  deadline_at: string | null
  permitted_actions: string[]
}

export interface InterventionInboxResponse {
  items: InterventionInboxItem[]
  total_count: number
  pending_approvals_count: number
  failed_count: number
  blocked_count: number
}

export interface AgentAnalyticsResponse {
  data_available: boolean
  department_filter: string | null
  active_investigations: number
  completed_investigations: number
  failed_investigations: number
  waiting_approval_investigations: number
  pending_approvals: number
  active_assignments: number
  total_tool_calls: number
  failed_tool_calls: number
  tool_failure_rate: number | null
  avg_duration_ms: number | null
  workflow_jobs_pending: number
  workflow_jobs_failed: number
  workflow_jobs_dead_letter: number
  department_workload: Record<string, number>
  unavailable_metrics: string[]
}

export interface SanitizedTraceEvent {
  call_id?: string
  tool_name: string
  step?: number
  duration_ms?: number
  allowed: boolean
  policy_outcome: string
  visibility: 'public'
  summary: string
  run_id: string
  correlation_id?: string
}

export interface SanitizedTraceProjectionResponse {
  visibility: 'public_sanitized'
  external_publication_enabled: false
  events: SanitizedTraceEvent[]
  omitted_restricted_count: number
}
