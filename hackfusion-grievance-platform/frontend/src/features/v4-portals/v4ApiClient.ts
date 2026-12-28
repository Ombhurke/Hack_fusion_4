/**
 * Typed scoped API client for Developer B's v4.1 routers:
 * - /v4/proof
 * - /v4/consultation
 * - /v4/notices
 * - /v4/coverage
 * - /v4/review
 * - /v4/recurrence
 * - /v4/studio
 *
 * Security & honesty invariants:
 * - Zero fake fallbacks or client-derived authority; always sends Bearer token.
 * - Classifies HTTP errors explicitly (forbidden, stale, unavailable, too_large, invalid, failed).
 * - Checks upload byte cap client-side before sending multipart requests (server re-enforces).
 */

import type { CitizenOutcomeOption } from '../v4-consultation'
import type { NoticeReceiptItemView } from '../v4-notices'
import type { ProofEvidenceItemView } from '../v4-proof'
import type { RecurrenceCandidateView } from '../v4-recurrence'
import type { ReviewDeskDecision } from '../v4-review'
import type { StudioDeptCode, StudioPolicyPreset } from '../v4-studio'

export const MAX_PROOF_UPLOAD_BYTES = 10 * 1024 * 1024

const _DEFAULT_ORIGIN = (
  (import.meta.env.VITE_API_BASE_URL as string | undefined)?.trim() || 'http://127.0.0.1:8000'
).replace(/\/+$/, '')
export const DEFAULT_V4_API_BASE_URL = `${_DEFAULT_ORIGIN}/api/v1`

export type V4ApiErrorKind =
  | 'forbidden'
  | 'stale'
  | 'unavailable'
  | 'too_large'
  | 'invalid'
  | 'failed'

export type V4ApiResult<T> =
  | { ok: true; data: T; httpStatus: number }
  | { ok: false; kind: V4ApiErrorKind; message: string; httpStatus: number | null }

function classifyHttpError(status: number, fallback: string): V4ApiErrorKind {
  if (status === 401 || status === 403) return 'forbidden'
  if (status === 409) return 'stale'
  if (status === 404 || status === 501 || status === 503) return 'unavailable'
  if (status === 413) return 'too_large'
  if (status === 400 || status === 422) return 'invalid'
  return fallback ? 'failed' : 'failed'
}

async function readErrorDetail(res: Response): Promise<string> {
  try {
    const body = (await res.json()) as {
      detail?: unknown
      message?: unknown
      error_code?: unknown
    }
    if (typeof body.detail === 'string' && body.detail.trim()) return body.detail
    if (body.detail && typeof body.detail === 'object') {
      const obj = body.detail as { message?: unknown; error_code?: unknown }
      if (typeof obj.message === 'string' && obj.message.trim()) {
        return typeof obj.error_code === 'string' && obj.error_code.trim()
          ? `${obj.message} (${obj.error_code})`
          : obj.message
      }
    }
    if (typeof body.message === 'string' && body.message.trim()) return body.message
  } catch {
    // Response may be empty or non-JSON; fall through to HTTP status text.
  }
  if (res.status === 401 || res.status === 403) {
    return 'Access denied by server authorization policy.'
  }
  if (res.status === 404 || res.status === 501 || res.status === 503) {
    return 'This v4 endpoint is not yet registered on the backend.'
  }
  if (res.status === 409) {
    return 'Case packet changed or conflict detected. Refresh required.'
  }
  if (res.status === 413) {
    return 'File exceeds the maximum upload size (10 MB).'
  }
  return `Request failed (HTTP ${res.status}).`
}

async function v4FetchJson<T>(
  url: string,
  authToken: string,
  init: RequestInit = {},
): Promise<V4ApiResult<T>> {
  try {
    const headers = new Headers(init.headers)
    headers.set('Authorization', `Bearer ${authToken}`)
    headers.set('Accept', 'application/json')
    if (init.body && !(init.body instanceof FormData) && !headers.has('Content-Type')) {
      headers.set('Content-Type', 'application/json')
    }
    const res = await fetch(url, { ...init, headers })
    if (!res.ok) {
      const message = await readErrorDetail(res)
      return {
        ok: false,
        kind: classifyHttpError(res.status, message),
        message,
        httpStatus: res.status,
      }
    }
    if (res.status === 204) {
      return { ok: true, data: undefined as T, httpStatus: res.status }
    }
    const data = (await res.json()) as T
    return { ok: true, data, httpStatus: res.status }
  } catch (err) {
    return {
      ok: false,
      kind: 'failed',
      message:
        err instanceof Error && err.message.trim()
          ? err.message
          : 'Network error communicating with backend.',
      httpStatus: null,
    }
  }
}

// ---------------------------------------------------------------------------
// B02 Proof DTOs & Actions
// ---------------------------------------------------------------------------

interface ProofEvidenceApiDto {
  evidence_id: string
  package_id: string
  package_version: number
  case_id: string
  source_role: string
  original_filename: string
  verified_mime_type: string
  upload_state: 'STAGED' | 'FINALIZED' | 'QUARANTINED'
  received_at: string
  flagged_reuse: boolean
  reuse_reason?: string | null
  quarantine_reason?: string | null
  authorized_derivative_id?: string | null
}

