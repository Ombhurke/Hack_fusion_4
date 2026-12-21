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

export interface PredictiveIntelligenceResponse {
  data_available: boolean
  sample_size: number
  time_window: { from: string; to: string } | null
  department_filter: string | null
  recurring_categories: Array<{ category_id: string; observed_frequency: number }>
  safe_locality_clusters: Array<{
    department_code: string
    department_name: string
    locality: string
    observed_frequency: number
    recommended_next_investigation: string
  }>
  avg_resolution_days_by_department: Record<
    string,
    { avg_resolution_days: number; sample_size: number; sufficient_sample: boolean }
  >
  min_cell_threshold?: number
  limitations: string
}

export type FeedbackKind =
  | 'helpful'
  | 'unhelpful'
  | 'incorrect_classification'
  | 'incorrect_recommendation'
  | 'missing_information'
  | 'unsupported_claim'
  | 'incorrect_source'

export interface PlaygroundPreviewResponse {
  sandbox_mode: true
  label: string
  department_code: string
  department_name: string
  employee_name: string
  language: string
  investigation_objective: string
  tool_selection_preview: string[]
  approval_gated_tools: string[]
  historical_reference_preview: Array<{
    grievance_id: string
    category_id: string
    score: number
    retrieval_mode: string
    is_authoritative_policy: false
  }>
  side_effects_blocked: string[]
  mode?: 'preview' | 'live_model_sandbox'
  model_provider?: string
  model_name?: string
  model_response?: string | null
  duration_ms?: number
  provider_available?: boolean
  error_summary?: string
}
