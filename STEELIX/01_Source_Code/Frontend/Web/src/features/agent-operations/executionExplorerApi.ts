import { getCurrentAccessToken } from '../../services/authService'
import { extractApiErrorDetail } from '../../utils/apiError'

const API_BASE = `${((import.meta.env.VITE_API_BASE_URL as string | undefined)?.trim() ?? '').replace(/\/+$/, '')}/api/v1`

async function getAuthHeaders(): Promise<Record<string, string>> {
  const token = await getCurrentAccessToken()
  if (!token) throw new Error('Authentication session expired. Please sign in again.')
  return {
    Authorization: `Bearer ${token}`,
    'Content-Type': 'application/json',
  }
}

export interface ExecutionListItem {
  run_id: string
  run_source: 'workflow_run' | 'department_ai_run'
  execution_type: 'grievance' | 'standalone'
  workflow_name: string
  run_kind: string
  status: string
  outcome: string
  department_id: string | null
  department_code: string | null
  department_name: string | null
  employee_id: string | null
  employee_name: string | null
  revision_number: number | null
  grievance_id: string | null
  tracking_ref: string | null
  is_sensitive: boolean
  identity_hiding: boolean
  is_synthetic: boolean
  model_provider: string | null
  model_name: string | null
  classification_confidence?: number | null
  steps_used: number | null
  tool_calls_used: number | null
  duration_ms: number | null
  attempt_count: number
  event_count: number
  pending_approvals: number
  error_code: string | null
  started_at: string | null
  completed_at: string | null
  created_at: string
  child_runs_count: number
}

export interface ExecutionListResponse {
  items: ExecutionListItem[]
  total_count: number
  grievance_runs_count: number
  standalone_runs_count: number
  limit: number
  offset: number
}

export interface ExecutionTimelineEvent {
  seq_id: number
  event_id: string
  event_type: string
  actor_kind: string
  actor_id: string
  correlation_id: string
  causation_id: string | null
  occurred_at: string
  duration_ms: number | null
  status: string | null
  is_retry: boolean
  classification_confidence?: number | null
  safe_payload: Record<string, unknown>
}

export interface ExecutionGraphNode {
  id: string
  kind:
    | 'workflow'
    | 'agent'
    | 'tool'
    | 'approval'
    | 'job'
    | 'retry'
    | 'checkpoint'
    | 'field_task'
    | 'communication'
  label: string
  subtitle: string | null
  status: string
  actor_kind: string | null
  timestamp: string | null
  duration_ms: number | null
  detail: string | null
}

export interface ExecutionGraphEdge {
  source: string
  target: string
  label: string | null
  edge_kind: 'causal' | 'retry' | 'delegation' | 'approval'
}

export interface ExecutionApprovalSummary {
  approval_id: string
  action_type: string
  tool_name: string
  status: string
  rationale: string | null
  created_at: string
  decided_at: string | null
}

export interface ExecutionChildRunSummary {
  run_id: string
  run_kind: string
  department_code: string | null
  department_name: string | null
  employee_name: string | null
  revision_number: number | null
  status: string
  model_provider: string | null
  model_name: string | null
  steps_used: number
  tool_calls_used: number
  duration_ms: number | null
  error_code: string | null
  started_at: string | null
  completed_at: string | null
}

export interface ExecutionReportSummary {
  objective: string
  findings: string[]
  evidence_refs: string[]
  proposed_actions: string[]
  executed_actions: string[]
  approvals_summary: string[]
  result: string
  elapsed_ms: number | null
  limitations: string[]
}

export interface ExecutionDetailResponse {
  run: ExecutionListItem
  child_runs: ExecutionChildRunSummary[]
  timeline: ExecutionTimelineEvent[]
  graph_nodes: ExecutionGraphNode[]
  graph_edges: ExecutionGraphEdge[]
  approvals: ExecutionApprovalSummary[]
  field_tasks?: Array<{
    id: string
    workflow_state: string
    priority: string
    action_required: string
    owner_role: string
    needs_recipient_review: boolean
    continuation_job_id: string | null
    created_at: string | null
    completed_at: string | null
    communications: Array<{
      id: string
      direction: string
      delivery_status: string
      interpretation: string | null
      quarantine_reason: string | null
      contact_provenance: string | null
      created_at: string | null
      sent_at: string | null
    }>
  }>
  decision_summaries: Array<{
    event_type: string
    occurred_at: string | null
    actor_kind: string
    summary: string
  }>
  policy_checks: Array<{
    event_type: string
    status: string
    detail: string
  }>
  missing_telemetry: string[]
  report: ExecutionReportSummary
  share_eligible: boolean
  share_block_reason: string | null
}

export async function fetchExecutions(params: {
  department_id?: string
  execution_type?: 'all' | 'grievance' | 'standalone'
  outcome?: string
  search?: string
  limit?: number
  offset?: number
}): Promise<ExecutionListResponse> {
  const headers = await getAuthHeaders()
  const q = new URLSearchParams()
  if (params.department_id) q.set('department_id', params.department_id)
  if (params.execution_type && params.execution_type !== 'all') {
    q.set('execution_type', params.execution_type)
  }
  if (params.outcome && params.outcome !== 'all') q.set('outcome', params.outcome)
  if (params.search?.trim()) q.set('search', params.search.trim())
  q.set('limit', String(params.limit ?? 25))
  q.set('offset', String(params.offset ?? 0))

  const res = await fetch(`${API_BASE}/admin/ai/executions?${q.toString()}`, { headers })
  if (!res.ok) {
    const body = await res.json().catch(() => null)
    throw new Error(extractApiErrorDetail(body, `Failed to load executions (${res.status})`))
  }
  return (await res.json()) as ExecutionListResponse
}

export async function fetchExecutionDetail(runId: string): Promise<ExecutionDetailResponse> {
  const headers = await getAuthHeaders()
  const res = await fetch(`${API_BASE}/admin/ai/executions/${encodeURIComponent(runId)}`, {
    headers,
  })
  if (!res.ok) {
    const body = await res.json().catch(() => null)
    throw new Error(extractApiErrorDetail(body, `Failed to load execution ${runId} (${res.status})`))
  }
  return (await res.json()) as ExecutionDetailResponse
}

export async function createExecutionShare(
  runId: string,
  payload: { title: string; expires_in_minutes: number },
): Promise<{
  share_token: string
  viewer_path: string
  public_path: string
  expires_at: string
  included_events: number
  is_synthetic: boolean
  storage: string
}> {
  const headers = await getAuthHeaders()
  const res = await fetch(`${API_BASE}/admin/ai/executions/${encodeURIComponent(runId)}/share`, {
    method: 'POST',
    headers,
    body: JSON.stringify(payload),
  })
  if (!res.ok) {
    const body = await res.json().catch(() => null)
    throw new Error(extractApiErrorDetail(body, `Unable to publish trace share (${res.status})`))
  }
  return (await res.json()) as {
    share_token: string
    viewer_path: string
    public_path: string
    expires_at: string
    included_events: number
    is_synthetic: boolean
    storage: string
  }
}