export interface SignedProofLinkDto {
  evidence_id: string
  derivative_id: string
  role_scope: string
  signed_url: string
  expires_at: string
  consultation_due_at?: string | null
}

function mapProofEvidence(dto: ProofEvidenceApiDto): ProofEvidenceItemView {
  return {
    evidenceId: dto.evidence_id,
    filename: dto.original_filename,
    verifiedMimeType: dto.verified_mime_type,
    uploadState: dto.upload_state,
    sourceRole: dto.source_role,
    receivedAtIso: dto.received_at,
    flaggedReuse: dto.flagged_reuse,
    reuseReason: dto.reuse_reason ?? null,
    quarantineReason: dto.quarantine_reason ?? null,
  }
}

export async function fetchProofPackageEvidence(params: {
  packageId: string
  authToken: string
  apiBaseUrl?: string
  signal?: AbortSignal
}): Promise<V4ApiResult<ProofEvidenceItemView[]>> {
  const base = params.apiBaseUrl ?? DEFAULT_V4_API_BASE_URL
  const res = await v4FetchJson<ProofEvidenceApiDto[]>(
    `${base}/v4/proof/packages/${encodeURIComponent(params.packageId)}/evidence`,
    params.authToken,
    { method: 'GET', signal: params.signal },
  )
  if (!res.ok) return res
  return { ok: true, data: res.data.map(mapProofEvidence), httpStatus: res.httpStatus }
}

export async function uploadProofEvidenceFile(params: {
  packageId: string
  caseId: string
  packageVersion: number
  attemptNumber: number
  cycleId?: string | null
  file: File
  idempotencyKey: string
  authToken: string
  apiBaseUrl?: string
}): Promise<V4ApiResult<ProofEvidenceItemView>> {
  if (params.file.size > MAX_PROOF_UPLOAD_BYTES) {
    return {
      ok: false,
      kind: 'too_large',
      message: 'Selected file exceeds the 10 MB upload limit.',
      httpStatus: 413,
    }
  }
  const base = params.apiBaseUrl ?? DEFAULT_V4_API_BASE_URL
  const form = new FormData()
  form.append('file', params.file)
  form.append('case_id', params.caseId)
  form.append('package_version', String(params.packageVersion))
  form.append('attempt_number', String(params.attemptNumber))
  if (params.cycleId) form.append('cycle_id', params.cycleId)
  form.append('finalize', 'true')

  const res = await v4FetchJson<ProofEvidenceApiDto>(
    `${base}/v4/proof/packages/${encodeURIComponent(params.packageId)}/evidence`,
    params.authToken,
    {
      method: 'POST',
      headers: { 'Idempotency-Key': params.idempotencyKey },
      body: form,
    },
  )
  if (!res.ok) return res
  return { ok: true, data: mapProofEvidence(res.data), httpStatus: res.httpStatus }
}

export async function refreshSignedProofLink(params: {
  evidenceId: string
  authToken: string
  apiBaseUrl?: string
}): Promise<V4ApiResult<SignedProofLinkDto>> {
  const base = params.apiBaseUrl ?? DEFAULT_V4_API_BASE_URL
  return v4FetchJson<SignedProofLinkDto>(
    `${base}/v4/proof/evidence/${encodeURIComponent(params.evidenceId)}/signed-link`,
    params.authToken,
    { method: 'POST' },
  )
}

// ---------------------------------------------------------------------------
// B04 Milestone Notices
// ---------------------------------------------------------------------------

interface NoticeReceiptApiDto {
  action_id: string
  channel: 'in_app' | 'email' | 'sms' | 'webhook_disabled'
  receipt_status: 'queued' | 'sent' | 'delivered' | 'failed' | 'uncertain' | 'suppressed'
  template_revision: string
  recorded_at: string
  delivered_at?: string | null
  error_class?: string | null
  redacted_facts?: Record<string, string>
}

export async function fetchCaseNoticeReceipts(params: {
  caseId: string
  authToken: string
  apiBaseUrl?: string
  signal?: AbortSignal
}): Promise<V4ApiResult<NoticeReceiptItemView[]>> {
  const base = params.apiBaseUrl ?? DEFAULT_V4_API_BASE_URL
  const res = await v4FetchJson<NoticeReceiptApiDto[]>(
    `${base}/v4/notices/cases/${encodeURIComponent(params.caseId)}/receipts`,
    params.authToken,
    { method: 'GET', signal: params.signal },
  )
  if (!res.ok) return res
  return {
    ok: true,
    httpStatus: res.httpStatus,
    data: res.data.map((r) => ({
      actionId: r.action_id,
      channel: r.channel,
      receiptStatus: r.receipt_status,
      templateRevision: r.template_revision,
      recordedAtIso: r.recorded_at,
      deliveredAtIso: r.delivered_at ?? null,
      errorClass: r.error_class ?? null,
      previewMessage:
        r.redacted_facts?.message ??
        r.redacted_facts?.milestone ??
        'Milestone notification recorded',
    })),
  }
}

// ---------------------------------------------------------------------------
// B05 Consultation Replies
// ---------------------------------------------------------------------------

