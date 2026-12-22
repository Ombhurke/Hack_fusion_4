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
    const body = (await resp.json().catch(() => null)) as { detail?: string } | null
    throw new Error(body?.detail || `Request failed (${resp.status})`)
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

export interface DemoTraceShareMeta {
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

export function publishDemoTrace(payload: {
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
  return requestAgentOps('/admin/traces/publish-demo', { method: 'POST', body: payload })
}

export function listDemoTraceShares(
  signal?: AbortSignal,
): Promise<{ shares: DemoTraceShareMeta[] }> {
  return requestAgentOps('/admin/traces/shares', { signal })
}

export async function revokeDemoTraceShare(shareToken: string): Promise<void> {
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
    const body = (await resp.json().catch(() => null)) as { detail?: string } | null
    throw new Error(body?.detail || `Failed to revoke share (${resp.status})`)
  }
}

export interface DepartmentReadinessReport {
  total_official_departments: number
  operational_count: number
  unconfigured_count: number
  departments: Array<{
    department_code: string
    department_name: string
    department_exists: boolean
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
