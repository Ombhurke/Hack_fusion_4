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

export type DisputeReviewStatus =
  | 'PENDING'
  | 'UNDER_REVIEW'
  | 'ACCEPTED_REOPENED'
  | 'REJECTED'

export type O3IntegrationStatus = 'PENDING_O3_ENGINE' | 'CONNECTED'

export interface ResolutionFeedbackItem {
  id: string
  grievance_id: string
  grievance_status_at_submission: string
  rating: number
  resolution_confirmed: boolean
  feedback_comment: string
  created_at: string
}

export interface GrievanceDisputeItem {
  id: string
  grievance_id: string
  tracking_ref: string
  dispute_reason: string
  supporting_explanation: string | null
  grievance_status_at_dispute: string
  review_status: DisputeReviewStatus
  related_status_history_id: string | null
  review_decision_note: string | null
  reviewed_at: string | null
  created_at: string
  o3_transition_applied: boolean
}

export interface ResolutionFeedbackOverviewResponse {
  grievance_id: string
  tracking_ref: string
  canonical_status: string
  eligible_for_feedback: boolean
  eligible_for_dispute: boolean
  feedback: ResolutionFeedbackItem | null
  disputes: GrievanceDisputeItem[]
  has_active_dispute: boolean
  o3_integration_status: O3IntegrationStatus
}
