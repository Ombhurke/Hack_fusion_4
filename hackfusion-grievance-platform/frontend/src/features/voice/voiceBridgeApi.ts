import { featureAuthFetch } from '../sharedAuthFetch'

export interface VoiceReadinessDto {
  integration_enabled: boolean
  browser_voice_enabled?: boolean
  pstn_calls_enabled?: boolean
  live_calls_enabled: boolean
  whatsapp_send_enabled: boolean
  provider_configured: boolean
  store_backend: string
  token_ttl_seconds: number
  daily_call_cap: number
  cooldown_seconds: number
  budget_used_today: number
  budget_remaining_today: number
  active_sessions: number
  unknown_blocked: number
}

export interface VoiceSessionTokenDto {
  session_id: string
  transport: string
  objective_type: string
  case_ref: string | null
  case_version: number | null
  cycle_id: string | null
  language: 'en' | 'hi' | 'mr'
  expires_at: string
  scoped_capability_hint: string
  signed_url: string | null
  dynamic_variables: Record<string, string>
  live_call_dispatched: boolean
  identity_verified: boolean
  sensitive_redacted: boolean
  note: string
}

export interface VoiceSuggestionDto {
  suggestion_id: string
  case_ref: string
  case_version: number
  department_id: string | null
  objective_type: string
  cycle_id: string | null
  reason_code: string
  reason_summary: string
  questions?: string[]
  missing_fields: string[]
  authorized_contact_hint?: string | null
  deadline_at?: string | null
  source_event_kind?: string
  schedule_state?: string
  sensitive_or_identity_hiding: boolean
  status: string
  decision_note: string | null
  live_call_dispatched?: boolean
  created_at: string
}

export interface VoiceChannelProvenanceDto {
  channel: string
  transport?: string
  conversation_id?: string
  outcome: string
  explicitly_confirmed?: boolean
  is_late?: boolean
  recorded_at: string
}

export interface VoiceCaseOverviewDto {
  case_ref: string
  case_version: number
  department_id: string | null
  sensitive_or_identity_hiding: boolean
  suggestions: VoiceSuggestionDto[]
  clarifications: Array<{
    submission_id: string
    conversation_id: string
    explicitly_confirmed: boolean
    unresolved_fields: string[]
    review_status: string
    ai_employee_next_action?: string
    confirmed_answers: Record<string, string>
  }>
  verifications: Array<{
    submission_id: string
    conversation_id: string
    outcome: string
    explicitly_confirmed: boolean
    is_late: boolean
    disagreement_detected: boolean
    review_status: string
    ai_employee_next_action?: string
    explanation?: string | null
  }>
  channel_provenance: VoiceChannelProvenanceDto[]
  unresolved_fields: string[]
  auto_closure_allowed: boolean
}

export interface VoiceAdminEventDto {
  event_id: string
  case_ref: string | null
  department_id: string | null
  kind: string
  outcome: string
  detail: string
  created_at: string
}

export interface VoiceAdminOperationsDto {
  readiness: VoiceReadinessDto
  department_id: string | null
  suggestions: VoiceSuggestionDto[]
  callbacks: Array<{
    dedup_key: string
    conversation_id: string
    case_ref: string | null
    department_id: string | null
    kind: string
    call_outcome: string | null
    received_at: string
  }>
  events: VoiceAdminEventDto[]
}

async function readErrorDetail(res: Response, fallback: string): Promise<string> {
  try {
    const body = (await res.json()) as { detail?: unknown }
    if (typeof body?.detail === 'string' && body.detail.trim()) {
      return body.detail
    }
  } catch {
    // Non-JSON error body
  }
  return fallback
}

export async function fetchVoiceReadiness(): Promise<VoiceReadinessDto> {
  const res = await featureAuthFetch('/voice/readiness')
  if (!res.ok) {
    throw new Error(await readErrorDetail(res, 'Could not load voice integration status.'))
  }
  return (await res.json()) as VoiceReadinessDto
}

export async function createCitizenVoiceSession(payload: {
  mode: 'inbound_intake' | 'status_enquiry' | 'resolution_verification'
  case_ref?: string | null
  case_version?: number | null
  cycle_id?: string | null
  language?: 'en' | 'hi' | 'mr'
  consent_confirmed: boolean
}): Promise<VoiceSessionTokenDto> {
  const res = await featureAuthFetch('/voice/citizen/session', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })
  if (!res.ok) {
    throw new Error(await readErrorDetail(res, 'Unable to start voice session.'))
  }
  return (await res.json()) as VoiceSessionTokenDto
}

export async function bindVoiceSessionConversation(
  sessionId: string,
  conversationId: string,
): Promise<void> {
  await featureAuthFetch(`/voice/sessions/${encodeURIComponent(sessionId)}/bind`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ conversation_id: conversationId }),
  })
}

