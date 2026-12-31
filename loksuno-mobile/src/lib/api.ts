import { getAccessToken } from './supabase'
import type {
  CategoryMasterItem,
  CitizenProfile,
  CivicRightsResponse,
  ConversationPageResponse,
  CreateGrievancePayload,
  GrievanceAttachmentItem,
  GrievanceDetail,
  GrievanceFilterGroup,
  GrievanceListResponse,
  GrievanceMessageItem,
  JurisdictionItem,
  LanguageCode,
  PolicyIntakeFieldItem,
  WardQueueStatus,
} from '../types'

const DEFAULT_API_BASE_URL =
  ((import.meta.env.VITE_API_BASE_URL as string | undefined)?.trim() || 'http://10.70.3.176:8000').replace(
    /\/+$/,
    '',
  )

const API_BASE_STORAGE_KEY = 'loksuno.mobile.api_base_url'

export function validateApiBaseUrl(raw: string): { ok: true; url: string } | { ok: false; error: string } {
  const trimmed = raw.trim().replace(/\/+$/, '')
  if (!trimmed) return { ok: true, url: '' }
  if (!/^https?:\/\//i.test(trimmed)) {
    return { ok: false, error: 'URL must start with http:// or https://' }
  }
  const dotPortMatch = trimmed.match(/^(https?:\/\/\d{1,3}(?:\.\d{1,3}){3})\.(\d{2,5})(\/.*)?$/i)
  if (dotPortMatch) {
    return {
      ok: false,
      error: `Use a colon before the port: ${dotPortMatch[1]}:${dotPortMatch[2]}${dotPortMatch[3] ?? ''}`,
    }
  }
  try {
    const parsed = new URL(trimmed)
    if (!parsed.hostname) {
      return { ok: false, error: 'Enter a valid server host (e.g. http://10.70.40.47:8000).' }
    }
    return { ok: true, url: trimmed }
  } catch {
    return { ok: false, error: 'Invalid URL format. Example: http://10.70.40.47:8000' }
  }
}

export function getApiBaseUrl(): string {
  try {
    const saved = localStorage.getItem(API_BASE_STORAGE_KEY)?.trim()
    if (saved) {
      const checked = validateApiBaseUrl(saved)
      if (checked.ok && checked.url) return checked.url
    }
  } catch {
    // ignore storage errors
  }
  return DEFAULT_API_BASE_URL
}

export function setApiBaseUrl(nextUrl: string): string {
  const checked = validateApiBaseUrl(nextUrl)
  if (!checked.ok) {
    throw new Error(checked.error)
  }
  const normalized = checked.url
  if (!normalized) {
    try {
      localStorage.removeItem(API_BASE_STORAGE_KEY)
    } catch {
      // ignore
    }
    return DEFAULT_API_BASE_URL
  }
  try {
    localStorage.setItem(API_BASE_STORAGE_KEY, normalized)
  } catch {
    // ignore
  }
  return normalized
}

export async function testBackendConnection(baseUrl?: string): Promise<{ ok: boolean; detail: string }> {
  const raw = baseUrl ?? getApiBaseUrl()
  const checked = validateApiBaseUrl(raw)
  if (!checked.ok) {
    return { ok: false, detail: checked.error }
  }
  const target = checked.url || DEFAULT_API_BASE_URL
  try {
    const res = await fetch(`${target}/api/v1/health`, { method: 'GET' })
    if (res.ok) return { ok: true, detail: `Connected to ${target}` }
    return { ok: false, detail: `Server responded with HTTP ${res.status}` }
  } catch {
    return {
      ok: false,
      detail: `Cannot reach ${target}. Check Wi-Fi and make sure the backend is running.`,
    }
  }
}

export const API_BASE_URL = DEFAULT_API_BASE_URL

export class MobileApiError extends Error {
  status: number
  constructor(status: number, message: string) {
    super(message)
    this.name = 'MobileApiError'
    this.status = status
  }
}

