/**
 * Typed API client for LokSuno Nyaya (Modules 1–5).
 * Every call hits the real backend APIs via featureAuthFetch; zero mock fallbacks.
 */

import { featureAuthFetch } from '../sharedAuthFetch'

export interface NyayaHealthResponse {
  intake_enabled?: boolean
  module1_enabled?: boolean
  module2_enabled?: boolean
  module3_enabled?: boolean
  module4_enabled?: boolean
  module5_enabled?: boolean
  live_referrals_enabled?: boolean
  storage_mode?: string
  invariants?: Record<string, boolean>
}

export interface NyayaProtectedCaseCitizenView {
  case_id: string
  tracking_ref: string
  routing_track: string
  lifecycle_state: string
  concern_labels: string[]
  safety_level: 'STANDARD' | 'ELEVATED' | 'URGENT_ESCALATION'
  urgent_escalation_required: boolean
  preferred_language: string
  status_history: Array<{
    event_id: string
    from_state: string | null
    to_state: string
    actor_kind: string
    reason_code: string
    redacted_note: string
    created_at: string
  }>
  safety?: {
    safety_level: string
    urgent_escalation_required: boolean
    support_message: string
    emergency_contacts?: string[]
  }
  created_at: string
  updated_at: string
  deduplicated_existing?: boolean
}

export interface NyayaAssignedCaseSummary {
  protected_case_id: string
  tracking_ref: string
  routing_track: string
  concern_labels: string[]
  safety_level: 'STANDARD' | 'ELEVATED' | 'URGENT_ESCALATION'
  urgent_escalation_required: boolean
  lifecycle_state: string
  redacted_summary: string
  assignment_id: string
  case_version: number
  created_at: string
}

export interface NyayaPartnerSummary {
  partner_id: string
  partner_code: string
  organization_name: string
  partner_class: 'STATUTORY_AUTHORITY' | 'SUPPORT_PARTNER'
  authority_type: string
  can_determine_legal_outcome: boolean
  legal_jurisdiction: string
  geographic_coverage: string[]
  complaint_types_handled: string[]
  authorized_referral_channels: string[]
  verification_status: string
  is_active: boolean
  data_origin: 'SYNTHETIC_DEMO' | 'VERIFIED_REAL'
  eligible_for_live_referral: boolean
}

export interface NyayaOfficerProfile {
  officer_user_id: string
  display_name: string
  is_active: boolean
  can_handle_sensitive_cases: boolean
  can_manage_directory: boolean
  jurisdiction_scope: string
  covered_talukas: string[]
  specializations: string[]
  availability_status: string
  max_concurrent_cases: number
  active_workload: number
}

export interface NyayaPrivateNote {
  note_id: string
  protected_case_id: string
  author_officer_user_id: string
  note_text: string
  created_at: string
}

export interface NyayaRecommendation {
  recommendation_id: string
  protected_case_id: string
  tracking_ref: string
  concern_labels: string[]
  recommended_partners: Array<{
    partner_code: string
    organization_name: string
    partner_class: string
    rank_score: number
    rank_reason: string
    data_origin: string
  }>
  legal_frameworks: string[]
  citations: Array<{
    source_code: string
    title: string
    issuing_body: string
    jurisdiction: string
    status: string
    source_url: string
  }>
  draft_referral_text: string
  justification: string
  approval_status: string
  requires_qualified_human_review: boolean
  created_at: string
}

export interface NyayaReferralView {
  referral_id: string
  protected_case_id: string
  tracking_ref: string
  recommendation_id: string
  partner_code: string
  partner_name: string
  partner_class: string
  approved_channel: string
  referral_state: string
  external_reference: string | null
  is_simulated: boolean
  redacted_citizen_status: string
  created_at: string
  updated_at: string
}

export interface NyayaCitizenReferralStatus {
  tracking_ref: string
  referral_state: string
  partner_class: string
  has_external_reference: boolean
  redacted_status_message: string
  is_simulated: boolean
  updated_at: string
}

export interface NyayaCitizenOutcomeView {
  outcome_id: string
  tracking_ref: string
  partner_code: string
  outcome_status: string
  redacted_outcome_summary: string
  external_reference_present: boolean
  admin_case_state: string
  acknowledgement_is_not_agreement: boolean
  verified_at: string | null
}

async function parseJsonOrThrow<T>(res: Response, fallback: string): Promise<T> {
  if (res.ok) return (await res.json()) as T
  let message = `${fallback} (HTTP ${res.status})`
  try {
    const body = (await res.json()) as { detail?: string | { message?: string } }
    if (typeof body.detail === 'string') message = body.detail
    else if (body.detail && typeof body.detail.message === 'string') message = body.detail.message
  } catch {
    // keep fallback
  }
  const err = new Error(message) as Error & { status?: number }
  err.status = res.status
  throw err
}

