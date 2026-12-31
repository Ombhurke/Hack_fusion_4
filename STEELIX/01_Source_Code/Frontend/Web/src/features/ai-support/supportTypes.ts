export type SupportedLocale = 'en' | 'hi' | 'mr'

export interface PageContext {
  route: string
  page_title: string
  help_topic?: string | null
}

export interface CitationItem {
  document_id: string
  title: string
  citation_label: string
  source_origin: 'loksuno_application' | 'external_government_procedure'
  source_url_or_route: string
}

export interface SuggestedAction {
  topic_id: string
  label: string
  route: string
}

export interface ToolExecutionSummary {
  tool_name: string
  status: 'succeeded' | 'unavailable' | 'validation_failed' | 'denied' | 'timed_out' | 'failed'
  error_code?: string | null
  duration_ms: number
}

export interface SupportErrorEnvelope {
  error_code: string
  http_status: number
  retryable: boolean
  user_message: string
  fallback_actions: SuggestedAction[]
  trace_id: string
}

export interface SessionAttachmentSummary {
  attachment_id: string
  filename: string
  mime_type: string
  size_bytes: number
  file_kind: 'image' | 'pdf'
  analysis_status: 'analyzed' | 'partial' | 'failed' | 'rejected'
  attachment_purpose: 'receipt_status' | 'complaint_evidence' | 'document' | 'unknown'
  attachable_to_form: boolean
  extracted_tracking_refs: string[]
  summary_text: string
  extracted_text_excerpt?: string
  suspected_category?: string | null
  suspected_severity?: string | null
  error_reason?: string | null
  draft_id?: string | null
}

export interface SupportMessageRecord {
  message_id: string
  session_id: string
  turn_index: number
  role: 'citizen' | 'assistant' | 'system'
  content: string
  language: SupportedLocale
  intent?: string | null
  citations: CitationItem[]
  tool_calls_summary: ToolExecutionSummary[]
  attachments?: SessionAttachmentSummary[]
  created_at: string
}

export type LocationSource =
  | 'current_turn_text'
  | 'live_gps_confirmed'
  | 'user_confirmed_suggestion'
  | 'saved_profile_suggestion'
  | 'prior_draft_suggestion'
  | 'unset'

export type TaskTransitionKind =
  | 'none'
  | 'continue'
  | 'new_draft'
  | 'switch_draft'
  | 'suspend_current'
  | 'cancel_current'
  | 'correct_active'
  | 'merge_into_active'

export interface RequestIntentItem {
  intent_id: string
  intent_type: string
  target_ref?: string | null
  requested_action: string
  entities: Record<string, string>
  depends_on: string[]
  missing_info: string[]
  requires_auth: boolean
  status:
    | 'pending'
    | 'executed'
    | 'blocked_auth'
    | 'declined_unsupported'
    | 'needs_clarification'
    | 'emergency_bypass'
    | 'failed'
  ambiguity_note?: string | null
}

export interface GrievanceDraftSummary {
  draft_id: string
  label: string
  stage: 'idle' | 'gathering_info' | 'ready_to_prefill'
  lifecycle_stage:
    | 'idle'
    | 'gathering_info'
    | 'awaiting_location_confirmation'
    | 'optional_evidence_decision'
    | 'awaiting_evidence_upload'
    | 'awaiting_clarification'
    | 'ready_to_review'
    | 'awaiting_submission_confirmation'
    | 'suspended'
    | 'submitted'
    | 'cancelled'
    | 'retryable_failure'
  version: number
  category_name: string
  department_name: string
  taluka_name: string
  locality: string
  location_source: LocationSource
  location_confirmed: boolean
  evidence_status:
    | 'not_decided'
    | 'optional_offered'
    | 'attached'
    | 'declined'
    | 'uploading'
    | 'failed'
    | 'required_missing'
  attachment_count: number
  is_active: boolean
  submission_ref?: string | null
}

export interface GrievanceDraftProgressState {
  draft_id?: string
  version?: number
  label?: string
  active: boolean
  stage: 'idle' | 'gathering_info' | 'ready_to_prefill'
  lifecycle_stage?: GrievanceDraftSummary['lifecycle_stage']
  evidence_policy?: 'optional_helpful' | 'optional_not_typical' | 'recommended'
  evidence_status?: GrievanceDraftSummary['evidence_status']
  qa_rounds: number
  category_id: string
  category_name: string
  subcategory: string
  department_name: string
  district_name?: string
  jurisdiction_id: string
  taluka_name: string
  locality: string
  latitude?: number | null
  longitude?: number | null
  accuracy_metres?: number | null
  location_captured_at?: string | null
  location_source?: LocationSource
  location_confirmed?: boolean
  incident_date?: string | null
  incident_duration?: string | null
  reference_number?: string
  desired_outcome?: string
  sensitive?: boolean
  identity_hiding?: boolean
  attachment_ids?: string[]
  submission_ref?: string | null
  missing_fields: string[]
  known_facts: Record<string, string>
}

