import type { HistoricalStateReconstruction, OperationalReplayResponse } from './types'

const API_BASE = '/api/v1'

async function authFetch(url: string, options: RequestInit = {}): Promise<Response> {
  const token = localStorage.getItem('loksuno_token') ?? ''
  const headers = new Headers(options.headers || {})
  if (token) {
    headers.set('Authorization', `Bearer ${token}`)
  }
  return fetch(url, { ...options, headers })
}

export async function fetchOperationalTimeline(
  grievanceId: string
): Promise<OperationalReplayResponse> {
  const res = await authFetch(`${API_BASE}/replay/timeline/${grievanceId}`)
  if (!res.ok) {
    const errorData = await res.json().catch(() => ({}))
    throw new Error(errorData.detail || `Failed to fetch timeline (${res.status})`)
  }
  return res.json()
}

export async function fetchHistoricalState(
  grievanceId: string,
  asOf: string
): Promise<HistoricalStateReconstruction> {
  const res = await authFetch(
    `${API_BASE}/replay/state/${grievanceId}?as_of=${encodeURIComponent(asOf)}`
  )
  if (!res.ok) {
    const errorData = await res.json().catch(() => ({}))
    throw new Error(errorData.detail || `Failed to reconstruct state (${res.status})`)
  }
  return res.json()
}
