import { featureAuthFetch } from '../sharedAuthFetch'
import { extractApiErrorDetail } from '../../utils/apiError'
import type { PriorityLevel } from '../../types/citizen'

async function apiRequest<T>(path: string, init: RequestInit = {}): Promise<T> {
  const normalizedPath = path.startsWith('/api/v1') ? path.slice('/api/v1'.length) : path
  const headers = new Headers(init.headers || {})
  if (init.body && !headers.has('Content-Type')) {
    headers.set('Content-Type', 'application/json')
  }
  const res = await featureAuthFetch(normalizedPath, { ...init, headers })
  if (!res.ok) {
    const errPayload = await res.json().catch(() => null)
    const detail = extractApiErrorDetail(errPayload, `Request failed (${res.status})`)
    throw new Error(detail)
  }
  return (await res.json()) as T
}

export interface CommandCenterMetrics {
  total_assigned: number
  total_in_scope: number
  newly_received: number
  pending_review: number
  high_priority: number
  critical_public_safety: number
  in_progress: number
  overdue: number
  resolved: number
  awaiting_verification: number
}

export interface CommandCenterDepartmentWorkloadItem {
  department_id: string
  department_name: string
  total_count: number
  active_count: number
  overdue_count: number
  critical_high_count: number
  unassigned_count: number
  resolved_count: number
}

export interface CommandCenterSlaOverview {
  on_track: number
  due_soon_24h: number
  overdue: number
  critical_ack_overdue: number
  no_sla: number
  escalations_open: number
  on_track_pct: number | null
}

export interface CommandCenterPriorityItem {
  priority: 'CRITICAL' | 'HIGH' | 'MEDIUM' | 'LOW' | 'UNSPECIFIED'
  total_count: number
  active_count: number
}

export interface CommandCenterRecentActivityItem {
  event_id: string
  grievance_id: string
  tracking_ref: string
  title: string
  event_type: string
  actor_kind: string
  summary: string
  occurred_at: string
}

export interface CommandCenterPendingActionItem {
  action_id: string
  grievance_id: string
  tracking_ref: string
  title: string
  department_name: string | null
  priority: string | null
  canonical_status: string
  action_kind:
    | 'CRITICAL_SAFETY'
    | 'OVERDUE_SLA'
    | 'AWAITING_VERIFICATION'
    | 'PENDING_REVIEW'
    | 'UNASSIGNED'
    | 'SLA_DUE_SOON'
  action_label: string
  due_at: string | null
  hours_delta: number | null
}

export interface OfficerCommandCenterResponse {
  actor_user_id: string
  actor_display_name?: string | null
  primary_role: 'officer' | 'admin'
  selected_department_id: string | null
  permitted_departments: Array<{
    assignment_id: string
    role: 'officer' | 'admin'
    department_id: string | null
    department_code: string | null
    department_name: string | null
    jurisdiction_id: string | null
    jurisdiction_name: string | null
    is_active: boolean
  }>
  metrics: CommandCenterMetrics
  department_workload: CommandCenterDepartmentWorkloadItem[]
  sla_overview: CommandCenterSlaOverview
  priority_distribution: CommandCenterPriorityItem[]
  recent_activity: CommandCenterRecentActivityItem[]
  pending_actions: CommandCenterPendingActionItem[]
  generated_at: string
}

export interface PriorityFactorItem {
  factor_key: string
  label: string
  signal_level: 'CRITICAL' | 'HIGH' | 'ELEVATED' | 'BASELINE' | 'UNAVAILABLE'
  score_delta: number
  observed_value: string
  verified_source: string
  available: boolean
}

export interface VerifiedPublicAssetItem {
  asset_id: string
  asset_name: string
  asset_type: string
  distance_metres: number
  address: string
  verified_source: string
}

export interface PriorityDecisionRecord {
  id: string
  original_priority: string | null
  recommended_priority: PriorityLevel
  decided_priority: PriorityLevel
  decision_kind: 'APPROVED_RECOMMENDATION' | 'MANUAL_OVERRIDE'
  explanation: string
  decided_by_user_id: string
  actor_role: string
  created_at: string
}