// Module 1 — Health & Citizen Protected Intake
export async function fetchNyayaHealth(): Promise<NyayaHealthResponse> {
  const res = await featureAuthFetch('/nyaya/health')
  return parseJsonOrThrow<NyayaHealthResponse>(res, 'Failed to check Nyaya availability')
}

export async function submitProtectedIntake(payload: {
  complaint_text: string
  preferred_language: 'en' | 'hi' | 'mr'
  idempotency_key?: string
}): Promise<NyayaProtectedCaseCitizenView> {
  const res = await featureAuthFetch('/nyaya/intake', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })
  return parseJsonOrThrow<NyayaProtectedCaseCitizenView>(res, 'Protected submission failed')
}

export async function fetchMyProtectedCases(): Promise<NyayaProtectedCaseCitizenView[]> {
  const res = await featureAuthFetch('/nyaya/my-cases')
  return parseJsonOrThrow<NyayaProtectedCaseCitizenView[]>(res, 'Could not load protected cases')
}

export async function fetchCitizenReferralStatuses(trackingRef: string): Promise<NyayaCitizenReferralStatus[]> {
  const res = await featureAuthFetch(`/nyaya/referrals/my-status/${encodeURIComponent(trackingRef)}`)
  return parseJsonOrThrow<NyayaCitizenReferralStatus[]>(res, 'Could not load referral statuses')
}

export async function fetchCitizenOutcomes(trackingRef: string): Promise<NyayaCitizenOutcomeView[]> {
  const res = await featureAuthFetch(`/nyaya/outcomes/my-outcomes/${encodeURIComponent(trackingRef)}`)
  return parseJsonOrThrow<NyayaCitizenOutcomeView[]>(res, 'Could not load outcomes')
}

export async function submitCitizenOutcomeResponse(
  trackingRef: string,
  payload: {
    outcome_id: string
    response_kind:
      | 'ACKNOWLEDGED_RECEIPT'
      | 'EXPRESS_DISSATISFACTION'
      | 'REQUEST_CLARIFICATION'
      | 'SUBMIT_ADDITIONAL_INFO'
      | 'REQUEST_APPEAL_ASSISTANCE'
    message: string
  },
): Promise<unknown> {
  const res = await featureAuthFetch(`/nyaya/outcomes/my-outcomes/${encodeURIComponent(trackingRef)}/respond`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })
  return parseJsonOrThrow<unknown>(res, 'Could not submit response')
}

// Module 2 — Officer Queue, Notes, Conflicts, Officers & Directory
export async function fetchMyAssignedNyayaCases(): Promise<NyayaAssignedCaseSummary[]> {
  const res = await featureAuthFetch('/nyaya/coordination/my-assigned-cases')
  const data = await parseJsonOrThrow<
    NyayaAssignedCaseSummary[] | { cases?: NyayaAssignedCaseSummary[]; items?: NyayaAssignedCaseSummary[] }
  >(res, 'Could not load assigned protected cases')
  if (Array.isArray(data)) return data
  return data.cases ?? data.items ?? []
}

export async function fetchCasePrivateNotes(caseId: string): Promise<NyayaPrivateNote[]> {
  const res = await featureAuthFetch(`/nyaya/coordination/cases/${encodeURIComponent(caseId)}/notes`)
  return parseJsonOrThrow<NyayaPrivateNote[]>(res, 'Could not load private notes')
}

export async function createCasePrivateNote(caseId: string, noteText: string): Promise<NyayaPrivateNote> {
  const res = await featureAuthFetch(`/nyaya/coordination/cases/${encodeURIComponent(caseId)}/notes`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ note_text: noteText }),
  })
  return parseJsonOrThrow<NyayaPrivateNote>(res, 'Could not save private note')
}

export async function declareNyayaConflict(payload: {
  protected_case_id: string
  officer_user_id: string
  conflict_type: string
  reason_redacted: string
}): Promise<unknown> {
  const res = await featureAuthFetch('/nyaya/coordination/conflicts', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })
  return parseJsonOrThrow<unknown>(res, 'Could not declare conflict')
}

export async function requestNyayaReassignment(payload: {
  protected_case_id: string
  reason_code: string
}): Promise<unknown> {
  const res = await featureAuthFetch('/nyaya/coordination/assignments', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })
  return parseJsonOrThrow<unknown>(res, 'Could not request reassignment')
}

export async function fetchNyayaPartners(onlyActive = false): Promise<NyayaPartnerSummary[]> {
  const res = await featureAuthFetch(`/nyaya/coordination/partners?only_active=${onlyActive ? 'true' : 'false'}`)
  return parseJsonOrThrow<NyayaPartnerSummary[]>(res, 'Could not load referral partners')
}

