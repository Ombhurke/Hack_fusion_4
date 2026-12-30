import { API_V1_BASE, featureAuthFetch } from '../sharedAuthFetch'
import { extractApiErrorDetail } from '../../utils/apiError'

export type WorkOrderStatus =
  | 'DRAFT'
  | 'READY_FOR_ASSIGNMENT'
  | 'ASSIGNED'
  | 'AWAITING_CONFIRMATION'
  | 'ACCEPTED'
  | 'REJECTED'
  | 'IN_PROGRESS'
  | 'ON_HOLD'
  | 'COMPLETION_SUBMITTED'
  | 'COMPLETED'
  | 'OVERDUE'
  | 'CANCELLED'
  | 'REASSIGNED'

export type WorkOrderPriority = 'CRITICAL' | 'HIGH' | 'MEDIUM' | 'LOW'

export type ContractorAvailabilityStatus = 'AVAILABLE' | 'BUSY' | 'ON_LEAVE' | 'UNAVAILABLE'

export type ContractorVerificationStatus = 'UNVERIFIED' | 'PENDING' | 'VERIFIED' | 'REJECTED'

export type WorkOrderDomainEventType =
  | 'contractor.assignment.created'
  | 'contractor.assignment.updated'
  | 'contractor.acknowledgement.requested'
  | 'contractor.acknowledgement.received'
  | 'contractor.assignment.accepted'
  | 'contractor.assignment.declined'
  | 'contractor.assignment.timeout'

export interface DirectoryDepartmentOption {
  department_id: string
  department_name: string
  service_scope: string
}

export interface DirectoryJurisdictionOption {
  jurisdiction_id: string
  name: string
  jurisdiction_code: string
  jurisdiction_level: string
}

export interface DirectoryCategoryOption {
  category_id: string
  category_name: string
  subcategory: string
  department_id: string
}

export interface ContractorDirectoryRecord {
  id: string
  department_id: string
  department_name: string
  jurisdiction_id: string | null
  jurisdiction_label: string | null
  zone_or_ward: string | null
  full_name: string
  organization_name?: string | null
  email: string | null
  email_valid: boolean
  whatsapp_phone: string | null
  whatsapp_phone_valid: boolean
  designation: string | null
  field_team: string | null
  responsibilities: string | null
  skills: string[]
  service_categories: string[]
  service_areas?: string[]
  base_latitude?: number | null
  base_longitude?: number | null
  service_radius_km?: number | null
  verification_status?: ContractorVerificationStatus
  availability_status: ContractorAvailabilityStatus
  max_concurrent_work_orders: number
  is_active: boolean
  notes: string
  active_work_orders_count: number
  active_assignments_count: number
  scheduled_visits_count: number
  current_assignment_statuses: string[]
  capacity_utilization_pct: number
  is_over_capacity: boolean
  is_eligible_for_assignment: boolean
  eligibility_blockers: string[]
  created_at: string
  updated_at: string
}

export interface ContractorDirectoryResponse {
  contractors: ContractorDirectoryRecord[]
  departments: DirectoryDepartmentOption[]
  jurisdictions: DirectoryJurisdictionOption[]
  categories: DirectoryCategoryOption[]
}

export interface ContractorSuitabilityItem {
  contractor: ContractorDirectoryRecord
  suitability_score: number
  eligible: boolean
  schedule_conflict: boolean
  match_reasons: string[]
  blocking_reasons: string[]
  reliability_score: number | null
}

export interface WorkOrderHistoryItem {
  id: string
  work_order_id: string
  grievance_id: string
  event_type: string
  from_status: string | null
  to_status: string | null
  previous_contractor_id: string | null
  previous_contractor_name: string | null
  new_contractor_id: string | null
  new_contractor_name: string | null
  actor_user_id: string | null
  actor_role: string
  reason: string
  created_at: string
}