async function parseError(res: Response): Promise<string> {
  try {
    const body = (await res.json()) as { detail?: unknown; message?: string }
    if (typeof body?.detail === 'string' && body.detail.trim()) return body.detail
    if (Array.isArray(body?.detail) && body.detail.length > 0) {
      const msgs = body.detail
        .map((item) => {
          if (typeof item === 'string') return item
          if (item && typeof item === 'object') {
            const rec = item as { loc?: unknown[]; msg?: string }
            const field = Array.isArray(rec.loc)
              ? rec.loc.filter((p) => p !== 'body').join('.')
              : ''
            if (rec.msg) return field ? `${field}: ${rec.msg}` : rec.msg
          }
          return ''
        })
        .filter(Boolean)
      if (msgs.length > 0) return msgs.join('; ')
    }
    if (body?.detail && typeof body.detail === 'object') {
      const d = body.detail as {
        message?: string
        missing_requirements?: string[]
        code?: string
      }
      if (typeof d.message === 'string' && d.message.trim()) {
        const missing =
          Array.isArray(d.missing_requirements) && d.missing_requirements.length > 0
            ? ` (Missing: ${d.missing_requirements.join(', ')})`
            : ''
        return `${d.message}${missing}`
      }
      if (typeof d.code === 'string' && d.code.trim()) return d.code
    }
    if (typeof body?.message === 'string' && body.message.trim()) return body.message
  } catch {
    // ignore JSON error
  }
  return `Request failed (${res.status})`
}

async function apiFetch<T>(
  path: string,
  init: RequestInit = {},
  options: { requireAuth?: boolean; extraHeaders?: Record<string, string> } = {},
): Promise<T> {
  const requireAuth = options.requireAuth ?? true
  const headers: Record<string, string> = { ...(options.extraHeaders ?? {}) }
  if (!(init.body instanceof FormData) && init.body && !headers['Content-Type']) {
    headers['Content-Type'] = 'application/json'
  }
  const token = await getAccessToken()
  if (token) {
    headers.Authorization = `Bearer ${token}`
  } else if (requireAuth) {
    throw new MobileApiError(401, 'Please sign in to continue.')
  }

  const res = await fetch(`${getApiBaseUrl()}${path}`, { ...init, headers })
  if (!res.ok) {
    throw new MobileApiError(res.status, await parseError(res))
  }
  if (res.status === 204) return undefined as T
  return (await res.json()) as T
}

// --- Citizen Profile & Catalogs ---
export const fetchProfile = () => apiFetch<CitizenProfile>('/api/v1/me/profile')

export const updateProfile = (payload: {
  display_name: string
  preferred_language: LanguageCode
  country_code?: string | null
  contact_phone?: string | null
  home_state_name?: string | null
  home_jurisdiction_id?: string | null
  home_locality?: string | null
  home_postal_code?: string | null
  street_address?: string | null
}) =>
  apiFetch<CitizenProfile>('/api/v1/me/profile', {
    method: 'PUT',
    body: JSON.stringify(payload),
  })

export const fetchCategories = () => apiFetch<CategoryMasterItem[]>('/api/v1/catalog/categories')
export const fetchJurisdictions = () =>
  apiFetch<JurisdictionItem[]>('/api/v1/catalog/jurisdictions')
export const fetchPolicyFields = () => apiFetch<PolicyIntakeFieldItem[]>('/api/v1/catalog/fields')

// --- Grievances ---
export const fetchMyGrievances = (filter: GrievanceFilterGroup = 'all') =>
  apiFetch<GrievanceListResponse>(`/api/v1/grievances?status_filter=${encodeURIComponent(filter)}`)

export const fetchGrievanceDetail = (refOrId: string) =>
  apiFetch<GrievanceDetail>(`/api/v1/grievances/${encodeURIComponent(refOrId)}`)

export const fetchWardQueueStatus = (refOrId: string) =>
  apiFetch<WardQueueStatus>(`/api/v1/grievances/${encodeURIComponent(refOrId)}/queue-status`)

export const createGrievance = (payload: CreateGrievancePayload, idempotencyKey: string) =>
  apiFetch<GrievanceDetail>(
    '/api/v1/grievances',
    { method: 'POST', body: JSON.stringify(payload) },
    { extraHeaders: { 'Idempotency-Key': idempotencyKey } },
  )