export async function endVoiceSession(sessionId: string): Promise<void> {
  await featureAuthFetch(`/voice/sessions/${encodeURIComponent(sessionId)}/end`, {
    method: 'POST',
  })
}

export async function fetchOfficerVoiceOverview(
  caseRef: string,
  departmentId?: string | null,
): Promise<VoiceCaseOverviewDto> {
  const qs = departmentId ? `?department_id=${encodeURIComponent(departmentId)}` : ''
  const res = await featureAuthFetch(`/voice/officer/cases/${encodeURIComponent(caseRef)}${qs}`)
  if (!res.ok) {
    throw new Error(await readErrorDetail(res, 'Unable to load voice follow-up state.'))
  }
  return (await res.json()) as VoiceCaseOverviewDto
}

export async function decideOfficerVoiceSuggestion(
  suggestionId: string,
  decision: 'approve' | 'request_callback' | 'reject',
  departmentId?: string | null,
  note?: string,
): Promise<VoiceSuggestionDto> {
  const qs = departmentId ? `?department_id=${encodeURIComponent(departmentId)}` : ''
  const res = await featureAuthFetch(
    `/voice/officer/suggestions/${encodeURIComponent(suggestionId)}/decision${qs}`,
    {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ decision, note: note?.trim() || null }),
    },
  )
  if (!res.ok) {
    throw new Error(await readErrorDetail(res, 'Unable to save voice review decision.'))
  }
  return (await res.json()) as VoiceSuggestionDto
}

export async function fetchAdminVoiceOperations(
  departmentId?: string | null,
  limit = 25,
): Promise<VoiceAdminOperationsDto> {
  const params = new URLSearchParams({ limit: String(limit) })
  if (departmentId) params.set('department_id', departmentId)
  const res = await featureAuthFetch(`/voice/admin/operations?${params.toString()}`)
  if (!res.ok) {
    throw new Error(await readErrorDetail(res, 'Unable to load voice operations.'))
  }
  return (await res.json()) as VoiceAdminOperationsDto
}

export async function evaluateOfficerVoiceFollowup(
  caseRef: string,
  departmentId?: string | null,
  autoPersist = true,
): Promise<{
  decision: {
    should_call: boolean
    blocked_reason?: string | null
    needs_clarification?: boolean
    clarification_prompt?: string | null
  }
  suggestion: VoiceSuggestionDto | null
  live_call_dispatched: boolean
}> {
  const params = new URLSearchParams({ auto_persist: String(autoPersist) })
  if (departmentId) params.set('department_id', departmentId)
  const res = await featureAuthFetch(
    `/voice/officer/cases/${encodeURIComponent(caseRef)}/evaluate-followup?${params.toString()}`,
    { method: 'POST' },
  )
  if (!res.ok) {
    throw new Error(await readErrorDetail(res, 'Unable to evaluate voice follow-up need.'))
  }
  return (await res.json()) as {
    decision: {
      should_call: boolean
      blocked_reason?: string | null
      needs_clarification?: boolean
      clarification_prompt?: string | null
    }
    suggestion: VoiceSuggestionDto | null
    live_call_dispatched: boolean
  }
}

export async function sendOfficerVoiceCommand(payload: {
  message: string
  attached_case_ref?: string | null
  department_id?: string | null
  auto_create_suggestion?: boolean
}): Promise<{
  matched_voice_command: boolean
  resolved_case_ref: string | null
  ambiguous: boolean
  clarification_question: string | null
  authorized: boolean
  decision: {
    should_call: boolean
    blocked_reason?: string | null
    objective?: {
      reason_summary?: string
      questions?: string[]
    } | null
  } | null
  suggestion: VoiceSuggestionDto | null
  live_call_dispatched: boolean
}> {
  const qs = payload.department_id ? `?department_id=${encodeURIComponent(payload.department_id)}` : ''
  const res = await featureAuthFetch(`/voice/officer/command${qs}`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      message: payload.message,
      attached_case_ref: payload.attached_case_ref ?? null,
      auto_create_suggestion: payload.auto_create_suggestion ?? true,
    }),
  })
  if (!res.ok) {
    throw new Error(await readErrorDetail(res, 'Unable to resolve officer voice command.'))
  }
  return (await res.json()) as {
    matched_voice_command: boolean
    resolved_case_ref: string | null
    ambiguous: boolean
    clarification_question: string | null
    authorized: boolean
    decision: {
      should_call: boolean
      blocked_reason?: string | null
      objective?: {
        reason_summary?: string
        questions?: string[]
      } | null
    } | null
    suggestion: VoiceSuggestionDto | null
    live_call_dispatched: boolean
  }
}