export interface ClientSupportContext {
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

export type SupportClientAction =
  | 'none'
  | 'request_live_location'
  | 'prompt_evidence_upload'
  | 'prefill_grievance_form'

export interface SupportSessionState {
  active_intent?: string | null
  active_task?: 'none' | 'grievance_drafting' | 'ui_guidance'
  clarification_pending?: boolean
  clarification_attempts?: number
  preferred_language?: SupportedLocale
  active_grievance_ref?: string | null
  guidance_state?: GuidanceSessionState | null
  draft_state?: GrievanceDraftProgressState | null
  active_draft_id?: string | null
  drafts?: Record<string, GrievanceDraftProgressState>
  draft_order?: string[]
  session_attachments?: SessionAttachmentSummary[]
}

export interface SupportSessionResponse {
  session_id: string
  owner_type: 'authenticated' | 'anonymous'
  preferred_language: SupportedLocale
  anonymous_session_token?: string | null
  expires_at: string
  conversation_state?: SupportSessionState | null
  active_draft_id?: string | null
  draft_version?: number | null
  draft_summaries?: GrievanceDraftSummary[]
  messages: SupportMessageRecord[]
}

export interface SupportSessionListItem {
  session_id: string
  status: 'ACTIVE' | 'CLOSED' | 'EXPIRED'
  preferred_language: SupportedLocale
  title: string
  message_count: number
  active_draft_id?: string | null
  draft_version?: number | null
  draft_summaries: GrievanceDraftSummary[]
  last_activity_at: string
  expires_at: string
}

export interface DraftEditableFieldsPatch {
  title?: string | null
  description?: string | null
  category_id?: string | null
  subcategory?: string | null
  jurisdiction_id?: string | null
  locality?: string | null
  incident_date?: string | null
  incident_duration?: string | null
  reference_number?: string | null
  desired_outcome?: string | null
}

export interface DraftFieldPatchRequest {
  expected_version: number
  source: 'manual_form' | 'sahayak_instruction'
  fields: DraftEditableFieldsPatch
  confirm_sensitive_change?: boolean
  patch_reason?: string | null
}

export interface DraftFieldPatchResponse {
  session_id: string
  draft_id: string
  draft_version: number
  patch_id: string
  applied: boolean
  is_selective_edit?: boolean
  requires_confirmation: boolean
  confirmation_reasons: string[]
  ambiguous?: boolean
  ambiguity_note?: string | null
  changed_fields: string[]
  before_snapshot: Record<string, string | null>
  after_snapshot: Record<string, string | null>
  validation_errors: string[]
  assistant_reply?: string | null
  draft_state: GrievanceDraftProgressState
  draft_summaries: GrievanceDraftSummary[]
}

export interface ProposeDraftEditRequest {
  expected_version: number
  instruction: string
  current_form_snapshot?: DraftEditableFieldsPatch | null
  confirm_sensitive_change?: boolean
  language_hint?: SupportedLocale | null
}

export interface GuideInstruction {
  action: 'start_tour'
  tour_id: string
  language: SupportedLocale
}

export interface DynamicGuideAction {
  action:
    | 'highlight_element'
    | 'scroll_to_element'
    | 'navigate'
    | 'wait_for_user'
    | 'clarify'
    | 'clear_highlight'
    | 'stop'
    | 'complete'
  target_id?: string | null
  route?: string | null
  explanation: string
  expected_outcome?: string | null
  language: SupportedLocale
  candidate_targets: string[]
}

export interface GuidanceSessionState {
  status:
    | 'IDLE'
    | 'OBSERVING'
    | 'PLANNING'
    | 'GUIDING'
    | 'WAITING_FOR_USER'
    | 'VERIFYING'
    | 'REPLANNING'
    | 'PAUSED'
    | 'COMPLETED'
    | 'BLOCKED'
    | 'CANCELLED'
  goal?: string | null
  current_route: string
  page_state_revision: number
  highlighted_target?: string | null
  recommended_action?: string | null
  expected_outcome?: string | null
  observed_actions: string[]
  completed_milestones: string[]
  retry_count: number
}

export interface PrefilledGrievanceDraft {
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
  location_source?: LocationSource
  location_confirmed?: boolean
  incident_date?: string | null
  incident_duration?: string | null
  reference_number?: string
  desired_outcome?: string
  ready_to_prefill?: boolean
}

export type PublicInfoVerificationLabel =
  | 'officially_confirmed'
  | 'announced'
  | 'news_reported'
  | 'conflicting'
  | 'unverified'

export type PublicPolicyLifecycleStatus =
  | 'announced'
  | 'effective'
  | 'expired'
  | 'superseded'
  | 'unknown'

export interface PublicInfoSourceItem {
  source_id: string
  title: string
  url: string
  domain: string
  authority_tier: 1 | 2 | 3 | 4 | 5
  authority_label: string
  published_date?: string | null
  effective_date?: string | null
  verified_official: boolean
  snippet?: string | null
}

export interface PublicInfoClaimItem {
  statement: string
  status: PublicPolicyLifecycleStatus
  verification_label: PublicInfoVerificationLabel
  effective_date?: string | null
  expiry_or_deadline?: string | null
  supersedes?: string | null
  source_ids: string[]
  disagreement_note?: string | null
}

export interface SearchSuggestionChip {
  label: string
  search_url: string
}

export interface GoogleSearchAttributionPayload {
  attribution_required: boolean
  provider_label: 'Google Search'
  web_search_queries: string[]
  suggestions: SearchSuggestionChip[]
}

export interface PublicInfoNextActionItem {
  action_id: string
  label: string
  kind: 'navigate' | 'draft_grievance' | 'open_portal' | 'check_case'
  route?: string | null
}

export interface PublicInformationResultPayload {
  answer: string
  checked_at: string
  checked_at_display: string
  jurisdiction?: string | null
  resolved_date_ist: string
  claims: PublicInfoClaimItem[]
  sources: PublicInfoSourceItem[]
  next_actions: PublicInfoNextActionItem[]
  result_state: 'answered' | 'needs_context' | 'insufficient_evidence' | 'unavailable'
  clarifying_question?: string | null
  verification_label: PublicInfoVerificationLabel
  verification_summary: string
  checklist_items: string[]
  search_attribution?: GoogleSearchAttributionPayload | null
  disclaimer?: string | null
  journey_type?: string
  mixed_personal_notice?: string | null
  fallback_to_official_portal?: boolean
  correlation_id: string
}

export interface SupportMessageResponse {
  message_id: string
  session_id: string
  intent: string
  confidence_band: 'high' | 'medium' | 'low'
  clarification_needed: boolean
  reply: string
  language: SupportedLocale
  citations: CitationItem[]
  suggested_actions: SuggestedAction[]
  tool_executions: ToolExecutionSummary[]
  guide_instruction?: GuideInstruction | null
  dynamic_guide_action?: DynamicGuideAction | null
  guidance_state?: GuidanceSessionState | null
  grievance_draft?: PrefilledGrievanceDraft | null
  draft_state?: GrievanceDraftProgressState | null
  active_draft_id?: string | null
  draft_version?: number | null
  draft_summaries?: GrievanceDraftSummary[]
  intents?: RequestIntentItem[]
  request_id?: string | null
  stale_ignored?: boolean
  coverage_report?: Record<string, unknown> | null
  client_action?: SupportClientAction
  attach_uploaded_files_to_form?: boolean
  attachments?: SessionAttachmentSummary[]
  public_information?: PublicInformationResultPayload | null
  emergency_bypass_triggered: boolean
  handoff_recommended: boolean
  provider_used?: string | null
  model_used?: string | null
  fallback_used: boolean
  trace_id: string
  error?: SupportErrorEnvelope | null
}

export interface HandoffTicketResponse {
  ticket_id: string
  session_id: string
  request_type: 'human_handoff' | 'callback_request'
  status: 'QUEUED' | 'CALLBACK_SCHEDULED' | 'IN_PROGRESS' | 'COMPLETED' | 'CANCELLED'
  summary: string
  preferred_language: SupportedLocale
  preferred_time_window?: string | null
  honest_status_note: string
  created_at: string
  updated_at: string
}

export interface VoiceTurnResponse {
  transcript: string
  detected_language: SupportedLocale
  needs_confirmation: boolean
  assistant_reply: string
  intent: string
  audio_base64?: string | null
  audio_content_type?: string | null
  tts_status: 'synthesized' | 'pending_activation' | 'skipped_privacy' | 'failed'
  suggested_actions?: SuggestedAction[]
  dynamic_guide_action?: DynamicGuideAction | null
  guidance_state?: GuidanceSessionState | null
  grievance_draft?: PrefilledGrievanceDraft | null
  draft_state?: GrievanceDraftProgressState | null
  active_draft_id?: string | null
  draft_version?: number | null
  draft_summaries?: GrievanceDraftSummary[]
  intents?: RequestIntentItem[]
  request_id?: string | null
  stale_ignored?: boolean
  coverage_report?: Record<string, unknown> | null
  client_action?: SupportClientAction
}
