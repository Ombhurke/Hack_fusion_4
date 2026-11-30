import type {
  LegalHoldRequest,
  LegalHoldResponse,
  RetentionExecutionRequest,
  RetentionExecutionResponse,
  RetentionPoliciesListResponse,
  RetentionSimulationRequest,
  RetentionSimulationResponse,
} from './types'

const API_BASE = '/api/v1'

async function authFetch(url: string, options: RequestInit = {}): Promise<Response> {
  const token = localStorage.getItem('loksuno_token') ?? ''
  const headers = new Headers(options.headers || {})
  if (token) {
    headers.set('Authorization', `Bearer ${token}`)
  }
  return fetch(url, { ...options, headers })
}

export async function fetchRetentionPolicies(): Promise<RetentionPoliciesListResponse> {
  const res = await authFetch(`${API_BASE}/retention/policies`)
  if (!res.ok) {
    const errorData = await res.json().catch(() => ({}))
    throw new Error(errorData.detail || `Failed to fetch retention policies (${res.status})`)
  }
  return res.json()
}

export async function simulateRetentionRun(
  payload: RetentionSimulationRequest
): Promise<RetentionSimulationResponse> {
  const res = await authFetch(`${API_BASE}/retention/simulate`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })
  if (!res.ok) {
    const errorData = await res.json().catch(() => ({}))
    throw new Error(errorData.detail || `Simulation failed (${res.status})`)
  }
  return res.json()
}

export async function executeRetentionRun(
  payload: RetentionExecutionRequest
): Promise<RetentionExecutionResponse> {
  const res = await authFetch(`${API_BASE}/retention/execute`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })
  if (!res.ok) {
    const errorData = await res.json().catch(() => ({}))
    throw new Error(errorData.detail || `Execution failed (${res.status})`)
  }
  return res.json()
}

export async function placeLegalHold(
  payload: LegalHoldRequest
): Promise<LegalHoldResponse> {
  const res = await authFetch(`${API_BASE}/retention/legal-hold`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })
  if (!res.ok) {
    const errorData = await res.json().catch(() => ({}))
    throw new Error(errorData.detail || `Legal hold failed (${res.status})`)
  }
  return res.json()
}