export interface WorkOrderItem {
  id: string
  work_order_number: string
  grievance_id: string
  tracking_ref: string
  grievance_status: string
  department_id: string
  department_name: string
  jurisdiction_id: string | null
  jurisdiction_name: string | null
  contractor_contact_id: string | null
  contractor_name: string | null
  contractor_field_team: string | null
  field_visit_schedule_id: string | null
  contractor_assignment_id: string | null
  contractor_assignment_status: string | null
  status: WorkOrderStatus
  priority: WorkOrderPriority
  title: string
  issue_description: string
  location_label: string
  service_category: string | null
  required_skills: string[]
  work_instructions: string
  visit_date: string | null
  visit_window_start: string | null
  visit_window_end: string | null
  confirmation_deadline: string | null
  resolution_deadline: string | null
  is_overdue: boolean
  accepted_at: string | null
  started_at: string | null
  completion_submitted_at: string | null
  completed_at: string | null
  cancelled_at: string | null
  reassigned_from_id: string | null
  reassignment_reason: string | null
  cancellation_reason: string | null
  allowed_next_statuses: WorkOrderStatus[]
  history: WorkOrderHistoryItem[]
  version: number
  created_at: string
  updated_at: string
}

export interface EligibleGrievanceForWorkOrder {
  grievance_id: string
  tracking_ref: string
  title: string
  status: string
  priority: WorkOrderPriority
  department_id: string
  department_name: string
  category_id: string | null
  category_name: string | null
  location_label: string
  sla_resolution_due_at: string | null
  has_active_work_order: boolean
}

export interface WorkOrderSummaryKPIs {
  total_work_orders: number
  draft_or_ready: number
  assigned_or_awaiting: number
  accepted_or_in_progress: number
  completion_submitted: number
  completed: number
  overdue: number
  rejected_or_reassigned: number
  active_contractors: number
}

export interface V4ActiveWorkOrderSummary {
  id: string
  task_id: string
  case_id: string
  tracking_ref: string | null
  title: string
  department_id: string | null
  department_name: string | null
  priority: string | null
  status: string
  responsible_label: string | null
  task_revision: number
  due_at: string | null
  is_overdue: boolean
  updated_at: string | null
}

export interface WorkOrderWorkspaceResponse {
  kpis: WorkOrderSummaryKPIs
  work_orders: WorkOrderItem[]
  v4_tasks?: V4ActiveWorkOrderSummary[]
  eligible_grievances: EligibleGrievanceForWorkOrder[]
  contractors: ContractorDirectoryRecord[]
}

export interface ContractorPerformanceItem {
  contractor_id: string
  contractor_name: string
  department_id: string
  department_name: string
  field_team: string | null
  is_active: boolean
  availability_status: ContractorAvailabilityStatus
  total_assigned: number
  accepted_count: number
  rejected_count: number
  completed_count: number
  overdue_count: number
  reassigned_count: number
  average_resolution_hours: number | null
  on_time_completion_rate_pct: number | null
  reassignment_frequency_pct: number | null
  reliability_score: number | null
  data_status: 'SUFFICIENT_DATA' | 'INSUFFICIENT_HISTORY'
}

export interface ContractorPerformanceResponse {
  items: ContractorPerformanceItem[]
  generated_at: string
}

export interface ContractorAssignmentHistoryItem {
  work_order_id: string
  work_order_number: string
  grievance_id: string
  tracking_ref: string
  title: string
  status: string
  priority: string
  visit_date: string | null
  resolution_deadline: string | null
  accepted_at: string | null
  completed_at: string | null
  created_at: string
}

export interface ContractorDetailResponse {
  contractor: ContractorDirectoryRecord
  performance: ContractorPerformanceItem | null
  recent_work_orders: ContractorAssignmentHistoryItem[]
}

export interface ContractorDiscoveryFactor {
  factor:
    | 'verification_and_active'
    | 'department_scope'
    | 'skill_category'
    | 'service_area'
    | 'distance'
    | 'availability_and_schedule'
    | 'workload_capacity'
    | 'performance_history'
  status: 'MATCHED' | 'MISMATCH' | 'BLOCKED' | 'UNAVAILABLE_DATA' | 'ADVISORY'
  detail: string
}