export interface ConsultationReplyOutcomeDto {
  reply: {
    reply_id: string
    cycle_id: string
    case_id: string
    outcome: CitizenOutcomeOption
    server_received_at: string
    is_late: boolean
    is_effective: boolean
  }
  immediate_work_required: boolean
  triggers_stale_packet_recheck: boolean
  cutoff_race_audit_note?: string | null
}

export async function submitConsultationReply(params: {
  cycleId: string
  caseId: string
  epoch: number
  outcome: CitizenOutcomeOption
  note?: string | null
  segmentHint?: string | null
  authToken: string
  apiBaseUrl?: string
}): Promise<V4ApiResult<ConsultationReplyOutcomeDto>> {
  const base = params.apiBaseUrl ?? DEFAULT_V4_API_BASE_URL
  return v4FetchJson<ConsultationReplyOutcomeDto>(
    `${base}/v4/consultation/cycles/${encodeURIComponent(params.cycleId)}/replies`,
    params.authToken,
    {
      method: 'POST',
      body: JSON.stringify({
        case_id: params.caseId,
        epoch: params.epoch,
        outcome: params.outcome,
        note: params.note ?? null,
        segment_hint: params.segmentHint ?? null,
      }),
    },
  )
}

// ---------------------------------------------------------------------------
// B06 Coverage Snapshots (staff-only)
// ---------------------------------------------------------------------------

export interface CoverageEvaluationApiDto {
  snapshot: {
    snapshot_id: string
    cycle_id: string
    evidence_version: number
    eligible_cohort_count: number
    responded_count: number
    confirmed_count: number
    partial_count: number
    denied_count: number
    unsure_count: number
    timed_out_count: number
    unreachable_count: number
    unresolved_segments: string[]
  }
  localized_followup_proposals: string[]
}

export async function fetchLatestCycleCoverage(params: {
  cycleId: string
  authToken: string
  apiBaseUrl?: string
  signal?: AbortSignal
}): Promise<V4ApiResult<CoverageEvaluationApiDto | null>> {
  const base = params.apiBaseUrl ?? DEFAULT_V4_API_BASE_URL
  return v4FetchJson<CoverageEvaluationApiDto | null>(
    `${base}/v4/coverage/cycles/${encodeURIComponent(params.cycleId)}/latest`,
    params.authToken,
    { method: 'GET', signal: params.signal },
  )
}

// ---------------------------------------------------------------------------
// B07 Independent Review Desk
// ---------------------------------------------------------------------------

export interface ReviewQueueEntryApiDto {
  packet: {
    packet_id: string
    version: number
    case_id: string
    epoch: number
    rule_id: string
    blockers: string[]
    digest: string
    requires_independent_review: boolean
  }
  prior_failed_repairs: number
  status: 'PENDING' | 'HOLD_NO_REVIEWER' | 'DECIDED' | 'FORMAL_ADJUDICATION' | 'STALE'
  due_supervisor_action: boolean
  formal_adjudication_required: boolean
}

export async function fetchCaseReviewEntries(params: {
  caseId: string
  authToken: string
  apiBaseUrl?: string
  signal?: AbortSignal
}): Promise<V4ApiResult<ReviewQueueEntryApiDto[]>> {
  const base = params.apiBaseUrl ?? DEFAULT_V4_API_BASE_URL
  return v4FetchJson<ReviewQueueEntryApiDto[]>(
    `${base}/v4/review/cases/${encodeURIComponent(params.caseId)}/entries`,
    params.authToken,
    { method: 'GET', signal: params.signal },
  )
}

export async function submitIndependentReviewDecision(params: {
  packetId: string
  packetVersion: number
  matchingDigest: string
  decision: ReviewDeskDecision
  rationale: string
  authToken: string
  apiBaseUrl?: string
}): Promise<V4ApiResult<Record<string, unknown>>> {
  const base = params.apiBaseUrl ?? DEFAULT_V4_API_BASE_URL
  return v4FetchJson<Record<string, unknown>>(
    `${base}/v4/review/packets/${encodeURIComponent(params.packetId)}/decisions`,
    params.authToken,
    {
      method: 'POST',
      body: JSON.stringify({
        packet_version: params.packetVersion,
        matching_digest: params.matchingDigest,
        decision: params.decision,
        rationale: params.rationale,
      }),
    },
  )
}

// ---------------------------------------------------------------------------
// B08 Recurrence Watches & Candidates (read-only staff)
// ---------------------------------------------------------------------------

export interface RecurrenceWatchApiDto {
  watch_id: string
  case_id: string
  prior_resolution_id: string
  asset_or_segment_id: string
  expires_at: string
  active: boolean
}

interface RecurrenceMatchApiDto {
  classification: RecurrenceCandidateView['classification']
  candidate_event?: {
    dispute_or_recurrence_id: string
    prior_resolution_id: string
    recorded_at: string
  } | null
}

export async function fetchCaseRecurrenceWatches(params: {
  caseId: string
  authToken: string
  apiBaseUrl?: string
  signal?: AbortSignal
}): Promise<V4ApiResult<RecurrenceWatchApiDto[]>> {
  const base = params.apiBaseUrl ?? DEFAULT_V4_API_BASE_URL
  return v4FetchJson<RecurrenceWatchApiDto[]>(
    `${base}/v4/recurrence/cases/${encodeURIComponent(params.caseId)}/watches`,
    params.authToken,
    { method: 'GET', signal: params.signal },
  )
}

