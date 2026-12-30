import { extractApiErrorDetail } from '../../utils/apiError'
import { getCurrentAccessToken } from '../../services/authService'
import type {
  AgentAnalyticsResponse,
  FeedbackKind,
  InterventionInboxResponse,
  PlaygroundPreviewResponse,
  PredictiveIntelligenceResponse,
  SanitizedTraceProjectionResponse,
} from './types'

const API_BASE = ((import.meta.env.VITE_API_BASE_URL as string | undefined)?.trim() ?? '').replace(
  /\/+$/,
  '',
)

async function requestAgentOps<T>(
  path: string,
  options: { method?: 'GET' | 'POST'; body?: unknown; signal?: AbortSignal } = {},
): Promise<T> {
  const token = await getCurrentAccessToken()
  if (!token) {
    throw new Error('Authentication session expired. Please sign in again.')
  }
  const resp = await fetch(`${API_BASE}/api/v1${path}`, {
    method: options.method ?? 'GET',
    headers: {
      Authorization: `Bearer ${token}`,
      'Content-Type': 'application/json',
    },
    body: options.body !== undefined ? JSON.stringify(options.body) : undefined,
    signal: options.signal,
  })
  if (!resp.ok) {
    const body = await resp.json().catch(() => null)
    throw new Error(extractApiErrorDetail(body, `Request failed (${resp.status})`))
  }
  return (await resp.json()) as T
}

export function fetchInterventionInbox(
  params: { departmentId?: string; kind?: string; statusFilter?: string } = {},
  signal?: AbortSignal,
): Promise<InterventionInboxResponse> {
  const qs = new URLSearchParams()
  if (params.departmentId) qs.set('department_id', params.departmentId)
  if (params.kind && params.kind !== 'all') qs.set('kind', params.kind)
  if (params.statusFilter && params.statusFilter !== 'all') {
    qs.set('status_filter', params.statusFilter)
  }
  const suffix = qs.toString() ? `?${qs.toString()}` : ''
  return requestAgentOps<InterventionInboxResponse>(`/officer/ai/interventions${suffix}`, { signal })
}

export interface AgentRegistryEntry {
  agent_id: string
  agent_name: string
  description: string
  category: string
  department_code: string | null
  department_name: string | null
  status: string
  enabled: boolean
  health: 'healthy' | 'degraded' | 'idle' | 'disabled' | 'unknown'
  permissions: string[]
  total_executions: number
  completed_executions: number
  failed_executions: number
  running_executions: number
  waiting_approval_executions: number
  last_execution_at: string | null
}

export interface AgentCapabilityEntry {
  capability_id: string
  name: string
  status: 'operational' | 'unavailable_missing_config' | 'planned'
  module_ref: string
  note: string
}

export interface AgentEventContract {
  event_name: string
  producer: string
  correlation_fields: string[]
  description: string
}

export interface AgentRegistryResponse {
  agents: AgentRegistryEntry[]
  total_registered: number
  active_count: number
  disabled_count: number
  degraded_count: number
  capabilities: AgentCapabilityEntry[]
  event_contracts: AgentEventContract[]
  data_available: boolean
  unavailable_reason: string | null
}

export function fetchAgentRegistry(signal?: AbortSignal): Promise<AgentRegistryResponse> {
  return requestAgentOps<AgentRegistryResponse>('/officer/ai/registry', { signal })
}

export function fetchAgentAnalytics(
  departmentId?: string,
  signal?: AbortSignal,
): Promise<AgentAnalyticsResponse> {
  const qs = departmentId ? `?department_id=${encodeURIComponent(departmentId)}` : ''
  return requestAgentOps<AgentAnalyticsResponse>(`/officer/ai/analytics${qs}`, { signal })
}

export function fetchSanitizedTraces(
  signal?: AbortSignal,
): Promise<SanitizedTraceProjectionResponse> {
  return requestAgentOps<SanitizedTraceProjectionResponse>('/officer/ai/traces/sanitized', {
    signal,
  })
}

