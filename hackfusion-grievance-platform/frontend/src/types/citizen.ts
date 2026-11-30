export type LanguageCode = 'en' | 'hi' | 'mr'

export type PortalRoute =
  | 'dashboard'
  | 'new_grievance'
  | 'my_grievances'
  | 'grievance_detail'
  | 'profile'

export type GrievanceFilterGroup =
  | 'all'
  | 'under_review'
  | 'in_progress'
  | 'resolved'
  | 'closed'

export type PriorityLevel = 'CRITICAL' | 'HIGH' | 'MEDIUM' | 'LOW'

export interface CitizenProfile {
  id: string
  email: string | null
  display_name: string | null
  preferred_language: LanguageCode
  profile_complete: boolean
  account_role: 'citizen'
  created_at?: string | null
  updated_at?: string | null
}

export interface CategoryMasterItem {
  category_id: string
  category_name: string
  subcategory: string
  responsible_department_id: string
  responsible_department_code: string
  responsible_department_name: string
  sla_days: number
  default_priority: PriorityLevel
  sensitive: boolean
  identity_hiding: boolean
}

export interface JurisdictionItem {
  id: string
  jurisdiction_code: string
  name: string
  jurisdiction_level: string
}

export interface CreateGrievancePayload {
  title: string
  category_id: string
  subcategory: string
  description: string
  jurisdiction_id: string
  locality: string
}

export interface GrievanceSummaryCounts {
  total: number
  under_review: number
  in_progress: number
  resolved: number
  closed: number
}

export interface GrievanceListItem {
  id: string
  tracking_ref: string
  title: string
  category_id: string
  category_name: string
  subcategory: string
  department_name: string
  taluka_name: string
  locality: string
  canonical_status: string
  status_label: string
  status_group: 'under_review' | 'in_progress' | 'resolved' | 'closed'
  is_sensitive: boolean
  sla_days: number
  sla_due_at: string | null
  created_at: string
  updated_at: string
}

export interface GrievanceListResponse {
  counts: GrievanceSummaryCounts
  items: GrievanceListItem[]
}

export interface GrievanceStatusHistoryItem {
  id: string
  from_status: string | null
  to_status: string
  to_status_label: string
  actor_kind: string
  reason_code: string
  safe_note: string | null
  created_at: string
}

export interface GrievanceDetail {
  id: string
  tracking_ref: string
  title: string
  description: string
  category_id: string
  category_name: string
  subcategory: string
  department_name: string
  taluka_name: string
  locality: string
  canonical_status: string
  status_label: string
  priority: PriorityLevel
  is_sensitive: boolean
  identity_hiding: boolean
  sla_days: number
  sla_due_at: string | null
  created_at: string
  updated_at: string
  status_history: GrievanceStatusHistoryItem[]
}

export type CorrectionRequestStatus = 'PENDING' | 'APPROVED' | 'REJECTED' | 'CANCELLED'

export interface CorrectionFieldChange {
  field_name: string
  field_label: string
  previous_value: string | null
  requested_value: string | null
}

export interface OriginalSubmissionSnapshot {
  grievance_id: string
  original_title: string
  original_public_summary: string
  original_category_id: string
  original_jurisdiction_id: string | null
  original_broad_taluka: string | null
  original_broad_locality: string | null
  original_submitted_at: string
}

export interface CorrectionRequestItem {
  id: string
  grievance_id: string
  tracking_ref: string
  status: CorrectionRequestStatus
  correction_reason: string
  changes: CorrectionFieldChange[]
  grievance_version_at_request: number
  reviewer_label: string | null
  reviewed_at: string | null
  decision_reason: string | null
  applied_at: string | null
  p1_audit_event_id: string | null
  created_at: string
  updated_at: string
}

export interface CitizenCorrectionHistoryResponse {
  grievance_id: string
  tracking_ref: string
  current_version: number
  original_submission: OriginalSubmissionSnapshot
  current_values: Record<string, string | null>
  requests: CorrectionRequestItem[]
  p1_audit_writer_available: boolean
  p1_unavailable_reason: string | null
}

export interface OfficerCorrectionQueueResponse {
  requests: CorrectionRequestItem[]
  total: number
  p1_audit_writer_available: boolean
  p1_unavailable_reason: string | null
}