export async function upsertNyayaPartner(payload: {
  partner_code: string
  organization_name: string
  partner_class: 'STATUTORY_AUTHORITY' | 'SUPPORT_PARTNER'
  authority_type: string
  legal_jurisdiction: string
  geographic_coverage: string[]
  complaint_types_handled: string[]
  authorized_referral_channels: string[]
  verification_status: string
  is_active: boolean
  data_origin: 'SYNTHETIC_DEMO' | 'VERIFIED_REAL'
}): Promise<NyayaPartnerSummary> {
  const res = await featureAuthFetch('/nyaya/coordination/partners', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })
  return parseJsonOrThrow<NyayaPartnerSummary>(res, 'Could not save referral partner')
}

export async function fetchNyayaOfficers(): Promise<NyayaOfficerProfile[]> {
  const res = await featureAuthFetch('/nyaya/coordination/officers')
  return parseJsonOrThrow<NyayaOfficerProfile[]>(res, 'Could not load Nyaya officers')
}

export async function upsertNyayaOfficer(payload: {
  officer_user_id: string
  display_name: string
  is_active: boolean
  can_handle_sensitive_cases: boolean
  can_manage_directory: boolean
  jurisdiction_scope: string
  specializations: string[]
}): Promise<NyayaOfficerProfile> {
  const res = await featureAuthFetch('/nyaya/coordination/officers', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })
  return parseJsonOrThrow<NyayaOfficerProfile>(res, 'Could not save officer profile')
}

// Module 3 — Legal Assistant Recommendations & Approval
export async function generateNyayaRecommendation(
  caseId: string,
  jurisdiction: string,
): Promise<NyayaRecommendation> {
  const res = await featureAuthFetch(`/nyaya/assistant/cases/${encodeURIComponent(caseId)}/recommend`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ jurisdiction, include_synthetic_partners: true }),
  })
  return parseJsonOrThrow<NyayaRecommendation>(res, 'Could not generate recommendation')
}

export async function fetchCaseRecommendations(caseId: string): Promise<NyayaRecommendation[]> {
  const res = await featureAuthFetch(`/nyaya/assistant/cases/${encodeURIComponent(caseId)}/recommendations`)
  return parseJsonOrThrow<NyayaRecommendation[]>(res, 'Could not load recommendations')
}

export async function decideNyayaRecommendation(
  recommendationId: string,
  decision: 'APPROVE' | 'REJECT',
  decisionNote: string,
): Promise<unknown> {
  const res = await featureAuthFetch(
    `/nyaya/assistant/recommendations/${encodeURIComponent(recommendationId)}/decision`,
    {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ decision, decision_note: decisionNote }),
    },
  )
  return parseJsonOrThrow<unknown>(res, 'Could not record recommendation decision')
}

// Module 4 — Confidential Referrals & Simulated Dispatch
export async function fetchCaseReferrals(caseId: string): Promise<NyayaReferralView[]> {
  const res = await featureAuthFetch(`/nyaya/referrals/cases/${encodeURIComponent(caseId)}`)
  return parseJsonOrThrow<NyayaReferralView[]>(res, 'Could not load referrals')
}

export async function createSimulatedReferral(payload: {
  protected_case_id: string
  recommendation_id: string
  partner_code: string
  approved_channel: string
  draft_text: string
  consent_confirmed: boolean
  idempotency_key: string
}): Promise<NyayaReferralView> {
  const res = await featureAuthFetch('/nyaya/referrals', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })
  return parseJsonOrThrow<NyayaReferralView>(res, 'Could not create confidential referral')
}

export async function dispatchReferralSimulated(referralId: string): Promise<NyayaReferralView> {
  const res = await featureAuthFetch(`/nyaya/referrals/${encodeURIComponent(referralId)}/dispatch-simulated`, {
    method: 'POST',
  })
  return parseJsonOrThrow<NyayaReferralView>(res, 'Could not simulate dispatch')
}

// Module 5 — Outcomes & Administrative Closure
export async function recordOfficialOutcome(payload: {
  protected_case_id: string
  referral_id: string
  partner_code: string
  external_reference?: string
  issuing_authority: string
  outcome_summary: string
}): Promise<{ outcome_id: string }> {
  const res = await featureAuthFetch('/nyaya/outcomes', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })
  return parseJsonOrThrow<{ outcome_id: string }>(res, 'Could not record official outcome')
}

export async function verifyOfficialOutcome(
  outcomeId: string,
  verified: boolean,
  verificationNote: string,
): Promise<unknown> {
  const res = await featureAuthFetch(`/nyaya/outcomes/${encodeURIComponent(outcomeId)}/verify`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ verified, verification_note: verificationNote }),
  })
  return parseJsonOrThrow<unknown>(res, 'Could not verify outcome')
}

export async function authorizeNyayaAdminClosure(
  caseId: string,
  closureBasis: string,
  externalProceedingNote: string,
): Promise<unknown> {
  const res = await featureAuthFetch(`/nyaya/outcomes/cases/${encodeURIComponent(caseId)}/close`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      closure_basis: closureBasis,
      external_proceeding_note: externalProceedingNote,
    }),
  })
  return parseJsonOrThrow<unknown>(res, 'Could not authorize administrative closure')
}