export interface ContractorDiscoveryCandidate {
  contractor: ContractorDirectoryRecord
  eligible: boolean
  eligibility_result: 'ELIGIBLE' | 'INELIGIBLE'
  suitability_score: number
  distance_km: number | null
  distance_status: 'COMPUTED' | 'UNAVAILABLE'
  skill_match: 'MATCHED' | 'MISMATCH' | 'UNSPECIFIED'
  service_area_match: 'MATCHED' | 'OUT_OF_AREA' | 'UNAVAILABLE_DATA'
  availability_match: 'AVAILABLE' | 'BUSY' | 'UNAVAILABLE' | 'SCHEDULE_CONFLICT'
  workload_summary: string
  schedule_conflict: boolean
  reliability_score: number | null
  matching_explanation: string[]
  blocking_reasons: string[]
  unavailable_fields: string[]
  factors: ContractorDiscoveryFactor[]
}

export interface ContractorDiscoveryResponse {
  grievance_id: string
  tracking_ref: string
  department_id: string
  department_name: string
  jurisdiction_id: string | null
  jurisdiction_name: string | null
  location_label: string
  required_service_category: string | null
  required_skills: string[]
  location_available: boolean
  grievance_latitude: number | null
  grievance_longitude: number | null
  location_source: string | null
  location_accuracy_metres: number | null
  location_unavailable_reason: string | null
  total_evaluated: number
  eligible_count: number
  recommended_contractor_id: string | null
  advisory_notice: string
  discovery_log_id: string | null
  unavailable_fields: string[]
  candidates: ContractorDiscoveryCandidate[]
  evaluated_at: string
}

export interface WorkOrderDomainEventItem {
  id: string
  event_type: WorkOrderDomainEventType
  work_order_id: string | null
  work_order_number: string | null
  assignment_id: string | null
  grievance_id: string
  department_id: string
  contractor_contact_id: string | null
  correlation_id: string
  idempotency_key: string | null
  delivery_status: string | null
  contractor_response: string | null
  payload: Record<string, unknown>
  occurred_at: string
}

export interface WorkOrderEventsResponse {
  events: WorkOrderDomainEventItem[]
}

async function parseJsonOrThrow<T>(resp: Response, fallbackMsg: string): Promise<T> {
  if (!resp.ok) {
    throw new Error(await extractApiErrorDetail(resp, fallbackMsg))
  }
  return (await resp.json()) as T
}

export async function fetchContractorDirectory(params?: {
  departmentId?: string
  includeInactive?: boolean
  availability?: string
  skill?: string
  search?: string
}): Promise<ContractorDirectoryResponse> {
  const qs = new URLSearchParams()
  if (params?.departmentId) qs.set('department_id', params.departmentId)
  if (params?.includeInactive !== undefined) {
    qs.set('include_inactive', String(params.includeInactive))
  }
  if (params?.availability) qs.set('availability', params.availability)
  if (params?.skill) qs.set('skill', params.skill)
  if (params?.search) qs.set('search', params.search)
  const suffix = qs.toString() ? `?${qs.toString()}` : ''
  const resp = await featureAuthFetch(`${API_V1_BASE}/officer/contractors${suffix}`)
  return parseJsonOrThrow<ContractorDirectoryResponse>(
    resp,
    'Unable to load contractor directory.',
  )
}

export async function createContractorProfile(payload: {
  department_id: string
  full_name: string
  organization_name?: string | null
  email?: string
  phone?: string
  designation?: string
  field_team?: string
  jurisdiction_id?: string | null
  jurisdiction_label?: string
  zone_or_ward?: string
  skills: string[]
  service_categories: string[]
  service_areas?: string[]
  base_latitude?: number | null
  base_longitude?: number | null
  service_radius_km?: number | null
  verification_status?: ContractorVerificationStatus
  availability_status: ContractorAvailabilityStatus
  max_concurrent_work_orders: number
  notes?: string
}): Promise<ContractorDirectoryRecord> {
  const resp = await featureAuthFetch(`${API_V1_BASE}/officer/contractors`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })
  return parseJsonOrThrow<ContractorDirectoryRecord>(resp, 'Unable to register contractor.')
}

