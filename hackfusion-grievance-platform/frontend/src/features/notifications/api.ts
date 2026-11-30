import type {
  EnqueueNotificationRequest,
  OutboxDispatchResponse,
  OutboxListResponse,
  OutboxNotificationItem,
  SuppressionRequest,
  SuppressionResponse,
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

export async function fetchOutboxList(): Promise<OutboxListResponse> {
  const res = await authFetch(`${API_BASE}/notifications/outbox`)
  if (!res.ok) {
    const errorData = await res.json().catch(() => ({}))
    throw new Error(errorData.detail || `Failed to fetch outbox list (${res.status})`)
  }
  return res.json()
}

export async function triggerOutboxDispatch(): Promise<OutboxDispatchResponse> {
  const res = await authFetch(`${API_BASE}/notifications/dispatch-outbox`, {
    method: 'POST',
  })
  if (!res.ok) {
    const errorData = await res.json().catch(() => ({}))
    throw new Error(errorData.detail || `Dispatch cycle failed (${res.status})`)
  }
  return res.json()
}

export async function enqueueNotification(
  payload: EnqueueNotificationRequest
): Promise<OutboxNotificationItem> {
  const res = await authFetch(`${API_BASE}/notifications/enqueue`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })
  if (!res.ok) {
    const errorData = await res.json().catch(() => ({}))
    throw new Error(errorData.detail || `Enqueue failed (${res.status})`)
  }
  return res.json()
}

export async function addSuppression(
  payload: SuppressionRequest
): Promise<SuppressionResponse> {
  const res = await authFetch(`${API_BASE}/notifications/suppress`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })
  if (!res.ok) {
    const errorData = await res.json().catch(() => ({}))
    throw new Error(errorData.detail || `Suppression registration failed (${res.status})`)
  }
  return res.json()
}
