import {
  isLikelyNetworkError,
  reportNetworkFailure,
  reportNetworkSuccess,
} from '../offline-drafts/offlineConnectivity'
import type { SafePageObservation } from './pageObserver'
import type {
  ClientSupportContext,
  DynamicGuideAction,
  GuidanceSessionState,
  HandoffTicketResponse,
  PageContext,
  SupportedLocale,
  SupportMessageResponse,
  DraftFieldPatchRequest,
  DraftFieldPatchResponse,
  ProposeDraftEditRequest,
  SupportSessionListItem,
  SupportSessionResponse,
  TaskTransitionKind,
  VoiceTurnResponse,
} from './supportTypes'

export interface SendMessageExtras {
  requestId?: string
  targetDraftId?: string | null
  expectedDraftVersion?: number | null
  taskTransition?: TaskTransitionKind | null
}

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

export class SupportApiError extends Error {
  status: number
  constructor(status: number, message: string) {
    super(message)
    this.name = 'SupportApiError'
    this.status = status
  }
}

async function fetchWithLatencyTolerance(
  input: string,
  init: RequestInit,
  timeoutMs = 18000,
  allowRetry = true,
): Promise<Response> {
  if (typeof navigator !== 'undefined' && navigator.onLine === false) {
    reportNetworkFailure('navigator_offline')
    throw new SupportApiError(0, 'Network connection lost while waiting for the support service.')
  }

  const transientStatuses = new Set([502, 504])
  const maxAttempts = allowRetry ? 2 : 1
  let lastError: unknown = null

  for (let attempt = 0; attempt < maxAttempts; attempt++) {
    const controller = typeof AbortController !== 'undefined' ? new AbortController() : null
    let abortedForOffline = false
    const onOffline = () => {
      abortedForOffline = true
      controller?.abort()
    }
    if (typeof window !== 'undefined' && controller) {
      window.addEventListener('offline', onOffline, { once: true })
    }
    const timer =
      controller && typeof window !== 'undefined'
        ? window.setTimeout(() => controller.abort(), timeoutMs)
        : null
    try {
      const res = await fetch(input, controller ? { ...init, signal: controller.signal } : init)
      if (transientStatuses.has(res.status) && attempt + 1 < maxAttempts) {
        await new Promise((r) => window.setTimeout(r, 500))
        continue
      }
      if (res.ok) {
        reportNetworkSuccess()
      }
      return res
    } catch (err) {
      lastError = err
      const offlineNow =
        abortedForOffline || (typeof navigator !== 'undefined' && navigator.onLine === false)
      if (offlineNow) {
        reportNetworkFailure('navigator_offline')
        throw new SupportApiError(0, 'Network connection lost while waiting for the support service.')
      }
      if (isLikelyNetworkError(err)) {
        reportNetworkFailure('network_error')
        throw new SupportApiError(0, 'Network connection lost while waiting for the support service.')
      }
      if (attempt + 1 < maxAttempts) {
        await new Promise((r) => window.setTimeout(r, 500))
        continue
      }
    } finally {
      if (timer !== null && typeof window !== 'undefined') window.clearTimeout(timer)
      if (typeof window !== 'undefined') window.removeEventListener('offline', onOffline)
    }
  }
  reportNetworkFailure('network_error')
  throw lastError instanceof Error
    ? lastError
    : new SupportApiError(0, 'Network request timed out waiting for the support service.')
}

async function parseJsonOrThrow<T>(res: Response): Promise<T> {
  if (!res.ok) {
    const text = await res.text().catch(() => '')
    if (text) {
      try {
        const parsed = JSON.parse(text) as {
          detail?: string | { user_message?: string; error_code?: string }
        }
        if (typeof parsed.detail === 'string' && parsed.detail.trim()) {
          const msg = parsed.detail.trim()
          if (isLikelyNetworkError(new SupportApiError(res.status, msg))) {
            reportNetworkFailure('network_error')
          }
          throw new SupportApiError(res.status, msg)
        }
        if (parsed.detail && typeof parsed.detail === 'object' && parsed.detail.user_message) {
          throw new SupportApiError(res.status, parsed.detail.user_message)
        }
      } catch (inner) {
        if (inner instanceof SupportApiError) {
          throw inner
        }
        if (inner instanceof Error && !inner.message.includes('JSON')) {
          throw new SupportApiError(res.status, inner.message)
        }
      }
    }
    if (res.status === 502 || res.status === 503 || res.status === 504) {
      reportNetworkFailure('network_error')
    }
    throw new SupportApiError(res.status, text || `Support service error (HTTP ${res.status}).`)
  }
  return (await res.json()) as T
}

