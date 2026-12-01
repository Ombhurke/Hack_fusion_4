import type { SafePageObservation } from './pageObserver'
import type {
  DynamicGuideAction,
  GuidanceSessionState,
  HandoffTicketResponse,
  PageContext,
  SupportedLocale,
  SupportMessageResponse,
  SupportSessionResponse,
  VoiceTurnResponse,
} from './supportTypes'

const API_BASE =
  (import.meta.env.VITE_API_BASE_URL as string | undefined)?.replace(/\/$/, '') ||
  'http://127.0.0.1:8000'

function buildHeaders(
  authToken?: string | null,
  anonToken?: string | null,
  isJson = true,
): Record<string, string> {
  const headers: Record<string, string> = {}
  if (isJson) {
    headers['Content-Type'] = 'application/json'
  }
  if (authToken) {
    headers['Authorization'] = `Bearer ${authToken}`
  }
  if (anonToken) {
    headers['X-Support-Session-Token'] = anonToken
  }
  return headers
}

async function parseJsonOrThrow<T>(res: Response): Promise<T> {
  if (!res.ok) {
    const text = await res.text().catch(() => '')
    throw new Error(text || `Support request failed (${res.status})`)
  }
  return (await res.json()) as T
}

export async function createSupportSession(
  preferredLanguage: SupportedLocale,
  authToken?: string | null,
): Promise<SupportSessionResponse> {
  const res = await fetch(`${API_BASE}/api/v1/ai/support/sessions`, {
    method: 'POST',
    headers: buildHeaders(authToken),
    body: JSON.stringify({ preferred_language: preferredLanguage }),
  })
  return parseJsonOrThrow<SupportSessionResponse>(res)
}

export async function resumeSupportSession(
  sessionId: string,
  authToken?: string | null,
  anonToken?: string | null,
): Promise<SupportSessionResponse> {
  const res = await fetch(`${API_BASE}/api/v1/ai/support/sessions/${sessionId}`, {
    method: 'GET',
    headers: buildHeaders(authToken, anonToken, false),
  })
  return parseJsonOrThrow<SupportSessionResponse>(res)
}

export async function sendSupportMessage(
  sessionId: string,
  content: string,
  languageHint: SupportedLocale,
  pageContext: PageContext,
  authToken?: string | null,
  anonToken?: string | null,
  pageObservation?: SafePageObservation | null,
): Promise<SupportMessageResponse> {
  const res = await fetch(`${API_BASE}/api/v1/ai/support/sessions/${sessionId}/messages`, {
    method: 'POST',
    headers: buildHeaders(authToken, anonToken),
    body: JSON.stringify({
      content,
      language_hint: languageHint,
      page_context: pageContext,
      ...(pageObservation ? { page_observation: pageObservation } : {}),
    }),
  })
  return parseJsonOrThrow<SupportMessageResponse>(res)
}

export async function observeGuidanceProgress(
  sessionId: string,
  pageObservation: SafePageObservation,
  authToken?: string | null,
  anonToken?: string | null,
): Promise<{
  guidance_state: GuidanceSessionState
  dynamic_guide_action?: DynamicGuideAction | null
  replan_needed: boolean
}> {
  const res = await fetch(
    `${API_BASE}/api/v1/ai/support/sessions/${sessionId}/guidance/observe`,
    {
      method: 'POST',
      headers: buildHeaders(authToken, anonToken),
      body: JSON.stringify({ page_observation: pageObservation }),
    },
  )
  return parseJsonOrThrow(res)
}

export async function controlGuidanceSession(
  sessionId: string,
  action: 'pause' | 'resume' | 'cancel' | 'clear',
  authToken?: string | null,
  anonToken?: string | null,
): Promise<GuidanceSessionState> {
  const res = await fetch(
    `${API_BASE}/api/v1/ai/support/sessions/${sessionId}/guidance/control`,
    {
      method: 'POST',
      headers: buildHeaders(authToken, anonToken),
      body: JSON.stringify({ action }),
    },
  )
  return parseJsonOrThrow<GuidanceSessionState>(res)
}

export async function requestHumanHandoff(
  payload: {
    session_id: string
    consent_to_share_summary: boolean
    summary?: string
    preferred_language: SupportedLocale
    idempotency_key: string
  },
  authToken?: string | null,
  anonToken?: string | null,
): Promise<HandoffTicketResponse> {
  const res = await fetch(`${API_BASE}/api/v1/ai/support/handoff`, {
    method: 'POST',
    headers: buildHeaders(authToken, anonToken),
    body: JSON.stringify(payload),
  })
  return parseJsonOrThrow<HandoffTicketResponse>(res)
}

export async function requestCallback(
  payload: {
    session_id: string
    consent_to_share_summary: boolean
    contact_phone_or_hint: string
    preferred_time_window: 'MORNING_9_12' | 'AFTERNOON_12_16' | 'EVENING_16_19' | 'ANYTIME'
    preferred_language: SupportedLocale
    topic_summary?: string
    idempotency_key: string
  },
  authToken?: string | null,
  anonToken?: string | null,
): Promise<HandoffTicketResponse> {
  const res = await fetch(`${API_BASE}/api/v1/ai/support/callback`, {
    method: 'POST',
    headers: buildHeaders(authToken, anonToken),
    body: JSON.stringify(payload),
  })
  return parseJsonOrThrow<HandoffTicketResponse>(res)
}

export async function cancelHandoffTicket(
  ticketId: string,
  authToken?: string | null,
  anonToken?: string | null,
): Promise<HandoffTicketResponse> {
  const res = await fetch(`${API_BASE}/api/v1/ai/support/handoff/${ticketId}/cancel`, {
    method: 'POST',
    headers: buildHeaders(authToken, anonToken),
    body: JSON.stringify({}),
  })
  return parseJsonOrThrow<HandoffTicketResponse>(res)
}

export async function sendVoiceTurn(
  sessionId: string,
  options: { audioBlob?: Blob; confirmedTranscript?: string },
  authToken?: string | null,
  anonToken?: string | null,
): Promise<VoiceTurnResponse> {
  const form = new FormData()
  if (options.audioBlob) {
    form.append('audio', options.audioBlob, 'recording.webm')
  }
  if (options.confirmedTranscript) {
    form.append('confirmed_transcript', options.confirmedTranscript)
  }
  const res = await fetch(`${API_BASE}/api/v1/ai/support/sessions/${sessionId}/voice/turn`, {
    method: 'POST',
    headers: buildHeaders(authToken, anonToken, false),
    body: form,
  })
  return parseJsonOrThrow<VoiceTurnResponse>(res)
}