export async function fetchWatchCandidates(params: {
  watchId: string
  assetOrSegmentId: string
  priorResolutionId: string
  authToken: string
  apiBaseUrl?: string
  signal?: AbortSignal
}): Promise<V4ApiResult<RecurrenceCandidateView[]>> {
  const base = params.apiBaseUrl ?? DEFAULT_V4_API_BASE_URL
  const res = await v4FetchJson<RecurrenceMatchApiDto[]>(
    `${base}/v4/recurrence/watches/${encodeURIComponent(params.watchId)}/candidates`,
    params.authToken,
    { method: 'GET', signal: params.signal },
  )
  if (!res.ok) return res
  return {
    ok: true,
    httpStatus: res.httpStatus,
    data: res.data.map((m, idx) => ({
      id: m.candidate_event?.dispute_or_recurrence_id ?? `${params.watchId}-c-${idx}`,
      assetOrSegmentId: params.assetOrSegmentId,
      classification: m.classification,
      priorResolutionId: m.candidate_event?.prior_resolution_id ?? params.priorResolutionId,
      occurredAtIso: m.candidate_event?.recorded_at ?? '',
    })),
  }
}

// ---------------------------------------------------------------------------
// B09b Employee Policy Studio
// ---------------------------------------------------------------------------

export interface StudioRevisionApiDto {
  revision_id: string
  version: number
  department_code: StudioDeptCode
  policy: {
    department_code: StudioDeptCode
    employee_name: string
    model_name: string
    rubric_version: string
    photo_required: boolean
    consultation_days: number
    max_tool_calls: number
    allowed_sources: string[]
    allowed_tools: string[]
    sensitive_auto_close: false
  }
  published_by: string
  published_at: string
  status: 'ACTIVE' | 'ROLLED_BACK' | 'SUPERSEDED'
}

export interface StudioValidationReportDto {
  valid: boolean
  errors: string[]
  warnings: string[]
}

function toStudioDraftBody(draft: StudioPolicyPreset & { modelName: string }) {
  return {
    department_code: draft.departmentCode,
    employee_name: `${draft.departmentName} Coordinator`,
    model_name: draft.modelName,
    rubric_version: draft.rubricVersion,
    photo_required: draft.photoRequired,
    consultation_days: draft.consultationDays,
    max_tool_calls: 6,
    allowed_sources: ['department_sop', 'case_history'],
    allowed_tools: ['case.get', 'knowledge.retrieve', 'detect_related_incidents'],
    sensitive_auto_close: false,
  }
}

export async function fetchStudioRevisions(params: {
  departmentCode: StudioDeptCode
  authToken: string
  apiBaseUrl?: string
  signal?: AbortSignal
}): Promise<V4ApiResult<StudioRevisionApiDto[]>> {
  const base = params.apiBaseUrl ?? DEFAULT_V4_API_BASE_URL
  return v4FetchJson<StudioRevisionApiDto[]>(
    `${base}/v4/studio/${encodeURIComponent(params.departmentCode)}/revisions`,
    params.authToken,
    { method: 'GET', signal: params.signal },
  )
}

export async function validateStudioPolicyDraft(params: {
  draft: StudioPolicyPreset & { modelName: string }
  authToken: string
  apiBaseUrl?: string
}): Promise<V4ApiResult<StudioValidationReportDto>> {
  const base = params.apiBaseUrl ?? DEFAULT_V4_API_BASE_URL
  return v4FetchJson<StudioValidationReportDto>(`${base}/v4/studio/validate`, params.authToken, {
    method: 'POST',
    body: JSON.stringify(toStudioDraftBody(params.draft)),
  })
}

export async function simulateStudioPolicyDraft(params: {
  draft: StudioPolicyPreset & { modelName: string }
  authToken: string
  apiBaseUrl?: string
}): Promise<V4ApiResult<Record<string, unknown>>> {
  const base = params.apiBaseUrl ?? DEFAULT_V4_API_BASE_URL
  return v4FetchJson<Record<string, unknown>>(`${base}/v4/studio/simulate`, params.authToken, {
    method: 'POST',
    body: JSON.stringify(toStudioDraftBody(params.draft)),
  })
}

export async function publishStudioPolicyDraft(params: {
  draft: StudioPolicyPreset & { modelName: string }
  authToken: string
  apiBaseUrl?: string
}): Promise<V4ApiResult<StudioRevisionApiDto>> {
  const base = params.apiBaseUrl ?? DEFAULT_V4_API_BASE_URL
  return v4FetchJson<StudioRevisionApiDto>(`${base}/v4/studio/publish`, params.authToken, {
    method: 'POST',
    body: JSON.stringify(toStudioDraftBody(params.draft)),
  })
}

export async function rollbackStudioPolicyRevision(params: {
  departmentCode: StudioDeptCode
  targetRevisionId: string
  authToken: string
  apiBaseUrl?: string
}): Promise<V4ApiResult<StudioRevisionApiDto>> {
  const base = params.apiBaseUrl ?? DEFAULT_V4_API_BASE_URL
  return v4FetchJson<StudioRevisionApiDto>(
    `${base}/v4/studio/${encodeURIComponent(params.departmentCode)}/rollback/${encodeURIComponent(params.targetRevisionId)}`,
    params.authToken,
    { method: 'POST' },
  )
}

