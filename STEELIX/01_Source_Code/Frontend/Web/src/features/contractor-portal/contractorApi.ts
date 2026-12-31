import { API_V1_BASE, featureAuthFetch } from '../sharedAuthFetch'
import { extractApiErrorDetail } from '../../utils/apiError'

export type AssignmentLifecycleState =
  | 'PENDING_CONFIRMATION'
  | 'ACCEPTED'
  | 'REJECTED'
  | 'EXPIRED'
  | 'IN_PROGRESS'
  | 'COMPLETED'
  | 'REASSIGNED'
  | 'CANCELLED'

export interface ChannelReadinessItem {
  channel: 'EMAIL' | 'WHATSAPP' | 'PHONE_CALL' | 'IN_APP'
  configured: boolean
  mode: string
  sender_identity: string | null
  reason: string
}

export interface MultiChannelReadiness {
  email: ChannelReadinessItem
  whatsapp: ChannelReadinessItem
  voice_call: ChannelReadinessItem
}

export interface ContractorCommunicationLogItem {
  id: string
  assignment_id: string | null
  grievance_id: string
  audience: 'CONTRACTOR' | 'CITIZEN' | 'OFFICER'
  channel: 'EMAIL' | 'WHATSAPP' | 'PHONE_CALL' | 'IN_APP'
  event_stage: string
  recipient_masked: string
  subject: string | null
  body_preview: string
  delivery_status:
    | 'QUEUED'
    | 'SENT'
    | 'DELIVERED'
    | 'FAILED'
    | 'PROVIDER_NOT_CONFIGURED'
    | 'SKIPPED_SANDBOX_POLICY'
    | 'RECEIVED'
  provider_name: string | null
  provider_message_sid: string | null
  error_code: string | null
  error_detail: string | null
  retry_count: number
  attempted_at: string
}

export interface ContractorCompletionEvidenceItem {
  id: string
  assignment_id: string
  grievance_id: string
  original_filename: string
  verified_mime_type: string
  file_size_bytes: number
  sha256: string
  gps_latitude: number | null
  gps_longitude: number | null
  gps_source: 'exif' | 'device_reported' | 'unavailable'
  gps_distance_meters?: number | null
  gps_verification_status?:
    | 'WITHIN_RADIUS'
    | 'OUTSIDE_RADIUS'
    | 'GPS_MISSING'
    | 'CASE_LOCATION_MISSING'
  evidence_role?: 'BEFORE' | 'AFTER'
  exif_captured_at?: string | null
  exif_integrity_status?: string
  duplicate_match_warning?: string | null
  completion_notes: string
  verification_status: 'PENDING_REVIEW' | 'APPROVED' | 'REJECTED'
  review_reason: string | null
  reviewed_at: string | null
  submitted_at: string
}

export interface BeforeAfterLocationComparison {
  status:
    | 'MATCHED'
    | 'OUTSIDE_RANGE'
    | 'MISSING_BEFORE_PHOTO'
    | 'MISSING_AFTER_PHOTO'
    | 'MISSING_BEFORE_GPS'
    | 'MISSING_AFTER_GPS'
    | 'MISSING_BOTH_GPS'
  distance_meters: number | null
  max_radius_meters: number
  flag_for_review: boolean
  before_evidence_id: string | null
  before_filename: string | null
  before_latitude: number | null
  before_longitude: number | null
  before_source: string | null
  after_evidence_id: string | null
  after_filename: string | null
  after_latitude: number | null
  after_longitude: number | null
  after_source: string | null
  summary: string
}

export interface ContractorAssignmentItem {
  id: string
  grievance_id: string
  tracking_ref: string
  grievance_title: string
  grievance_summary: string
  location_label: string
  department_id: string
  department_name: string
  contractor_contact_id: string
  contractor_name: string | null
  contractor_field_team: string | null
  contractor_email_masked: string | null
  contractor_phone_masked: string | null
  field_visit_schedule_id: string | null
  assignment_status: AssignmentLifecycleState
  work_instructions: string
  visit_date: string
  visit_window_start: string
  visit_window_end: string
  resolution_deadline: string
  confirmation_deadline: string
  confirmation_decision_note: string | null
  confirmed_at: string | null
  started_at: string | null
  completed_at: string | null
  reassigned_from_id: string | null
  phone_fallback_attempts: number
  phone_fallback_max_attempts: number
  phone_fallback_next_at: string | null
  phone_fallback_last_status: string | null
  confirmation_link_preview: string | null
  communications: ContractorCommunicationLogItem[]
  evidence: ContractorCompletionEvidenceItem[]
  before_after_comparison?: BeforeAfterLocationComparison | null
  created_at: string
  updated_at: string
}

export interface ContractorDashboardSummary {
  total_active: number
  pending_confirmation: number
  accepted: number
  in_progress: number
  awaiting_evidence_verification: number
  rejected_or_expired: number
  overdue_confirmations: number
  overdue_resolutions: number
  failed_notifications: number
}

