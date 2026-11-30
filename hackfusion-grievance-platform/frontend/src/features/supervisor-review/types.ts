export type SupervisorDecisionKind = 'APPROVE_RESOLUTION' | 'RETURN_TO_OFFICER' | 'CLOSE_CASE'
export type ReviewQueueFilterMode = 'pending_review' | 'reopened' | 'escalated' | 'all'

export interface SupervisorReviewQueueItem {
  id: string
  tracking_ref: string
  title: string
  canonical_status: string
  status_label: string
  priority: string
  version: number
  department_id: string | null
  department_name: string | null
  taluka_name: string | null
  assigned_officer_id: string | null
  sla_due_at: string | null
  updated_at: string
}

export interface SupervisorReviewQueueResponse {
  filter_mode: ReviewQueueFilterMode
  total: number
  items: SupervisorReviewQueueItem[]
}

export interface SupervisorDecisionResponse {
  grievance_id: string
  tracking_ref: string
  decision: SupervisorDecisionKind
  from_status: string
  to_status: string
  status_label: string
  status_history_id: string
  resolved_at: string | null
  closed_at: string | null
  updated_at: string
}
