export type LanguageCode = 'en' | 'hi' | 'mr'
export type MobileTab = 'home' | 'report' | 'cases' | 'sahayak' | 'profile'
export type GrievanceFilterGroup = 'all' | 'under_review' | 'in_progress' | 'resolved' | 'closed'
export type PriorityLevel = 'CRITICAL' | 'HIGH' | 'MEDIUM' | 'LOW'
export type IncidentDurationCode =
  | 'today_new'
  | 'days_1_7'
  | 'weeks_1_4'
  | 'months_1_6'
  | 'months_6_plus'
  | 'ongoing'
  | 'unknown'

export interface CitizenProfile {
  id: string
  email: string | null
  display_name: string | null
  preferred_language: LanguageCode
  profile_complete: boolean
  profile_fields_complete?: boolean
  submission_eligible?: boolean
  phone_verification_required?: boolean
  missing_profile_requirements?: string[]
  account_role: string
  country_code?: string
  contact_phone?: string | null
  home_state_name?: string | null
  home_district_name?: string | null
  home_jurisdiction_id?: string | null
  home_taluka_name?: string | null
  home_locality?: string | null
  home_postal_code?: string | null
  street_address?: string | null
  email_verified?: boolean
  phone_verified?: boolean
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
  required_fields?: string[]
  evidence_mode?: string | null
  policy_version?: string
}

export interface PolicyIntakeFieldItem {
  field_id: string
  prompt: string
  field_type: 'text' | 'integer' | 'boolean' | 'enum'
  constraint_spec: string
  policy_version: string
}

export interface JurisdictionItem {
  id: string
  jurisdiction_code?: string
  code?: string
  name: string
  district_name?: string
}

export interface GrievanceCounts {
  total: number
  all?: number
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
  counts: GrievanceCounts
  items: GrievanceListItem[]
}

export interface StatusHistoryItem {
  id: string
  from_status: string | null
  to_status: string
  to_status_label: string
  actor_kind: string
  reason_code: string
  safe_note: string | null
  created_at: string
}

export interface GrievanceAttachmentItem {
  id: string
  grievance_id: string
  original_filename: string
  verified_mime_type: string
  file_size_bytes: number
  scan_status: string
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
  status_history: StatusHistoryItem[]
  attachments?: GrievanceAttachmentItem[]
  incident_date?: string | null
  desired_outcome?: string | null
}

export interface CreateGrievancePayload {
  title: string
  category_id: string
  subcategory: string
  description: string
  jurisdiction_id: string
  locality: string
  location?: {
    location_source: 'BROWSER_GPS_CONFIRMED'
    latitude: number
    longitude: number
    accuracy_metres: number
    captured_at: string
    consent_granted: true
    confirmed_by_citizen: true
  }
  incident_date?: string
  incident_duration?: IncidentDurationCode
  reference_number?: string
  desired_outcome?: string
  policy_answers?: Record<string, string | number | boolean>
}

export interface GrievanceMessageItem {
  id: string
  grievance_id: string
  sender_type: 'CITIZEN' | 'DEPARTMENT_OFFICER' | 'SYSTEM'
  message_kind: string
  sender_label?: string
  message_body: string
  body?: string
  created_at: string
}

export interface ConversationPageResponse {
  items: GrievanceMessageItem[]
  total: number
}

export interface WardQueueStatus {
  tracking_ref: string
  queue_position?: number | null
  total_active_in_ward?: number | null
  estimated_visit_window?: string | null
  ward_label?: string | null
  status_note?: string | null
}

export interface CivicLawCitation {
  act_name: string
  article_or_section: string
  authority: string
}

export interface CivicRightsSource {
  title: string
  url: string
  domain: string
  fetched_via: 'olostep' | 'official_portal'
}

export interface CivicRightsResponse {
  summary_paragraph: string
  locale: LanguageCode
  laws_cited: CivicLawCitation[]
  key_rights: string[]
  things_to_know: string[]
  sources: CivicRightsSource[]
  source_mode: 'olostep_live' | 'olostep_cached' | 'curated_reference'
  olostep_invoked: boolean
  llm_synthesized: boolean
  disclaimer: string
}

export interface OfflineQueueItem {
  id: string
  idempotency_key: string
  payload_json: string
  status: 'PENDING_SYNC' | 'SYNCED' | 'FAILED' | string
  tracking_ref: string | null
  last_error: string | null
  created_at: string
  updated_at: string
}

export interface ExifInspection {
  has_exif: boolean
  latitude: number | null
  longitude: number | null
  captured_at: string | null
  device_make: string | null
  sha256: string
  size_bytes: number
}