export const uploadEvidence = (grievanceId: string, file: File) => {
  const form = new FormData()
  form.append('file', file)
  return apiFetch<GrievanceAttachmentItem>(
    `/api/v1/grievances/${encodeURIComponent(grievanceId)}/evidence`,
    { method: 'POST', body: form },
  )
}

export const fetchMessages = (refOrId: string) =>
  apiFetch<ConversationPageResponse>(
    `/api/v1/grievances/${encodeURIComponent(refOrId)}/messages?limit=50&offset=0`,
  )

export const sendCitizenMessage = (refOrId: string, body: string) =>
  apiFetch<GrievanceMessageItem>(`/api/v1/grievances/${encodeURIComponent(refOrId)}/messages`, {
    method: 'POST',
    body: JSON.stringify({ message_body: body, message_kind: 'REPLY' }),
  })

export const submitResolutionFeedback = (
  refOrId: string,
  payload: { rating: number; resolution_confirmed: boolean; feedback_comment: string },
) =>
  apiFetch(`/api/v1/grievances/${encodeURIComponent(refOrId)}/resolution-feedback`, {
    method: 'POST',
    body: JSON.stringify(payload),
  })

export async function downloadReceiptPdf(refOrId: string): Promise<void> {
  const token = await getAccessToken()
  if (!token) throw new MobileApiError(401, 'Please sign in first.')
  const res = await fetch(
    `${getApiBaseUrl()}/api/v1/grievances/${encodeURIComponent(refOrId)}/receipt.pdf`,
    { headers: { Authorization: `Bearer ${token}` } },
  )
  if (!res.ok) throw new MobileApiError(res.status, await parseError(res))
  const blob = await res.blob()
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = `LokSuno-${refOrId}.pdf`
  a.click()
  setTimeout(() => URL.revokeObjectURL(url), 5000)
}

// --- Public Tracking (works signed out!) ---
export const trackPublicGrievance = (publicRef: string) =>
  apiFetch<{
    public_reference: string
    status_label?: string
    canonical_status?: string
    category_name?: string
    department_name?: string
    taluka_name?: string
    updated_at?: string
  }>(`/api/v1/public/grievances/${encodeURIComponent(publicRef.trim())}`, {}, { requireAuth: false })

// --- Olostep Civic Rights (same backend endpoint as web portal) ---
export const lookupCivicRights = (payload: {
  title?: string
  description?: string
  category_id?: string | null
  category_name?: string | null
  subcategory?: string | null
  department_name?: string | null
  taluka_name?: string | null
  locality?: string | null
  sla_days?: number | null
  tracking_ref?: string | null
  locale: LanguageCode
}) =>
  apiFetch<CivicRightsResponse>(
    '/api/v1/ai/support/civic-rights',
    { method: 'POST', body: JSON.stringify(payload) },
    { requireAuth: false },
  )

// --- Sahayak AI Support Sessions ---
export interface SahayakClientContext {
  saved_jurisdiction_id?: string | null
  saved_taluka_name?: string | null
  saved_locality?: string | null
  location_suggestion_source?: 'saved_profile_suggestion' | 'prior_draft_suggestion' | 'none'
  location_suggestion_confirmed?: boolean
  gps_available?: boolean | null
  gps_latitude?: number | null
  gps_longitude?: number | null
  gps_accuracy_metres?: number | null
  gps_captured_at?: string | null
  gps_address?: string | null
  gps_error_code?: string | null
  has_staged_evidence?: boolean
}

export interface SahayakDraft {
  title: string
  description: string
  category_hint?: string
  category_id?: string
  category_name?: string
  subcategory?: string
  department_name?: string
  jurisdiction_id?: string
  taluka_name?: string
  taluka_hint?: string
  locality?: string
  location_source?: string
  location_confirmed?: boolean
  incident_date?: string | null
  incident_duration?: string | null
  reference_number?: string
  desired_outcome?: string
  ready_to_prefill?: boolean
}