export function fetchPredictiveIntelligence(
  departmentId?: string,
  signal?: AbortSignal,
): Promise<PredictiveIntelligenceResponse> {
  const qs = departmentId ? `?department_id=${encodeURIComponent(departmentId)}` : ''
  return requestAgentOps<PredictiveIntelligenceResponse>(`/officer/ai/intelligence${qs}`, {
    signal,
  })
}

export function submitAgentFeedback(payload: {
  department_id: string
  recommendation_id: string
  kind: FeedbackKind
  comment: string
  rejection_reason?: string
}): Promise<{ feedback_id: string; status: string; auto_applied: boolean }> {
  return requestAgentOps('/officer/ai/feedback', { method: 'POST', body: payload })
}

export function runPlaygroundPreview(payload: {
  department_code: string
  employee_name: string
  synthetic_complaint: string
  language: string
  investigation_objective?: string
  instructions?: string
  permitted_tools?: string[]
  require_approval_for_writes?: boolean
}): Promise<PlaygroundPreviewResponse> {
  return requestAgentOps<PlaygroundPreviewResponse>('/admin/department-ai/playground', {
    method: 'POST',
    body: payload,
  })
}

export function runPlaygroundLiveTest(payload: {
  department_code: string
  employee_name: string
  synthetic_complaint: string
  language: string
  investigation_objective?: string
  instructions?: string
  permitted_tools?: string[]
  require_approval_for_writes?: boolean
}): Promise<PlaygroundPreviewResponse> {
  return requestAgentOps<PlaygroundPreviewResponse>('/admin/department-ai/playground/live', {
    method: 'POST',
    body: payload,
  })
}

export interface PublishedTraceMeta {
  share_token: string
  viewer_path: string
  title: string
  department_name?: string | null
  published_at: string
  expires_at: string
  revoked: boolean
  expired: boolean
  included_events: number
  omitted_restricted_count: number
}

export function publishExecutionTrace(payload: {
  run_id: string
  title: string
  expires_in_minutes?: number
}): Promise<{
  share_token: string
  viewer_path: string
  public_path: string
  expires_at: string
  included_events: number
  omitted_restricted_count: number
}> {
  return requestAgentOps('/admin/traces/publish', { method: 'POST', body: payload })
}

export function listPublishedTraces(
  signal?: AbortSignal,
): Promise<{ shares: PublishedTraceMeta[] }> {
  return requestAgentOps('/admin/traces/shares', { signal })
}

export async function revokePublishedTrace(shareToken: string): Promise<void> {
  const token = await getCurrentAccessToken()
  if (!token) {
    throw new Error('Authentication session expired. Please sign in again.')
  }
  const resp = await fetch(
    `${API_BASE}/api/v1/admin/traces/${encodeURIComponent(shareToken)}`,
    {
      method: 'DELETE',
      headers: { Authorization: `Bearer ${token}` },
    },
  )
  if (!resp.ok) {
    const body = await resp.json().catch(() => null)
    throw new Error(extractApiErrorDetail(body, `Failed to revoke share (${resp.status})`))
  }
}

export interface DepartmentReadinessReport {
  total_official_departments: number
  operational_count: number
  ai_scope_count?: number
  human_operated_count?: number
  unconfigured_count: number
  departments: Array<{
    department_code: string
    department_name: string
    department_exists: boolean
    ai_scope?: boolean
    scope_mode?: string | null
    permitted_tool_count?: number
    indexed_source_count?: number
    case_lookup_permitted?: boolean
    knowledge_lookup_permitted?: boolean
    readiness_state?: 'ai_operational' | 'ai_incomplete' | 'ai_unavailable' | 'human_operated'
    employee_configured: boolean
    employee_active: boolean
    published_revision_available: boolean
    operational: boolean
    missing_requirements: string[]
  }>
}

export function fetchDepartmentAiReadiness(
  signal?: AbortSignal,
): Promise<DepartmentReadinessReport> {
  return requestAgentOps<DepartmentReadinessReport>('/admin/department-ai/readiness', { signal })
}

