import type {
  CategoryMasterItem,
  JurisdictionItem,
  PriorityLevel,
} from './citizen'

export type QueueSortOption =
  | 'newest'
  | 'oldest'
  | 'recently_updated'
  | 'priority_oldest'
  | 'priority_newest'
  | 'priority_recently_updated'
  | 'priority_sla_due'
export type AssignmentFilterScope = 'all' | 'assigned_to_me' | 'unassigned'

export interface PriorityCountsSummary {
  critical: number
  high: number
  medium: number
  low: number
  unspecified: number
  total: number
}

export interface StaffScopeDepartment {
  department_id: string
  department_code: string
  department_name: string
  role: string
  jurisdiction_id: string | null
  jurisdiction_name: string | null
}

export interface OfficerQueueCaseCardItem {
  id: string
  tracking_ref: string
  title: string
  public_summary: string
  category_id: string
  category_name: string
  subcategory: string
  department_id: string
  department_name: string
  jurisdiction_id: string | null
  taluka_name: string
  locality: string
  canonical_status: string
  status_label: string
  priority: PriorityLevel | null
  sla_due_at: string | null
  assigned_officer_id: string | null
  is_assigned_to_me: boolean
  is_sensitive: boolean
  created_at: string
  updated_at: string
}

export interface OfficerQueueFilters {
  department_id?: string
  status?: string
  category?: string
  subcategory?: string
  jurisdiction_id?: string
  assigned_officer_id?: string
  unassigned?: boolean
  assigned_scope?: AssignmentFilterScope
  priority?: PriorityLevel | ''
  date_from?: string
  date_to?: string
  search?: string
  sort?: QueueSortOption
  limit?: number
  offset?: number
}

export interface OfficerQueueFilterOptions {
  statuses: string[]
  priorities: PriorityLevel[]
  departments: StaffScopeDepartment[]
  categories: CategoryMasterItem[]
  jurisdictions: JurisdictionItem[]
}

export interface OfficerWorkQueueResponse {
  actor_user_id: string
  staff_roles: string[]
  permitted_departments: StaffScopeDepartment[]
  total_count: number
  priority_counts?: PriorityCountsSummary
  limit: number
  offset: number
  has_more: boolean
  applied_filters: {
    department_id: string | null
    status: string | null
    category: string | null
    subcategory: string | null
    jurisdiction_id: string | null
    assigned_officer_id: string | null
    unassigned: boolean
    assigned_scope: AssignmentFilterScope
    priority: PriorityLevel | null
    date_from: string | null
    date_to: string | null
    search: string | null
    sort: QueueSortOption
  }
  filter_options: OfficerQueueFilterOptions
  items: OfficerQueueCaseCardItem[]
}

export type WorkloadSortOption =
  | 'highest_workload'
  | 'lowest_workload'
  | 'most_critical'
  | 'most_overdue'
  | 'officer_label'

export type SlaStateFilter = 'all' | 'overdue' | 'on_track' | 'no_sla'

export interface DepartmentWorkloadSummary {
  total_grievances: number
  assigned_grievances: number
  unassigned_grievances: number
  active_grievances: number
  resolved_grievances: number
  overdue_grievances: number
  on_track_grievances: number
  missing_sla_grievances: number
}

export interface OfficerWorkloadBucket {
  officer_key: string
  display_label: string
  is_current_actor: boolean
  directory_available: boolean
  assigned_total: number
  active_assigned: number
  resolved_assigned: number
  critical_count: number
  high_count: number
  medium_count: number
  low_count: number
  unspecified_priority_count: number
  overdue_count: number
  share_of_total_percent: number
}

export interface UnassignedWorkloadSummary {
  total_unassigned: number
  active_unassigned: number
  resolved_unassigned: number
  priority_breakdown: PriorityCountsSummary
  status_breakdown: Record<string, number>
}

export interface SlaBreakdownSummary {
  overdue_active: number
  on_track_active: number
  missing_sla_active: number
  resolved_or_closed: number
}

export interface OfficerFilterOption {
  officer_key: string
  display_label: string
  is_current_actor: boolean
}

export interface WorkloadDataAvailability {
  has_active_staff_assignments: boolean
  staff_directory_available: boolean
  sla_data_present: boolean
  note: string
}

export interface OfficerWorkloadFilters {
  department_id?: string
  officer_key?: string
  priority?: PriorityLevel | ''
  status?: string
  jurisdiction_id?: string
  sla_state?: SlaStateFilter
  date_from?: string
  date_to?: string
  sort?: WorkloadSortOption
}

export interface OfficerWorkloadResponse {
  actor_user_id: string
  staff_roles: string[]
  permitted_departments: StaffScopeDepartment[]
  department_summary: DepartmentWorkloadSummary
  officer_workloads: OfficerWorkloadBucket[]
  unassigned_workload: UnassignedWorkloadSummary
  priority_breakdown: PriorityCountsSummary
  status_breakdown: Record<string, number>
  sla_breakdown: SlaBreakdownSummary
  applied_filters: {
    department_id: string | null
    officer_id: string | null
    officer_key: string | null
    priority: PriorityLevel | null
    status: string | null
    jurisdiction_id: string | null
    sla_state: SlaStateFilter
    date_from: string | null
    date_to: string | null
    sort: WorkloadSortOption
  }
  filter_options: OfficerQueueFilterOptions
  officer_filter_options: OfficerFilterOption[]
  metric_definitions: Record<string, string>
  data_availability: WorkloadDataAvailability
}