export type WorkOrderDecisionKind = 'APPROVE' | 'REQUEST_CHANGES' | 'CANCEL'

export interface WorkOrderDecisionResponseDto {
  caseId: string
  taskId: string
  status: string
  taskRevision: number
  officerReviewed: boolean
  owningOfficerId: string | null
  threadStatus: string
  checkpointCursor: string
  resumeJobId: string | null
  eventId: string
  deliveryModeNotice?: string | null
}

export async function submitWorkOrderDecision(params: {
  role: 'officer' | 'supervisor' | 'admin'
  caseId: string
  taskId: string
  expectedTaskRevision: number
  expectedEpoch: number
  decision: WorkOrderDecisionKind
  rationale: string
  authToken: string
  apiBaseUrl?: string
}): Promise<V4ApiResult<WorkOrderDecisionResponseDto>> {
  const base = params.apiBaseUrl ?? DEFAULT_V4_API_BASE_URL
  return v4FetchJson<WorkOrderDecisionResponseDto>(
    `${base}/v4/workspace/${encodeURIComponent(params.role)}/cases/${encodeURIComponent(params.caseId)}/work-order/decision`,
    params.authToken,
    {
      method: 'POST',
      body: JSON.stringify({
        taskId: params.taskId,
        expectedTaskRevision: params.expectedTaskRevision,
        expectedEpoch: params.expectedEpoch,
        decision: params.decision,
        rationale: params.rationale,
      }),
    },
  )
}

// ---------------------------------------------------------------------------
// V4 Lifecycle Coordination DTOs & Actions
// ---------------------------------------------------------------------------

export interface MatchedDirectoryContactDto {
  dbId: string
  contactId: string
  fullName: string
  designation: string
  fieldTeam: string
  email: string
  emailValid?: boolean
  allowedChannels?: string[]
  preferredChannel?: 'email' | 'whatsapp' | 'both'
  whatsappPhoneMasked?: string | null
  whatsappPhoneValid?: boolean
  whatsappOptInStatus?: string
  whatsappWindowActive?: boolean
  whatsappReady?: boolean
  whatsappBlockedReason?: string | null
  jurisdictionLabel?: string | null
  zoneOrWard?: string | null
  responsibilities: string
  limitations?: string | null
  availability?: string | null
  documentVersionId: string
  rowNumber: number
  score: number
  matchReasons: string[]
  isSelected: boolean
}

export interface CoordinationMailboxHealthDto {
  connected: boolean
  mailboxId?: string | null
  emailAddress?: string | null
  status: string
  lastSyncError?: string | null
  deliveryMode: string
  deliveryNotice: string
  canSendLive: boolean
  disabledReason?: string | null
}

export interface CoordinationAttachmentDto {
  id: string
  filename: string
  mimeType: string
  sizeBytes: number
  scanStatus: string
}

export interface CoordinationDraftDto {
  outboundEmailId: string
  commId?: string | null
  sendStatus: string
  recipientEmail: string
  recipientName?: string | null
  recipientDesignation?: string | null
  contactId?: string | null
  subject: string
  bodyText: string
  rfc822MessageId: string
  providerMessageId?: string | null
  providerThreadId?: string | null
  draftSource?: string | null
  errorDetail?: string | null
  sentAtIso?: string | null
  createdAtIso: string
  updatedAtIso: string
}

export interface CoordinationDispatchDto {
  dispatchId: string
  workOrderId: string
  responsiblePartyId: string
  recipientEmail: string
  contactVersion: string
  sendMode: string
  sendStatus: string
  rfc822MessageId: string
  providerMessageId?: string | null
  providerThreadId?: string | null
  ackDueIso?: string | null
  commitmentDueIso?: string | null
  createdAtIso: string
}

export interface CoordinationAttachmentDetailDto {
  filename: string
  mimeType?: string | null
  sizeBytes: number
  validationStatus: string
  evidenceKind: string
  sha256Prefix?: string | null
  exifStripped: boolean
  rejectionReason?: string | null
}

export interface CoordinationCommunicationDto {
  commId: string
  channel?: 'email' | 'whatsapp'
  providerLabel?: string | null
  maskedCounterparty?: string | null
  direction: string
  deliveryStatus: string
  senderEmail?: string | null
  recipientEmail?: string | null
  subject: string
  bodyText: string
  interpretation?: string | null
  interpretationSummary?: string | null
  semanticIntent?: string | null
  effectMode?: string | null
  dispositionReason?: string | null
  matchBasis?: string | null
  senderAuthFailed?: boolean
  displayBadge?: string | null
  displayTone?: 'neutral' | 'accent' | 'amber' | 'red' | 'slate' | null
  etaHint?: string | null
  assessmentSource?: string | null
  assessmentModel?: string | null
  recommendedNextAction?: string | null
  claimsCompletion?: boolean
  hasCompletionProof?: boolean
  rubricVersion?: string | null
  evidenceProfile?: string | null
  photoRequired?: boolean | null
  evidenceAdequacy?: string | null
  attachmentDetails?: CoordinationAttachmentDetailDto[]
  receivedAtIso?: string | null
  quarantineReason?: string | null
  providerThreadId?: string | null
  rfc822MessageId?: string | null
  inReplyTo?: string | null
  attachments: string[]
  sentAtIso?: string | null
  createdAtIso: string
}

