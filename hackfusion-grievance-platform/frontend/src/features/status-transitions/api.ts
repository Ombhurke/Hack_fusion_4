import { getCurrentAccessToken } from '../../services/authService'
import { LokSunoApiError } from '../../services/loksunoApi'
import type { AllowedTransitionsResponse, TransitionResponse } from './types'

const API_BASE_URL = (
  (import.meta.env.VITE_API_BASE_URL as string | undefined)?.trim() || 'http://127.0.0.1:8000'
).replace(/\/+$/, '')

async function requestJson<T>(path: string, init: RequestInit = {}): Promise<T> {
  const token = await getCurrentAccessToken()
  if (!token) throw new LokSunoApiError(401, 'Session expired')

  const headers = new Headers(init.headers)
  headers.set('Authorization', `Bearer ${token}`)
  if (init.body && !headers.has('Content-Type')) {
    headers.set('Content-Type', 'application/json')
  }

  const response = await fetch(`${API_BASE_URL}${path}`, { ...init, headers })
  if (!response.ok) {
    let detail = 'Transition request failed'
    try {
      const payload = (await response.json()) as { detail?: string }
      if (typeof payload.detail === 'string' && payload.detail.trim()) detail = payload.detail
    } catch {
      // ignore non-json
    }
    throw new LokSunoApiError(response.status, detail)
  }
  return (await response.json()) as T
}

export function fetchAllowedTransitions(refOrId: string): Promise<AllowedTransitionsResponse> {
  return requestJson<AllowedTransitionsResponse>(
    `/api/v1/officer/grievances/${encodeURIComponent(refOrId)}/allowed-transitions`,
  )
}

export interface ClosureProofVerificationResult {
  grievance_id: string
  attachment_id: string
  verification_status:
    | 'VERIFIED_ONSITE'
    | 'FLAGGED_OFFSITE'
    | 'FLAGGED_STALE_PHOTO'
    | 'MISSING_EXIF_METADATA'
  distance_meters: number | null
  captured_at: string | null
  requires_supervisor_review: boolean
  exif_stripped: boolean
  summary: string
}

export async function uploadClosureProof(
  refOrId: string,
  file: File,
): Promise<ClosureProofVerificationResult> {
  const token = await getCurrentAccessToken()
  if (!token) throw new LokSunoApiError(401, 'Session expired')

  const formData = new FormData()
  formData.append('file', file)

  const response = await fetch(
    `${API_BASE_URL}/api/v1/officer/grievances/${encodeURIComponent(refOrId)}/closure-proof`,
    {
      method: 'POST',
      headers: { Authorization: `Bearer ${token}` },
      body: formData,
    },
  )
  if (!response.ok) {
    let detail = 'Closure proof upload failed'
    try {
      const payload = (await response.json()) as { detail?: string }
      if (typeof payload.detail === 'string' && payload.detail.trim()) detail = payload.detail
    } catch {
      // ignore non-json
    }
    throw new LokSunoApiError(response.status, detail)
  }
  return (await response.json()) as ClosureProofVerificationResult
}

export function commitStatusTransition(
  refOrId: string,
  payload: {
    to_status: string
    reason_code?: string
    safe_note?: string
    expected_version?: number
  },
): Promise<TransitionResponse> {
  return requestJson<TransitionResponse>(
    `/api/v1/officer/grievances/${encodeURIComponent(refOrId)}/status`,
    {
      method: 'POST',
      body: JSON.stringify(payload),
    },
  )
}
