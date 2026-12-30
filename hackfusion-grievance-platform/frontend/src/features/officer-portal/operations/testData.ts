import type { CityCase, Incident, OperationsEvent } from './operationsApi'

let n = 0
export function event(over: Partial<OperationsEvent> = {}): OperationsEvent {
  n += 1
  return {
    event_id: `e${n}`, event_type: 'grievance.received', event_version: '1.0', occurred_at: new Date(Date.UTC(2026, 11, 1, 0, n)).toISOString(),
    correlation_id: 'c1', grievance_id: 'g1', work_order_id: null, assignment_id: null, contractor_id: null, status: 'recorded',
    delivery_status: null, contractor_response: null, source_group: 'core_grievance', payload: {}, category: 'grievance', severity: null,
    tracking_ref: 'LS-SYNTH-1', department_id: 'd1', workflow_id: null, source_table: 'app.grievances', ...over,
  }
}

export function cityCase(over: Partial<CityCase> = {}): CityCase {
  return {
    grievance_id: 'g1', tracking_ref: 'LS-SYNTH-1', title: 'Synthetic leak', category_id: 'C003', category_name: 'Water Supply',
    department_id: 'd1', department_name: 'Water Supply Department', priority: 'HIGH', status: 'IN_PROGRESS', is_sensitive: false,
    area_label: 'Area A', taluka: null, policy_version: null, shared_incident_id: null, location_basis: 'area_only', position: null, sla_due_at: null, created_at: '2026-12-01T00:00:00Z', updated_at: '2026-12-01T00:00:00Z',
    contractor: null, evidence: { citizen_attachments: 0, completion_items: 0, pending_review: 0, approved: 0, rejected: 0, last_submitted_at: null },
    pending_approvals: 0, incident_severity: null, incident_count: 0, next_permitted_action: 'Assign an eligible contractor or field team.', recent_events: [], ...over,
  }
}

export const contractor = (over: Partial<NonNullable<CityCase['contractor']>> = {}): NonNullable<CityCase['contractor']> => ({
  name: 'Synthetic Works', organization: null, response: 'IN_PROGRESS', work_order_id: 'w1', work_order_number: 'WO-1',
  work_order_status: 'IN_PROGRESS', visit_date: null, resolution_deadline: null, ...over,
})

export function incident(over: Partial<Incident> = {}): Incident {
  return {
    incident_id: 'i1', dedup_key: 'STALLED_WORKFLOW:job:1', category: 'STALLED_WORKFLOW', severity: 'HIGH', status: 'OPEN', title: 'Workflow job stalled',
    grievance_id: 'g1', tracking_ref: 'LS-SYNTH-1', department_id: 'd1', department_name: 'Water Supply Department', workflow_id: null, work_order_id: null,
    source_table: 'app.workflow_jobs', source_record_id: 'j1', source_event: 'lease_expired', detected_at: '2026-12-01T00:00:00Z', last_successful_activity_at: null,
    evidence: [{ label: 'Job type', value: 'department_employee_work' }], recommended_action: 'Retry the job once.', authority_level: 2,
    recovery_operation: 'RETRY_JOB', recovery_target_id: 'j1', condition_active: true, escalation_level: 0, review_due_at: null, assigned_reviewer_role: null, human_intervention_required: false, recorded: true, history: [], ...over,
  }
}
