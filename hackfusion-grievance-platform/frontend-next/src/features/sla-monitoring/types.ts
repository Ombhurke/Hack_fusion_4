export interface SlaRiskPrediction {
  risk_level:
    | 'NORMAL'
    | 'APPROACHING'
    | 'AT_RISK'
    | 'OVERDUE'
    | 'RESOLVED_ON_TIME'
    | 'RESOLVED_LATE'
  basis: 'historical_and_age' | 'sla_threshold_only' | 'completed' | 'no_deadline'
  sample_size: number
  median_resolution_hours: number | null
  p75_resolution_hours: number | null
  p90_resolution_hours: number | null
  case_age_hours: number
  remaining_hours: number | null
  sla_window_hours: number | null
  projected_total_hours: number | null
  estimated_breach_ratio: number | null
  is_ml_model: boolean
  explanation: string
}

export interface SlaBreakdownResponse {
  grievance_id: string | null
  tracking_ref: string | null
  canonical_status: string
  priority: string
  sla_days: number
  timezone: string
  calendar_version: string
  is_24x7_exempt: boolean
  working_days: number[]
  holidays_skipped: string[]
  non_working_days_skipped: number
  sla_due_at: string
  critical_ack_due_at: string | null
  sla_health: string
  remaining_hours: number
  risk_prediction?: SlaRiskPrediction | null
}