export interface ApprovedMemoryRecord {
  id: string
  category: string
  memory_type?: string
  trust_tier: string
  review_status?: string
  review_reason?: string | null
  proposal_source?: string
  tracking_ref?: string | null
  pinned_epoch?: number | null
  content: string
  source_ref: string
  is_sensitive: boolean
  retrieval_count?: number
  last_retrieved_at?: string | null
  expires_at?: string | null
  revoked_at?: string | null
  conflict_group_id?: string | null
  created_at: string | null
}

export interface MemoryExplorerResponse {
  department_code: string
  employee_scope?: {
    employee_name: string | null
    status: string
    active_revision_id: string | null
    active_revision_number: number | null
  }
  status_counts?: Record<string, number>
  total: number
  limit: number
  offset: number
  items: ApprovedMemoryRecord[]
  pending_workflows?: Array<{
    thread_id: string
    tracking_ref: string
    checkpoint_cursor: string
    status: string
    epoch: number
    updated_at: string | null
  }>
}

export function fetchApprovedAgentMemory(
  departmentId: string,
  signal?: AbortSignal,
): Promise<{ department_code: string; items: ApprovedMemoryRecord[]; count: number }> {
  return requestAgentOps(
    `/officer/ai/memory?department_id=${encodeURIComponent(departmentId)}`,
    { signal },
  )
}

export function fetchAdminMemoryExplorer(
  params: {
    departmentId: string
    reviewStatus?: string
    search?: string
    limit?: number
    offset?: number
  },
  signal?: AbortSignal,
): Promise<MemoryExplorerResponse> {
  const qs = new URLSearchParams()
  qs.set('department_id', params.departmentId)
  if (params.reviewStatus && params.reviewStatus !== 'all') {
    qs.set('review_status', params.reviewStatus)
  }
  if (params.search && params.search.trim()) {
    qs.set('search', params.search.trim())
  }
  qs.set('limit', String(params.limit ?? 15))
  qs.set('offset', String(params.offset ?? 0))
  return requestAgentOps<MemoryExplorerResponse>(`/admin/ai/memory?${qs.toString()}`, { signal })
}

export function reviewAdminMemoryRecord(payload: {
  memoryId: string
  departmentId: string
  decision: 'approve' | 'reject' | 'revoke'
  reason: string
  promoteToInstruction?: boolean
}): Promise<{
  memory_id: string
  department_code: string
  decision: string
  review_status: string
  trust_tier: string
  receipt_id: string
}> {
  return requestAgentOps(
    `/admin/ai/memory/${encodeURIComponent(payload.memoryId)}/review`,
    {
      method: 'POST',
      body: {
        department_id: payload.departmentId,
        decision: payload.decision,
        reason: payload.reason,
        promote_to_instruction: Boolean(payload.promoteToInstruction),
      },
    },
  )
}

export function revokeApprovedAgentMemory(
  memoryId: string,
  departmentId: string,
): Promise<{ memory_id: string; revoked: boolean }> {
  return requestAgentOps(`/officer/ai/memory/${encodeURIComponent(memoryId)}/revoke`, {
    method: 'POST',
    body: { department_id: departmentId },
  })
}

export interface DepartmentOnboardingTemplate {
  department_code: string
  department_name: string
  service_scope: string
  already_configured: boolean
  suggested_employee_name: string
  suggested_purpose: string
  suggested_instructions: string
  suggested_read_tools: string[]
  suggested_proposal_tools: string[]
  require_human_approval_for_writes: boolean
  privacy_restrictions: string[]
  supported_languages: string[]
  auto_created: false
  auto_published: false
}

export function fetchDepartmentOnboardingTemplates(
  signal?: AbortSignal,
): Promise<{
  total_official_departments: number
  already_configured_count: number
  missing_count: number
  templates: DepartmentOnboardingTemplate[]
}> {
  return requestAgentOps('/admin/department-ai/onboarding-templates', { signal })
}
