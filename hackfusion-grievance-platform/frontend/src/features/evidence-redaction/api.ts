import type {
  AttachmentRedactionHistoryResponse,
  EvidenceRedactionRequest,
  EvidenceRedactionResponse,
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

export async function submitEvidenceRedaction(
  payload: EvidenceRedactionRequest
): Promise<EvidenceRedactionResponse> {
  const res = await authFetch(`${API_BASE}/evidence/redact`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })
  if (!res.ok) {
    const errorData = await res.json().catch(() => ({}))
    throw new Error(errorData.detail || `Redaction failed (${res.status})`)
  }
  return res.json()
}

export async function getAttachmentRedactionHistory(
  attachmentId: string
): Promise<AttachmentRedactionHistoryResponse> {
  const res = await authFetch(`${API_BASE}/evidence/${attachmentId}/redactions`)
  if (!res.ok) {
    const errorData = await res.json().catch(() => ({}))
    throw new Error(errorData.detail || `Failed to fetch redactions (${res.status})`)
  }
  return res.json()
}