export interface SahayakSuggestedAction {
  topic_id?: string
  label: string
  route?: string
}

export interface SupportSessionCreated {
  session_id: string
  anonymous_session_token?: string | null
  anonymous_token?: string | null
  preferred_language: LanguageCode
}

export interface SupportReply {
  assistant_message?: { content?: string }
  reply?: string
  suggested_actions?: SahayakSuggestedAction[]
  client_action?:
    | 'none'
    | 'request_live_location'
    | 'prompt_evidence_upload'
    | 'prefill_grievance_form'
  grievance_draft?: SahayakDraft | null
  draft_state?: Record<string, unknown> | null
  attach_uploaded_files_to_form?: boolean
  emergency_bypass_triggered?: boolean
}

export const reverseGeocode = (latitude: number, longitude: number, language: LanguageCode) =>
  apiFetch<{
    found: boolean
    result?: { display_address?: string; locality_hint?: string | null } | null
  }>(
    `/api/v1/geocoding/reverse?latitude=${encodeURIComponent(String(latitude))}&longitude=${encodeURIComponent(String(longitude))}&language=${encodeURIComponent(language)}`,
  )

export const createSahayakSession = (locale: LanguageCode) =>
  apiFetch<SupportSessionCreated>(
    '/api/v1/ai/support/sessions',
    {
      method: 'POST',
      body: JSON.stringify({
        preferred_language: locale,
        voice_mode: false,
        page_context: { route: '/mobile/sahayak', page_title: 'LokSuno Mobile Sahayak' },
      }),
    },
    { requireAuth: false },
  )

export const sendSahayakMessage = (
  sessionId: string,
  text: string,
  locale: LanguageCode,
  anonToken?: string | null,
  clientContext?: SahayakClientContext,
) =>
  apiFetch<SupportReply>(
    `/api/v1/ai/support/sessions/${encodeURIComponent(sessionId)}/messages`,
    {
      method: 'POST',
      body: JSON.stringify({
        content: text,
        language_hint: locale,
        page_context: { route: '/mobile/sahayak', page_title: 'LokSuno Mobile Sahayak' },
        ...(clientContext ? { client_context: clientContext } : {}),
      }),
    },
    {
      requireAuth: false,
      extraHeaders: anonToken ? { 'X-Support-Session-Token': anonToken } : undefined,
    },
  )

export interface VoiceTurnReply {
  transcript: string
  detected_language: LanguageCode
  needs_confirmation: boolean
  assistant_reply: string
  intent: string
  audio_base64?: string | null
  audio_content_type?: string | null
  tts_status: 'synthesized' | 'pending_activation' | 'skipped_privacy' | 'failed'
  suggested_actions?: SahayakSuggestedAction[]
  client_action?:
    | 'none'
    | 'request_live_location'
    | 'prompt_evidence_upload'
    | 'prefill_grievance_form'
  grievance_draft?: SahayakDraft | null
}

export const sendSahayakVoiceTurn = (
  sessionId: string,
  audioBlob: Blob,
  anonToken?: string | null,
  clientContext?: SahayakClientContext,
) => {
  const form = new FormData()
  const rawMime = (audioBlob.type || 'audio/webm').toLowerCase()
  const baseMime = rawMime.split(';')[0].trim() || 'audio/webm'
  const ext = baseMime.includes('wav')
    ? 'wav'
    : baseMime.includes('mp4') || baseMime.includes('m4a')
      ? 'mp4'
      : baseMime.includes('ogg')
        ? 'ogg'
        : 'webm'
  const cleanBlob = new Blob([audioBlob], { type: baseMime })
  form.append('audio', cleanBlob, `recording.${ext}`)
  if (clientContext) {
    form.append('client_context_json', JSON.stringify(clientContext))
  }
  return apiFetch<VoiceTurnReply>(
    `/api/v1/ai/support/sessions/${encodeURIComponent(sessionId)}/voice/turn`,
    { method: 'POST', body: form },
    {
      requireAuth: false,
      extraHeaders: anonToken ? { 'X-Support-Session-Token': anonToken } : undefined,
    },
  )
}