export interface CoordinationTimersDto {
  officialSlaDueIso?: string | null
  acknowledgementDueIso?: string | null
  committedCompletionIso?: string | null
  citizenVerificationDueIso?: string | null
  reminderCount: number
  maxReminders: number
  ackOverdue: boolean
  commitmentOverdue: boolean
}

export interface CoordinationResolutionGateDto {
  canResolve: boolean
  blockingReasons: string[]
  currentEpoch: number
  currentCycleId?: string | null
  currentCycleStatus?: string | null
  effectiveCitizenOutcome?: string | null
  hasLateOrConflictingReply: boolean
  finalizedEvidenceCount: number
  adequateInboundEvidenceCount: number
  proofPackageId?: string | null
  proofPackageVersion?: number | null
  photoRequired: boolean
  isSensitive: boolean
  rubricVersion?: string | null
  requiresVerifiedEvidence: boolean
}

export interface CoordinationProofSummaryDto {
  packageId: string
  version: number
  requiresPhoto: boolean
  noPhotoNote?: string | null
  evidenceCount: number
  finalizedEvidenceCount?: number
  consultationDueIso?: string | null
}

export interface CoordinationEvidencePolicyDto {
  rubricVersion: string
  evidenceProfile: string
  photoRequired: boolean
  isSensitive?: boolean
  acceptableProofTypes: string[]
  missingProofGuidance: string
  policyNote?: string | null
}

export interface CoordinationConsultationSummaryDto {
  cycleId: string
  status: string
  evidenceVersion: number
  citizenDueIso: string
  officialSlaDueIso: string
  replyCount: number
  latestOutcome?: string | null
  latestNote?: string | null
  latestReceivedAtIso?: string | null
  waitActive?: boolean
  waitWakeAtIso?: string | null
  waitState?: 'pending_response' | 'response_received' | 'expired' | 'missing_wait'
  recoveredExisting?: boolean
}

export interface CoordinationEvidenceItemDto {
  sourceKind: 'v4_proof_evidence' | 'inbound_email_attachment'
  sourceRefId: string
  packageId?: string | null
  packageVersion?: number | null
  attemptNumber: number
  cycleId?: string | null
  filename: string
  mimeType: string
  sizeBytes: number
  contentSha256: string
  contentSha256Prefix: string
  sourceRole: string
  sourceReceiptLabel: string
  receivedAtIso: string
  uploadState: string
  flaggedReuse: boolean
  quarantineReason?: string | null
  formatStatus: string
  relevanceStatus: string
  adequacyStatus: string
  verificationStatus: string
  reviewRevision: number
  reviewerRole?: string | null
  reviewedAtIso?: string | null
  reviewRationale?: string | null
  countsTowardClosure: boolean
  canSignLink: boolean
  canReview: boolean
  reviewDisabledReason?: string | null
}

export interface EnsureProofPackageResponseDto {
  packageId: string
  version: number
  caseId: string
  attemptNumber: number
  cycleId?: string | null
  requiresPhoto: boolean
  created: boolean
}

export interface ReviewEvidenceResponseDto {
  verificationId: string
  caseId: string
  sourceKind: 'v4_proof_evidence' | 'inbound_email_attachment'
  sourceRefId: string
  decision: 'verified' | 'rejected'
  relevanceStatus: 'relevant' | 'irrelevant'
  adequacyStatus: string
  reviewRevision: number
  epoch: number
  packageVersion?: number | null
  contentSha256Prefix: string
  reviewerRole: string
  createdAtIso: string
  countsTowardClosure: boolean
}

export interface V4CoordinationSnapshotDto {
  caseId: string
  trackingRef: string
  officialStatus: string
  departmentCode: string
  departmentId: string
  workOrderTaskId?: string | null
  workOrderTitle?: string | null
  workOrderStatus?: string | null
  workOrderRevision: number
  workOrderOfficerReviewed?: boolean
  workOrderOwningOfficerId?: string | null
  workOrderBlockerReasons?: string[]
  epoch: number
  threadStatus?: string | null
  checkpointCursor?: string | null
  selectedContactId?: string | null
  contactMatchStatus: 'matched' | 'ambiguous' | 'not_found'
  contactMatchNote: string
  contractStatusLabel: string
  contacts: MatchedDirectoryContactDto[]
  mailbox: CoordinationMailboxHealthDto
  citizenAttachments: CoordinationAttachmentDto[]
  drafts: CoordinationDraftDto[]
  dispatches: CoordinationDispatchDto[]
  communications: CoordinationCommunicationDto[]
  timers: CoordinationTimersDto
  evidencePolicy?: CoordinationEvidencePolicyDto | null
  resolutionGate?: CoordinationResolutionGateDto | null
  evidenceItems?: CoordinationEvidenceItemDto[]
  proofSummary?: CoordinationProofSummaryDto | null
  consultationSummary?: CoordinationConsultationSummaryDto | null
  whatsappPreviewText?: string | null
  whatsappPreviewLang?: string
  nextRequiredAction: string
}