export interface ContractorWorkspaceResponse {
  readiness: MultiChannelReadiness
  summary: ContractorDashboardSummary
  assignments: ContractorAssignmentItem[]
  recent_communications: ContractorCommunicationLogItem[]
}

export interface ContractorPortalAssignmentView {
  assignment_id: string
  tracking_ref: string
  grievance_title: string
  grievance_summary: string
  location_label: string
  case_latitude?: number | null
  case_longitude?: number | null
  google_maps_url?: string | null
  max_gps_distance_meters?: number
  department_name: string
  contractor_name: string | null
  assignment_status: AssignmentLifecycleState
  work_instructions: string
  visit_date: string
  visit_window_start: string
  visit_window_end: string
  resolution_deadline: string
  confirmation_deadline: string
  confirmation_decision_note: string | null
  confirmed_at: string | null
  evidence: ContractorCompletionEvidenceItem[]
  before_after_comparison?: BeforeAfterLocationComparison | null
}

/** Advisory BEFORE / AFTER photo comparison. Officer endpoint only; never show it to a contractor. */
export interface OfficerProofAssessment {
  assignment_id: string
  before_evidence_id: string | null
  after_evidence_id: string | null
  verdict:
    | 'LIKELY_DUPLICATE_IMAGE'
    | 'SAME_SPOT_WORK_VISIBLE'
    | 'SAME_SPOT_LOW_CHANGE'
    | 'SAME_GPS_DIFFERENT_SCENE'
    | 'LOCATION_MISMATCH'
    | 'GPS_MISSING_REVIEW'
    | 'INSUFFICIENT_DATA'
  combined_score: number
  one_line_summary: string
  risk_flags: string[]
  exact_sha256_match: boolean
  dhash_hamming_distance: number | null
  dhash_similarity_pct: number | null
  scene_edge_similarity_pct: number | null
  visual_change_pct: number | null
  gps_distance_meters: number | null
}

export interface SweepTimeoutsResponse {
  scanned_count: number
  calls_attempted: number
  calls_sent: number
  calls_unconfigured: number
  expired_count: number
}

async function authJson<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers || {})
  if (init.body && !(init.body instanceof FormData) && !headers.has('Content-Type')) {
    headers.set('Content-Type', 'application/json')
  }
  const res = await featureAuthFetch(path, { ...init, headers })
  if (!res.ok) {
    const errPayload = await res.json().catch(() => null)
    throw new Error(extractApiErrorDetail(errPayload, `Request failed (${res.status})`))
  }
  return (await res.json()) as T
}

async function publicJson<T>(url: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers || {})
  if (init.body && !(init.body instanceof FormData) && !headers.has('Content-Type')) {
    headers.set('Content-Type', 'application/json')
  }
  const res = await fetch(url, { ...init, headers })
  if (!res.ok) {
    const errPayload = await res.json().catch(() => null)
    throw new Error(extractApiErrorDetail(errPayload, `Request failed (${res.status})`))
  }
  return (await res.json()) as T
}

export async function fetchContractorWorkspace(params: {
  departmentId?: string
  grievanceRefOrId?: string
} = {}): Promise<ContractorWorkspaceResponse> {
  const qs = new URLSearchParams()
  if (params.departmentId) qs.set('department_id', params.departmentId)
  if (params.grievanceRefOrId) qs.set('grievance_ref_or_id', params.grievanceRefOrId)
  const suffix = qs.toString() ? `?${qs.toString()}` : ''
  return authJson<ContractorWorkspaceResponse>(`/officer/contractor-assignments${suffix}`)
}

export async function createContractorAssignment(payload: {
  grievance_ref_or_id: string
  contractor_contact_id: string
  work_instructions: string
  visit_date: string
  visit_window_start: string
  visit_window_end: string
  resolution_deadline: string
  confirmation_deadline: string
}): Promise<ContractorAssignmentItem> {
  return authJson<ContractorAssignmentItem>('/officer/contractor-assignments', {
    method: 'POST',
    body: JSON.stringify(payload),
  })
}

export async function reassignContractor(
  assignmentId: string,
  payload: {
    new_contractor_contact_id: string
    reason: string
    work_instructions?: string
    visit_date?: string
    visit_window_start?: string
    visit_window_end?: string
  },
): Promise<ContractorAssignmentItem> {
  return authJson<ContractorAssignmentItem>(
    `/officer/contractor-assignments/${encodeURIComponent(assignmentId)}/reassign`,
    {
      method: 'POST',
      body: JSON.stringify(payload),
    },
  )
}

export async function staffRespondAssignment(
  assignmentId: string,
  payload: { decision: 'ACCEPT' | 'REJECT' | 'START_WORK'; note?: string },
): Promise<ContractorAssignmentItem> {
  return authJson<ContractorAssignmentItem>(
    `/officer/contractor-assignments/${encodeURIComponent(assignmentId)}/respond`,
    {
      method: 'POST',
      body: JSON.stringify(payload),
    },
  )
}