export async function updateContractorProfile(
  contractorId: string,
  payload: Record<string, unknown>,
): Promise<ContractorDirectoryRecord> {
  const resp = await featureAuthFetch(`${API_V1_BASE}/officer/contractors/${contractorId}`, {
    method: 'PATCH',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })
  return parseJsonOrThrow<ContractorDirectoryRecord>(resp, 'Unable to update contractor profile.')
}

export async function toggleContractorActiveStatus(
  contractorId: string,
  is_active: boolean,
  reason: string,
): Promise<ContractorDirectoryRecord> {
  const resp = await featureAuthFetch(`${API_V1_BASE}/officer/contractors/${contractorId}/status`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ is_active, reason }),
  })
  return parseJsonOrThrow<ContractorDirectoryRecord>(resp, 'Unable to update contractor status.')
}

export async function fetchContractorPerformance(
  departmentId?: string,
): Promise<ContractorPerformanceResponse> {
  const qs = departmentId ? `?department_id=${encodeURIComponent(departmentId)}` : ''
  const resp = await featureAuthFetch(`${API_V1_BASE}/officer/contractors/performance${qs}`)
  return parseJsonOrThrow<ContractorPerformanceResponse>(
    resp,
    'Unable to load contractor performance metrics.',
  )
}

export async function fetchWorkOrdersWorkspace(params?: {
  departmentId?: string
  status?: string
  priority?: string
  overdueOnly?: boolean
  search?: string
  grievanceRefOrId?: string
}): Promise<WorkOrderWorkspaceResponse> {
  const qs = new URLSearchParams()
  if (params?.departmentId) qs.set('department_id', params.departmentId)
  if (params?.status) qs.set('status', params.status)
  if (params?.priority) qs.set('priority', params.priority)
  if (params?.overdueOnly) qs.set('overdue_only', 'true')
  if (params?.search) qs.set('search', params.search)
  if (params?.grievanceRefOrId) qs.set('grievance_ref_or_id', params.grievanceRefOrId)
  const suffix = qs.toString() ? `?${qs.toString()}` : ''
  const resp = await featureAuthFetch(`${API_V1_BASE}/officer/work-orders${suffix}`)
  return parseJsonOrThrow<WorkOrderWorkspaceResponse>(resp, 'Unable to load work orders workspace.')
}

export async function fetchSuitableContractors(params: {
  departmentId: string
  grievanceRefOrId?: string
  visitDate?: string
  visitWindowStart?: string
  visitWindowEnd?: string
}): Promise<ContractorSuitabilityItem[]> {
  const qs = new URLSearchParams({ department_id: params.departmentId })
  if (params.grievanceRefOrId) qs.set('grievance_ref_or_id', params.grievanceRefOrId)
  if (params.visitDate) qs.set('visit_date', params.visitDate)
  if (params.visitWindowStart) qs.set('visit_window_start', params.visitWindowStart)
  if (params.visitWindowEnd) qs.set('visit_window_end', params.visitWindowEnd)
  const resp = await featureAuthFetch(`${API_V1_BASE}/officer/work-orders/candidates?${qs.toString()}`)
  return parseJsonOrThrow<ContractorSuitabilityItem[]>(
    resp,
    'Unable to evaluate suitable contractors.',
  )
}

export async function createWorkOrder(payload: {
  grievance_ref_or_id: string
  work_instructions: string
  required_skills: string[]
  initial_status?: 'DRAFT' | 'READY_FOR_ASSIGNMENT'
  contractor_contact_id?: string | null
  visit_date?: string | null
  visit_window_start?: string | null
  visit_window_end?: string | null
  confirmation_deadline?: string | null
  resolution_deadline?: string | null
}): Promise<WorkOrderItem> {
  const resp = await featureAuthFetch(`${API_V1_BASE}/officer/work-orders`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })
  return parseJsonOrThrow<WorkOrderItem>(resp, 'Unable to create work order.')
}

