import { API_BASE_URL as _ENV_API_BASE_URL } from '@/lib/config/env'
import { getCurrentAccessToken } from '../../services/authService'
import type {
  Open311CreateRequest,
  Open311CreatedResponse,
  Open311RequestStatusResponse,
  Open311ServiceItem,
} from './types'

const API_BASE_URL = _ENV_API_BASE_URL

async function authHeaders(extra: Record<string, string> = {}): Promise<HeadersInit> {
  const token = await getCurrentAccessToken()
  return {
    'Content-Type': 'application/json',
    ...(token ? { Authorization: `Bearer ${token}` } : {}),
    ...extra,
  }
}

export function buildPayloadBoundIdempotencyKey(payload: {
  service_code: string
  description: string
  address_string?: string
  lat?: number
  long?: number
  coordinate_provenance?: string
}): string {
  const canonical = JSON.stringify({
    service_code: payload.service_code,
    description: payload.description.trim(),
    address_string: payload.address_string?.trim() ?? '',
    lat: payload.lat ?? null,
    long: payload.long ?? null,
    coordinate_provenance: payload.coordinate_provenance ?? 'address_only',
  })
  // Deterministic FNV-1a 64-bit style hex digest (browser-safe sync, no external deps).
  let h1 = 0x811c9dc5
  let h2 = 0x01000193
  for (let i = 0; i < canonical.length; i += 1) {
    const ch = canonical.charCodeAt(i)
    h1 ^= ch
    h1 = Math.imul(h1, 0x01000193) >>> 0
    h2 ^= ch + (i & 0xff)
    h2 = Math.imul(h2, 0x85ebca6b) >>> 0
  }
  return `o311-${h1.toString(16).padStart(8, '0')}${h2.toString(16).padStart(8, '0')}`
}

export async function fetchOpen311Services(signal?: AbortSignal): Promise<Open311ServiceItem[]> {
  const res = await fetch(`${API_BASE_URL}/api/v1/open311/services.json`, { signal })
  if (!res.ok) {
    throw new Error(`Failed to fetch Open311 services (${res.status}): ${res.statusText}`)
  }
  return res.json()
}

export async function createOpen311Request(
  payload: Open311CreateRequest,
  idempotencyKey?: string,
): Promise<Open311CreatedResponse[]> {
  const resolvedKey = (
    idempotencyKey ||
    payload.idempotency_token ||
    buildPayloadBoundIdempotencyKey(payload)
  ).slice(0, 100)
  const headers = await authHeaders({ 'Idempotency-Key': resolvedKey })
  const bodyPayload: Open311CreateRequest = {
    ...payload,
    idempotency_token: resolvedKey,
  }
  const res = await fetch(`${API_BASE_URL}/api/v1/open311/requests.json`, {
    method: 'POST',
    headers,
    body: JSON.stringify(bodyPayload),
  })
  if (!res.ok) {
    const errorText = await res.text()
    throw new Error(`Open311 ingestion failed (${res.status}): ${errorText}`)
  }
  return res.json()
}

export async function fetchOpen311RequestStatus(
  serviceRequestId: string,
  signal?: AbortSignal,
): Promise<Open311RequestStatusResponse | null> {
  const headers = await authHeaders()
  const res = await fetch(
    `${API_BASE_URL}/api/v1/open311/requests/${encodeURIComponent(serviceRequestId.trim())}.json`,
    { headers, signal },
  )
  if (res.status === 404) {
    return null
  }
  if (!res.ok) {
    const errorText = await res.text()
    throw new Error(`Open311 status query failed (${res.status}): ${errorText}`)
  }
  const body = (await res.json()) as Open311RequestStatusResponse | Open311RequestStatusResponse[]
  if (Array.isArray(body)) {
    return body.length > 0 ? body[0] : null
  }
  return body
}