export async function createSupportSession(
  preferredLanguage: SupportedLocale,
  authToken?: string | null,
): Promise<SupportSessionResponse> {
  const res = await fetchWithLatencyTolerance(
    `${API_BASE}/api/v1/ai/support/sessions`,
    {
      method: 'POST',
      headers: buildHeaders(authToken),
      body: JSON.stringify({ preferred_language: preferredLanguage }),
    },
    10000,
    false,
  )
  return parseJsonOrThrow<SupportSessionResponse>(res)
}

export async function resumeSupportSession(
  sessionId: string,
  authToken?: string | null,
  anonToken?: string | null,
): Promise<SupportSessionResponse> {
  const res = await fetchWithLatencyTolerance(
    `${API_BASE}/api/v1/ai/support/sessions/${sessionId}`,
    {
      method: 'GET',
      headers: buildHeaders(authToken, anonToken, false),
    },
    10000,
    false,
  )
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
  clientContext?: ClientSupportContext | null,
  extras?: SendMessageExtras,
): Promise<SupportMessageResponse> {
  const res = await fetchWithLatencyTolerance(
    `${API_BASE}/api/v1/ai/support/sessions/${sessionId}/messages`,
    {
      method: 'POST',
      headers: buildHeaders(authToken, anonToken),
      body: JSON.stringify({
        content,
        language_hint: languageHint,
        page_context: pageContext,
        ...(pageObservation ? { page_observation: pageObservation } : {}),
        ...(clientContext ? { client_context: clientContext } : {}),
        ...(extras?.requestId ? { request_id: extras.requestId } : {}),
        ...(extras?.targetDraftId ? { target_draft_id: extras.targetDraftId } : {}),
        ...(extras?.expectedDraftVersion !== undefined && extras?.expectedDraftVersion !== null
          ? { expected_draft_version: extras.expectedDraftVersion }
          : {}),
        ...(extras?.taskTransition ? { task_transition: extras.taskTransition } : {}),
      }),
    },
    18000,
    Boolean(extras?.requestId),
  )
  return parseJsonOrThrow<SupportMessageResponse>(res)
}

export async function sendSupportMessageWithAttachments(
  sessionId: string,
  content: string,
  files: File[],
  languageHint: SupportedLocale,
  pageContext: PageContext,
  authToken?: string | null,
  anonToken?: string | null,
  pageObservation?: SafePageObservation | null,
  clientContext?: ClientSupportContext | null,
  extras?: SendMessageExtras,
): Promise<SupportMessageResponse> {
  const form = new FormData()
  form.append('content', content)
  form.append('language_hint', languageHint)
  form.append('page_context_json', JSON.stringify(pageContext))
  if (pageObservation) {
    form.append('page_observation_json', JSON.stringify(pageObservation))
  }
  if (clientContext) {
    form.append('client_context_json', JSON.stringify(clientContext))
  }
  if (extras?.requestId) {
    form.append('request_id', extras.requestId)
  }
  if (extras?.targetDraftId) {
    form.append('target_draft_id', extras.targetDraftId)
  }
  if (extras?.expectedDraftVersion !== undefined && extras?.expectedDraftVersion !== null) {
    form.append('expected_draft_version', String(extras.expectedDraftVersion))
  }
  for (const file of files) {
    form.append('files', file)
  }

  const res = await fetchWithLatencyTolerance(
    `${API_BASE}/api/v1/ai/support/sessions/${sessionId}/messages/with-attachments`,
    {
      method: 'POST',
      headers: buildHeaders(authToken, anonToken, false),
      body: form,
    },
    30000,
    Boolean(extras?.requestId),
  )
  return parseJsonOrThrow<SupportMessageResponse>(res)
}

