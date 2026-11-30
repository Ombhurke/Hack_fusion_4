import type {
  AnonymisedGrievanceProjection,
  BatchSafeExportRequest,
  BatchSafeExportResponse,
  DisclosureAudience,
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

export async function fetchAnonymisedGrievance(
  refOrId: string,
  audience: DisclosureAudience = 'PUBLIC'
): Promise<AnonymisedGrievanceProjection> {
  const res = await authFetch(
    `${API_BASE}/privacy/anonymised-grievance/${encodeURIComponent(refOrId)}?audience=${audience}`
  )
  if (!res.ok) {
    const errorData = await res.json().catch(() => ({}))
    throw new Error(errorData.detail || `Failed to fetch anonymised projection (${res.status})`)
  }
  return res.json()
}

export async function exportSafeBatch(
  payload: BatchSafeExportRequest
): Promise<BatchSafeExportResponse> {
  const res = await authFetch(`${API_BASE}/privacy/project-safe-export`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })
  if (!res.ok) {
    const errorData = await res.json().catch(() => ({}))
    throw new Error(errorData.detail || `Failed to export safe batch (${res.status})`)
  }
  return res.json()
}