export interface PriorityIntelligenceResponse {
  grievance_id: string
  tracking_ref: string
  original_priority: PriorityLevel | null
  recommended_priority: PriorityLevel
  recommendation_reason: string
  is_elevation_recommended: boolean
  total_score: number
  contributing_factors: PriorityFactorItem[]
  nearby_verified_assets: VerifiedPublicAssetItem[]
  data_availability: {
    coordinates_available: boolean
    verified_public_assets_available: boolean
    affected_people_available: boolean
    recurrence_count_30d: number
    unavailable_reasons: string[]
  }
  decision_history: PriorityDecisionRecord[]
  advisory_disclaimer: string
}

export interface OfficerDecisionResult {
  grievance_id: string
  tracking_ref: string
  action: 'REJECTED_INVALID' | 'FORWARDED_DEPARTMENT'
  canonical_status: string
  status_label: string
  department_id: string | null
  department_name: string | null
  category_id: string
  version: number
  audit_event_id: string | null
  updated_at: string
}

export type ContractorResponseStatus =
  | 'NOT_CONTACTED'
  | 'AWAITING_RESPONSE'
  | 'ACCEPTED'
  | 'DECLINED'
  | 'FAILED_TO_RESPOND'
  | 'REASSIGNED'

export interface ScheduleConflictItem {
  conflicting_schedule_id: string
  conflicting_tracking_ref: string
  scheduled_date: string
  time_window_start: string
  time_window_end: string
  conflict_kind: 'OFFICER_OVERLAP' | 'CONTRACTOR_OVERLAP'
  detail: string
}

export interface ScheduleHistoryItem {
  id: string
  action: string
  previous_date: string | null
  previous_window_start: string | null
  previous_window_end: string | null
  new_date: string
  new_window_start: string
  new_window_end: string
  reason: string
  changed_by_user_id: string
  actor_role: string
  created_at: string
}

export interface FieldVisitScheduleItem {
  id: string
  grievance_id: string
  tracking_ref: string
  grievance_title: string
  department_id: string
  department_name: string
  scheduled_date: string
  time_window_start: string
  time_window_end: string
  assigned_officer_id: string | null
  assigned_officer_label: string | null
  contractor_contact_id: string | null
  contractor_name: string | null
  contractor_field_team: string | null
  contractor_email: string | null
  contractor_whatsapp: string | null
  field_work_task_id: string | null
  contractor_response_status: ContractorResponseStatus
  contractor_response_label: string
  contractor_response_note: string | null
  schedule_status: 'SCHEDULED' | 'RESCHEDULED' | 'COMPLETED' | 'CANCELLED'
  reschedule_count: number
  reschedule_reason: string | null
  notes: string
  has_conflict: boolean
  conflicts: ScheduleConflictItem[]
  history: ScheduleHistoryItem[]
  created_at: string
  updated_at: string
}

export interface PendingFieldWorkCandidate {
  grievance_id: string
  tracking_ref: string
  title: string
  department_id: string
  department_name: string
  canonical_status: string
  priority: string | null
  sla_due_at: string | null
  assigned_officer_id: string | null
}

export interface ScheduleWorkspaceResponse {
  start_date: string
  end_date: string
  schedules: FieldVisitScheduleItem[]
  pending_field_work: PendingFieldWorkCandidate[]
  total_conflicts: number
  contractor_availability_note: string
}

export interface EscalationHistoryItem {
  id: string
  escalation_tier: string
  trigger_kind: string
  escalation_reason: string | null
  escalated_by_role: string | null
  acknowledged_at: string | null
  created_at: string
}

export interface GrievanceEscalationHistoryResponse {
  grievance_id: string
  tracking_ref: string
  current_escalation_level: string | null
  items: EscalationHistoryItem[]
}

export async function fetchOfficerCommandCenter(
  departmentId?: string,
): Promise<OfficerCommandCenterResponse> {
  const qs = new URLSearchParams()
  if (departmentId) qs.set('department_id', departmentId)
  const suffix = qs.toString() ? `?${qs.toString()}` : ''
  return apiRequest<OfficerCommandCenterResponse>(`/api/v1/officer/command-center${suffix}`)
}