export async function observeGuidanceProgress(
  sessionId: string,
  pageObservation: SafePageObservation,
  authToken?: string | null,
  anonToken?: string | null,
  userActionHint?: string,
): Promise<{
  guidance_state: GuidanceSessionState
  dynamic_guide_action?: DynamicGuideAction | null
  replan_needed: boolean
}> {
  const res = await fetchWithLatencyTolerance(
    `${API_BASE}/api/v1/ai/support/sessions/${sessionId}/guidance/observe`,
    {
      method: 'POST',
      headers: buildHeaders(authToken, anonToken),
      body: JSON.stringify({
        page_observation: pageObservation,
        ...(userActionHint ? { user_action_hint: userActionHint } : {}),
      }),
    },
    25000,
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
  options: {
    audioBlob?: Blob
    confirmedTranscript?: string
    pageObservation?: SafePageObservation | null
    clientContext?: ClientSupportContext | null
    requestId?: string | null
    targetDraftId?: string | null
    expectedDraftVersion?: number | null
  },
  authToken?: string | null,
  anonToken?: string | null,
): Promise<VoiceTurnResponse> {
  const form = new FormData()
  if (options.audioBlob) {
    const ext = options.audioBlob.type.includes('wav') ? 'wav' : 'webm'
    form.append('audio', options.audioBlob, `speech.${ext}`)
  }
  if (options.confirmedTranscript) {
    form.append('confirmed_transcript', options.confirmedTranscript)
  }
  if (options.pageObservation) {
    form.append('page_observation_json', JSON.stringify(options.pageObservation))
  }
  if (options.clientContext) {
    form.append('client_context_json', JSON.stringify(options.clientContext))
  }
  if (options.requestId) {
    form.append('request_id', options.requestId)
  }
  if (options.targetDraftId) {
    form.append('target_draft_id', options.targetDraftId)
  }
  if (options.expectedDraftVersion !== undefined && options.expectedDraftVersion !== null) {
    form.append('expected_draft_version', String(options.expectedDraftVersion))
  }
  const res = await fetchWithLatencyTolerance(
    `${API_BASE}/api/v1/ai/support/sessions/${sessionId}/voice/turn`,
    {
      method: 'POST',
      headers: buildHeaders(authToken, anonToken, false),
      body: form,
    },
    60000,
  )
  return parseJsonOrThrow<VoiceTurnResponse>(res)
}

export async function listSupportSessions(
  authToken?: string | null,
  limit = 20,
): Promise<SupportSessionListItem[]> {
  const res = await fetch(
    `${API_BASE}/api/v1/ai/support/sessions?limit=${encodeURIComponent(String(limit))}`,
    {
      method: 'GET',
      headers: buildHeaders(authToken, null),
    },
  )
  return parseJsonOrThrow<SupportSessionListItem[]>(res)
}

export async function patchSupportDraft(
  sessionId: string,
  draftId: string,
  payload: DraftFieldPatchRequest,
  authToken?: string | null,
  anonToken?: string | null,
): Promise<DraftFieldPatchResponse> {
  const res = await fetch(
    `${API_BASE}/api/v1/ai/support/sessions/${encodeURIComponent(sessionId)}/drafts/${encodeURIComponent(draftId)}/patch`,
    {
      method: 'POST',
      headers: buildHeaders(authToken, anonToken),
      body: JSON.stringify(payload),
    },
  )
  return parseJsonOrThrow<DraftFieldPatchResponse>(res)
}

export async function proposeDraftEdit(
  sessionId: string,
  draftId: string,
  payload: ProposeDraftEditRequest,
  authToken?: string | null,
  anonToken?: string | null,
): Promise<DraftFieldPatchResponse> {
  const res = await fetch(
    `${API_BASE}/api/v1/ai/support/sessions/${encodeURIComponent(sessionId)}/drafts/${encodeURIComponent(draftId)}/propose-edit`,
    {
      method: 'POST',
      headers: buildHeaders(authToken, anonToken),
      body: JSON.stringify(payload),
    },
  )
  return parseJsonOrThrow<DraftFieldPatchResponse>(res)
}
