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