export interface ApproveAndSendDraftResponseDto {
  caseId: string
  outboundEmailId: string
  commId: string
  dispatchId?: string | null
  sendStatus: string
  providerMessageId?: string | null
  providerThreadId?: string | null
  rfc822MessageId: string
  threadStatus: string
  checkpointCursor: string
  ackDueIso?: string | null
  commitmentDueIso?: string | null
  errorDetail?: string | null
  selectedChannel?: 'email' | 'whatsapp' | 'both'
  whatsappDispatchId?: string | null
  whatsappStatus?: string | null
  gmailNotice?: string | null
}

export interface SyncRepliesResponseDto {
  caseId: string
  mailboxSynced: boolean
  fetchedCount: number
  correlatedCount: number
  quarantinedCount: number
  deduplicatedCount: number
  autoReplyIgnoredCount: number
  wokenThreads: number
  note: string
}

export interface FinalOfficerDecisionResponseDto {
  caseId: string
  decision: string
  officialStatus: string
  workOrderStatus?: string | null
  threadStatus?: string | null
  checkpointCursor?: string | null
  reviewPacketId?: string | null
  note: string
}

export async function fetchCaseCoordination(params: {
  role: 'officer' | 'supervisor' | 'admin'
  caseId: string
  authToken: string
  apiBaseUrl?: string
  signal?: AbortSignal
}): Promise<V4ApiResult<V4CoordinationSnapshotDto>> {
  const base = params.apiBaseUrl ?? DEFAULT_V4_API_BASE_URL
  return v4FetchJson<V4CoordinationSnapshotDto>(
    `${base}/v4/workspace/${encodeURIComponent(params.role)}/cases/${encodeURIComponent(params.caseId)}/coordination`,
    params.authToken,
    { method: 'GET', signal: params.signal },
  )
}

export async function saveCaseCoordinationDraft(params: {
  role: 'officer' | 'supervisor' | 'admin'
  caseId: string
  contactDbId: string
  subject?: string
  bodyText?: string
  outboundEmailId?: string | null
  authToken: string
  apiBaseUrl?: string
}): Promise<V4ApiResult<CoordinationDraftDto>> {
  const base = params.apiBaseUrl ?? DEFAULT_V4_API_BASE_URL
  return v4FetchJson<CoordinationDraftDto>(
    `${base}/v4/workspace/${encodeURIComponent(params.role)}/cases/${encodeURIComponent(params.caseId)}/coordination/draft`,
    params.authToken,
    {
      method: 'POST',
      body: JSON.stringify({
        contactDbId: params.contactDbId,
        subject: params.subject ?? null,
        bodyText: params.bodyText ?? null,
        outboundEmailId: params.outboundEmailId ?? null,
      }),
    },
  )
}

export async function approveAndSendCoordinationDraft(params: {
  role: 'officer' | 'supervisor' | 'admin'
  caseId: string
  outboundEmailId?: string | null
  contactDbId?: string | null
  selectedChannel?: 'email' | 'whatsapp' | 'both'
  subject?: string
  bodyText?: string
  whatsappBodyText?: string
  ackDueHours?: number
  commitmentDueHours?: number
  officerConfirmationNote?: string
  authToken: string
  apiBaseUrl?: string
}): Promise<V4ApiResult<ApproveAndSendDraftResponseDto>> {
  const base = params.apiBaseUrl ?? DEFAULT_V4_API_BASE_URL
  return v4FetchJson<ApproveAndSendDraftResponseDto>(
    `${base}/v4/workspace/${encodeURIComponent(params.role)}/cases/${encodeURIComponent(params.caseId)}/coordination/send`,
    params.authToken,
    {
      method: 'POST',
      body: JSON.stringify({
        outboundEmailId: params.outboundEmailId ?? null,
        contactDbId: params.contactDbId ?? null,
        selectedChannel: params.selectedChannel ?? 'email',
        subject: params.subject ?? null,
        bodyText: params.bodyText ?? null,
        whatsappBodyText: params.whatsappBodyText ?? null,
        ackDueHours: params.ackDueHours ?? 24,
        commitmentDueHours: params.commitmentDueHours ?? 72,
        officerConfirmationNote: params.officerConfirmationNote ?? '',
      }),
    },
  )
}

export async function syncCaseCoordinationReplies(params: {
  role: 'officer' | 'supervisor' | 'admin'
  caseId: string
  authToken: string
  apiBaseUrl?: string
}): Promise<V4ApiResult<SyncRepliesResponseDto>> {
  const base = params.apiBaseUrl ?? DEFAULT_V4_API_BASE_URL
  return v4FetchJson<SyncRepliesResponseDto>(
    `${base}/v4/workspace/${encodeURIComponent(params.role)}/cases/${encodeURIComponent(params.caseId)}/coordination/sync-replies`,
    params.authToken,
    { method: 'POST' },
  )
}

export async function submitCaseInternalProof(params: {
  role: 'officer' | 'supervisor' | 'admin'
  caseId: string
  note: string
  evidenceRefs?: string[]
  requiresPhoto?: boolean
  noPhotoJustification?: string | null
  authToken: string
  apiBaseUrl?: string
}): Promise<V4ApiResult<CoordinationProofSummaryDto>> {
  const base = params.apiBaseUrl ?? DEFAULT_V4_API_BASE_URL
  return v4FetchJson<CoordinationProofSummaryDto>(
    `${base}/v4/workspace/${encodeURIComponent(params.role)}/cases/${encodeURIComponent(params.caseId)}/proof/internal`,
    params.authToken,
    {
      method: 'POST',
      body: JSON.stringify({
        note: params.note,
        evidenceRefs: params.evidenceRefs ?? [],
        requiresPhoto: params.requiresPhoto ?? false,
        noPhotoJustification: params.noPhotoJustification ?? null,
      }),
    },
  )
}