export async function fetchPriorityIntelligence(
  refOrId: string,
): Promise<PriorityIntelligenceResponse> {
  return apiRequest<PriorityIntelligenceResponse>(
    `/api/v1/officer/grievances/${encodeURIComponent(refOrId)}/priority-intelligence`,
  )
}

export async function submitPriorityDecision(
  refOrId: string,
  payload: {
    action: 'approve_recommendation' | 'override'
    target_priority?: PriorityLevel
    explanation: string
    expected_version?: number
  },
) {
  return apiRequest(
    `/api/v1/officer/grievances/${encodeURIComponent(refOrId)}/priority-decision`,
    {
      method: 'POST',
      body: JSON.stringify(payload),
    },
  )
}

export async function rejectInvalidGrievance(
  refOrId: string,
  payload: { reason: string; expected_version?: number },
): Promise<OfficerDecisionResult> {
  return apiRequest<OfficerDecisionResult>(
    `/api/v1/officer/grievances/${encodeURIComponent(refOrId)}/reject`,
    {
      method: 'POST',
      body: JSON.stringify(payload),
    },
  )
}

export async function forwardGrievanceDepartment(
  refOrId: string,
  payload: {
    target_department_id: string
    target_category_id?: string
    reason: string
    expected_version?: number
  },
): Promise<OfficerDecisionResult> {
  return apiRequest<OfficerDecisionResult>(
    `/api/v1/officer/grievances/${encodeURIComponent(refOrId)}/forward-department`,
    {
      method: 'POST',
      body: JSON.stringify(payload),
    },
  )
}

export async function escalateGrievanceManually(
  refOrId: string,
  payload: { tier: 'L1_WARNING' | 'L2_OVERDUE' | 'L2_CRITICAL_ACK'; reason: string },
): Promise<EscalationHistoryItem> {
  return apiRequest<EscalationHistoryItem>(
    `/api/v1/officer/escalations/grievances/${encodeURIComponent(refOrId)}`,
    {
      method: 'POST',
      body: JSON.stringify(payload),
    },
  )
}

export async function fetchGrievanceEscalationHistory(
  refOrId: string,
): Promise<GrievanceEscalationHistoryResponse> {
  return apiRequest<GrievanceEscalationHistoryResponse>(
    `/api/v1/officer/escalations/grievances/${encodeURIComponent(refOrId)}/history`,
  )
}

export async function fetchScheduleWorkspace(params: {
  start_date?: string
  end_date?: string
  department_id?: string
  grievance_id?: string
} = {}): Promise<ScheduleWorkspaceResponse> {
  const qs = new URLSearchParams()
  if (params.start_date) qs.set('start_date', params.start_date)
  if (params.end_date) qs.set('end_date', params.end_date)
  if (params.department_id) qs.set('department_id', params.department_id)
  if (params.grievance_id) qs.set('grievance_id', params.grievance_id)
  const suffix = qs.toString() ? `?${qs.toString()}` : ''
  return apiRequest<ScheduleWorkspaceResponse>(`/api/v1/officer/schedules${suffix}`)
}

export async function createFieldVisitSchedule(payload: {
  grievance_ref_or_id: string
  department_id?: string
  scheduled_date: string
  time_window_start: string
  time_window_end: string
  assigned_officer_id?: string | null
  contractor_contact_id?: string | null
  notes?: string
  allow_conflict_override?: boolean
}): Promise<FieldVisitScheduleItem> {
  return apiRequest<FieldVisitScheduleItem>('/api/v1/officer/schedules', {
    method: 'POST',
    body: JSON.stringify(payload),
  })
}

export async function rescheduleFieldVisit(
  scheduleId: string,
  payload: {
    scheduled_date: string
    time_window_start: string
    time_window_end: string
    assigned_officer_id?: string | null
    contractor_contact_id?: string | null
    reschedule_reason: string
    allow_conflict_override?: boolean
  },
): Promise<FieldVisitScheduleItem> {
  return apiRequest<FieldVisitScheduleItem>(
    `/api/v1/officer/schedules/${encodeURIComponent(scheduleId)}/reschedule`,
    {
      method: 'PATCH',
      body: JSON.stringify(payload),
    },
  )
}
