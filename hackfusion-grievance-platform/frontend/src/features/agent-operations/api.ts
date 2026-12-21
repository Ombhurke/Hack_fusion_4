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
