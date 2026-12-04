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
  created_at: string
}

export interface SupportSessionState {
  active_intent?: string | null
  clarification_pending?: boolean
  clarification_attempts?: number
  preferred_language?: SupportedLocale
  active_grievance_ref?: string | null
  guidance_state?: GuidanceSessionState | null
}

export interface SupportSessionResponse {
  session_id: string
  owner_type: 'authenticated' | 'anonymous'
  preferred_language: SupportedLocale
  anonymous_session_token?: string | null
  expires_at: string
  conversation_state?: SupportSessionState | null
  messages: SupportMessageRecord[]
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
  locality?: string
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
}