export async function startCaseCitizenVerification(params: {
  role: 'officer' | 'supervisor' | 'admin'
  caseId: string
  citizenWindowHours?: number
  authToken: string
  apiBaseUrl?: string
}): Promise<V4ApiResult<CoordinationConsultationSummaryDto>> {
  const base = params.apiBaseUrl ?? DEFAULT_V4_API_BASE_URL
  return v4FetchJson<CoordinationConsultationSummaryDto>(
    `${base}/v4/workspace/${encodeURIComponent(params.role)}/cases/${encodeURIComponent(params.caseId)}/verification/start`,
    params.authToken,
    {
      method: 'POST',
      body: JSON.stringify({ citizenWindowHours: params.citizenWindowHours ?? 72 }),
    },
  )
}

export async function ensureCaseProofPackage(params: {
  role: 'officer' | 'supervisor' | 'admin'
  caseId: string
  noPhotoNote?: string | null
  authToken: string
  apiBaseUrl?: string
}): Promise<V4ApiResult<EnsureProofPackageResponseDto>> {
  const base = params.apiBaseUrl ?? DEFAULT_V4_API_BASE_URL
  return v4FetchJson<EnsureProofPackageResponseDto>(
    `${base}/v4/workspace/${encodeURIComponent(params.role)}/cases/${encodeURIComponent(params.caseId)}/proof/packages`,
    params.authToken,
    {
      method: 'POST',
      body: JSON.stringify({ noPhotoNote: params.noPhotoNote ?? null }),
    },
  )
}

export async function reviewCaseEvidenceItem(params: {
  role: 'officer' | 'supervisor' | 'admin'
  caseId: string
  sourceKind: 'v4_proof_evidence' | 'inbound_email_attachment'
  sourceRefId: string
  decision: 'verified' | 'rejected'
  relevanceStatus: 'relevant' | 'irrelevant'
  rationale: string
  expectedEpoch: number
  expectedPackageVersion?: number | null
  expectedReviewRevision: number
  expectedContentSha256?: string | null
  authToken: string
  apiBaseUrl?: string
}): Promise<V4ApiResult<ReviewEvidenceResponseDto>> {
  const base = params.apiBaseUrl ?? DEFAULT_V4_API_BASE_URL
  return v4FetchJson<ReviewEvidenceResponseDto>(
    `${base}/v4/workspace/${encodeURIComponent(params.role)}/cases/${encodeURIComponent(params.caseId)}/evidence/review`,
    params.authToken,
    {
      method: 'POST',
      body: JSON.stringify({
        sourceKind: params.sourceKind,
        sourceRefId: params.sourceRefId,
        decision: params.decision,
        relevanceStatus: params.relevanceStatus,
        rationale: params.rationale,
        expectedEpoch: params.expectedEpoch,
        expectedPackageVersion: params.expectedPackageVersion ?? null,
        expectedReviewRevision: params.expectedReviewRevision,
        expectedContentSha256: params.expectedContentSha256 ?? null,
      }),
    },
  )
}

export async function createInboundAttachmentSignedLink(params: {
  role: 'officer' | 'supervisor' | 'admin'
  caseId: string
  attachmentId: string
  authToken: string
  apiBaseUrl?: string
}): Promise<V4ApiResult<{ signed_url: string; expires_at: string; filename?: string; mime_type?: string }>> {
  const base = params.apiBaseUrl ?? DEFAULT_V4_API_BASE_URL
  return v4FetchJson<{ signed_url: string; expires_at: string; filename?: string; mime_type?: string }>(
    `${base}/v4/workspace/${encodeURIComponent(params.role)}/cases/${encodeURIComponent(params.caseId)}/attachments/${encodeURIComponent(params.attachmentId)}/signed-link`,
    params.authToken,
    { method: 'POST' },
  )
}

export async function submitFinalOfficerDecision(params: {
  role: 'officer' | 'supervisor' | 'admin'
  caseId: string
  decision: 'RESOLVE' | 'REQUEST_REWORK' | 'ESCALATE'
  rationale: string
  nonPhotoJustification?: string | null
  overrideDispute?: boolean
  authToken: string
  apiBaseUrl?: string
}): Promise<V4ApiResult<FinalOfficerDecisionResponseDto>> {
  const base = params.apiBaseUrl ?? DEFAULT_V4_API_BASE_URL
  return v4FetchJson<FinalOfficerDecisionResponseDto>(
    `${base}/v4/workspace/${encodeURIComponent(params.role)}/cases/${encodeURIComponent(params.caseId)}/decision/final`,
    params.authToken,
    {
      method: 'POST',
      body: JSON.stringify({
        decision: params.decision,
        rationale: params.rationale,
        nonPhotoJustification: params.nonPhotoJustification ?? null,
        overrideDispute: params.overrideDispute ?? false,
      }),
    },
  )
}
