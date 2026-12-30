import type {
  LegalHoldListResponse,
  LegalHoldRequest,
  LegalHoldResponse,
  RetentionExecutionRequest,
  RetentionExecutionResponse,
  RetentionPoliciesListResponse,
  RetentionSimulationRequest,
  RetentionSimulationResponse,
  StagedCleanupExecutionResponse,
} from './types'

import { extractApiErrorDetail } from '../../utils/apiError'
import { API_V1_BASE, featureAuthFetch as authFetch } from '../sharedAuthFetch'

const API_BASE = API_V1_BASE

export async function fetchRetentionPolicies(): Promise<RetentionPoliciesListResponse> {
  const res = await authFetch(`${API_BASE}/retention/policies`)
  if (!res.ok) {
    const errorData = await res.json().catch(() => ({}))
    throw new Error(extractApiErrorDetail(errorData, `Failed to fetch retention policies (${res.status})`))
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
    throw new Error(extractApiErrorDetail(errorData, `Simulation failed (${res.status})`))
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
    throw new Error(extractApiErrorDetail(errorData, `Execution failed (${res.status})`))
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
    throw new Error(extractApiErrorDetail(errorData, `Legal hold failed (${res.status})`))
  }
  return res.json()
}

export async function fetchLegalHolds(
  includeReleased = false
): Promise<LegalHoldListResponse> {
  const qs = includeReleased ? '?include_released=true' : ''
  const res = await authFetch(`${API_BASE}/retention/legal-holds${qs}`)
  if (!res.ok) {
    const errorData = await res.json().catch(() => ({}))
    throw new Error(extractApiErrorDetail(errorData, `Failed to load legal holds (${res.status})`))
  }
  return res.json()
}

export async function triggerStagedEvidenceCleanup(): Promise<StagedCleanupExecutionResponse> {
  const res = await authFetch(`${API_BASE}/retention/cleanup-staged`, {
    method: 'POST',
  })
  if (!res.ok) {
    const errorData = await res.json().catch(() => ({}))
    throw new Error(extractApiErrorDetail(errorData, `Staged cleanup failed (${res.status})`))
  }
  return res.json()
}