export async function uploadOfficerCompletionEvidence(
  assignmentId: string,
  formData: FormData,
): Promise<ContractorCompletionEvidenceItem> {
  return authJson<ContractorCompletionEvidenceItem>(
    `/officer/contractor-assignments/${encodeURIComponent(assignmentId)}/evidence`,
    {
      method: 'POST',
      body: formData,
    },
  )
}

export async function fetchOfficerProofAssessment(assignmentId: string): Promise<OfficerProofAssessment> {
  return authJson<OfficerProofAssessment>(
    `/officer/contractor-assignments/${encodeURIComponent(assignmentId)}/proof-assessment`,
  )
}

export async function verifyCompletionEvidence(
  evidenceId: string,
  payload: {
    decision: 'APPROVE' | 'REJECT'
    reason?: string
    target_terminal_status?: 'RESOLVED' | 'CLOSED'
  },
): Promise<ContractorCompletionEvidenceItem> {
  return authJson<ContractorCompletionEvidenceItem>(
    `/officer/contractor-evidence/${encodeURIComponent(evidenceId)}/verify`,
    {
      method: 'POST',
      body: JSON.stringify(payload),
    },
  )
}

export async function signContractorEvidenceUrl(
  evidenceId: string,
): Promise<{ signed_url: string; expires_in_seconds: number }> {
  return authJson<{ signed_url: string; expires_in_seconds: number }>(
    `/officer/contractor-evidence/${encodeURIComponent(evidenceId)}/signed-url`,
    { method: 'POST' },
  )
}

export async function triggerContractorTimeoutSweep(
  departmentId?: string,
): Promise<SweepTimeoutsResponse> {
  const qs = departmentId ? `?department_id=${encodeURIComponent(departmentId)}` : ''
  return authJson<SweepTimeoutsResponse>(
    `/officer/contractor-assignments/sweep-timeouts${qs}`,
    { method: 'POST' },
  )
}

function portalBasePath(sandbox?: boolean): string {
  return sandbox
    ? `${API_V1_BASE}/contractor-portal/offline-sandbox/assignments`
    : `${API_V1_BASE}/contractor-portal/assignments`
}

export function buildOfflineSandboxPreviewUrl(
  assignmentId: string,
  evidenceId: string,
  token: string,
): string {
  return `${portalBasePath(true)}/${encodeURIComponent(assignmentId)}/evidence/${encodeURIComponent(evidenceId)}/preview?token=${encodeURIComponent(token)}`
}

export async function fetchContractorPortalAssignment(
  assignmentId: string,
  token: string,
  options?: { sandbox?: boolean },
): Promise<ContractorPortalAssignmentView> {
  return publicJson<ContractorPortalAssignmentView>(
    `${portalBasePath(options?.sandbox)}/${encodeURIComponent(assignmentId)}?token=${encodeURIComponent(token)}`,
  )
}

export async function respondViaContractorPortal(
  assignmentId: string,
  payload: { decision: 'ACCEPT' | 'REJECT' | 'START_WORK'; note?: string; token: string },
  options?: { sandbox?: boolean },
): Promise<ContractorAssignmentItem> {
  return publicJson<ContractorAssignmentItem>(
    `${portalBasePath(options?.sandbox)}/${encodeURIComponent(assignmentId)}/respond`,
    {
      method: 'POST',
      body: JSON.stringify(payload),
    },
  )
}

export async function uploadEvidenceViaContractorPortal(
  assignmentId: string,
  formData: FormData,
  options?: { sandbox?: boolean },
): Promise<ContractorCompletionEvidenceItem> {
  return publicJson<ContractorCompletionEvidenceItem>(
    `${portalBasePath(options?.sandbox)}/${encodeURIComponent(assignmentId)}/evidence`,
    {
      method: 'POST',
      body: formData,
    },
  )
}

export async function resetOfflineSandboxPortal(
  assignmentId: string,
  token: string,
  params?: {
    siteLatitude?: number
    siteLongitude?: number
    maxRadiusMeters?: number
    clearEvidence?: boolean
  },
): Promise<ContractorPortalAssignmentView> {
  const qs = new URLSearchParams({ token })
  if (typeof params?.siteLatitude === 'number' && typeof params?.siteLongitude === 'number') {
    qs.set('site_latitude', String(params.siteLatitude))
    qs.set('site_longitude', String(params.siteLongitude))
  }
  if (typeof params?.maxRadiusMeters === 'number') {
    qs.set('max_radius_meters', String(params.maxRadiusMeters))
  }
  if (typeof params?.clearEvidence === 'boolean') {
    qs.set('clear_evidence', String(params.clearEvidence))
  }
  return publicJson<ContractorPortalAssignmentView>(
    `${portalBasePath(true)}/${encodeURIComponent(assignmentId)}/reset?${qs.toString()}`,
    { method: 'POST' },
  )
}