export async function assignWorkOrderContractor(
  workOrderId: string,
  payload: {
    contractor_contact_id: string
    visit_date: string
    visit_window_start: string
    visit_window_end: string
    resolution_deadline: string
    confirmation_deadline?: string
    work_instructions?: string
    await_confirmation?: boolean
    note?: string
  },
): Promise<WorkOrderItem> {
  const resp = await featureAuthFetch(`${API_V1_BASE}/officer/work-orders/${workOrderId}/assign`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })
  return parseJsonOrThrow<WorkOrderItem>(resp, 'Unable to assign contractor to work order.')
}

export async function transitionWorkOrderStatus(
  workOrderId: string,
  to_status: WorkOrderStatus,
  reason: string,
): Promise<WorkOrderItem> {
  const resp = await featureAuthFetch(
    `${API_V1_BASE}/officer/work-orders/${workOrderId}/transition`,
    {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ to_status, reason }),
    },
  )
  return parseJsonOrThrow<WorkOrderItem>(resp, 'Unable to update work order status.')
}

export async function reassignWorkOrderContractor(
  workOrderId: string,
  payload: {
    new_contractor_contact_id: string
    reason: string
    visit_date?: string
    visit_window_start?: string
    visit_window_end?: string
    resolution_deadline?: string
    work_instructions?: string
  },
): Promise<WorkOrderItem> {
  const resp = await featureAuthFetch(
    `${API_V1_BASE}/officer/work-orders/${workOrderId}/reassign`,
    {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    },
  )
  return parseJsonOrThrow<WorkOrderItem>(resp, 'Unable to reassign work order.')
}

export async function fetchContractorDetail(
  contractorId: string,
): Promise<ContractorDetailResponse> {
  const resp = await featureAuthFetch(`${API_V1_BASE}/officer/contractors/${contractorId}`)
  return parseJsonOrThrow<ContractorDetailResponse>(resp, 'Unable to load contractor details.')
}

export async function discoverContractors(params: {
  grievanceRefOrId: string
  departmentId?: string
  requiredSkills?: string[]
  serviceCategory?: string
  visitDate?: string
  visitWindowStart?: string
  visitWindowEnd?: string
  maxDistanceKm?: number
}): Promise<ContractorDiscoveryResponse> {
  const qs = new URLSearchParams({ grievance_ref_or_id: params.grievanceRefOrId })
  if (params.departmentId) qs.set('department_id', params.departmentId)
  if (params.requiredSkills) {
    for (const sk of params.requiredSkills) {
      if (sk.trim()) qs.append('required_skills', sk.trim())
    }
  }
  if (params.serviceCategory) qs.set('service_category', params.serviceCategory)
  if (params.visitDate) qs.set('visit_date', params.visitDate)
  if (params.visitWindowStart) qs.set('visit_window_start', params.visitWindowStart)
  if (params.visitWindowEnd) qs.set('visit_window_end', params.visitWindowEnd)
  if (params.maxDistanceKm !== undefined) qs.set('max_distance_km', String(params.maxDistanceKm))
  const resp = await featureAuthFetch(`${API_V1_BASE}/officer/work-orders/discover?${qs.toString()}`)
  return parseJsonOrThrow<ContractorDiscoveryResponse>(
    resp,
    'Unable to run deterministic contractor discovery.',
  )
}

export async function fetchWorkOrderEvents(
  workOrderId: string,
): Promise<WorkOrderEventsResponse> {
  const resp = await featureAuthFetch(
    `${API_V1_BASE}/officer/work-orders/${workOrderId}/events`,
  )
  return parseJsonOrThrow<WorkOrderEventsResponse>(resp, 'Unable to load work order events.')
}

export async function recordWorkOrderAcknowledgement(
  workOrderId: string,
  payload: {
    decision: 'ACCEPTED' | 'DECLINED'
    channel: 'PORTAL' | 'EMAIL' | 'WHATSAPP' | 'PHONE_CALL' | 'OFFICER_RECORDED'
    note?: string
    correlation_id?: string
  },
): Promise<WorkOrderItem> {
  const resp = await featureAuthFetch(
    `${API_V1_BASE}/officer/work-orders/${workOrderId}/acknowledgement`,
    {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    },
  )
  return parseJsonOrThrow<WorkOrderItem>(resp, 'Unable to record contractor acknowledgement.')
}
