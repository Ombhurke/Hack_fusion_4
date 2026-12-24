export type AdminUserType = 'Admin' | 'Citizen' | 'Officer'
export type AdminUserStatus = 'Active' | 'Expired' | 'Inactive' | 'Pending'
export type AdminStaffRole = 'officer' | 'supervisor' | 'admin'
export type EffectiveAssignmentStatus = 'active' | 'expired' | 'revoked'

export interface AdminSessionStatus {
  is_admin: boolean
  user_id: string
  email: string | null
}

export interface AdminSummary {
  total_users: number
  total_officers: number
  active_officers: number
  total_staff?: number | null
  active_staff?: number | null
  platform_admins?: number | null
  pending_invites?: number | null
  unstaffed_scopes?: number | null
}

export interface AdminStaffAssignmentItem {
  id: string
  role: AdminStaffRole
  department_id: string
  department_name: string
  jurisdiction_id: string | null
  jurisdiction_name: string | null
  is_active: boolean
  expires_at: string | null
  effective_status: EffectiveAssignmentStatus
  created_at: string
  updated_at: string
}

export interface AdminProvisioningAuditItem {
  id: string
  admin_user_id: string
  assigned_role: AdminStaffRole
  department_id: string | null
  action: 'ASSIGN' | 'REVOKE' | 'PROMOTE' | 'DEMOTE'
  reason: string
  created_at: string
}

export interface AdminUserListItem {
  user_id: string
  display_name: string
  email: string
  user_type: AdminUserType
  is_platform_admin?: boolean
  staff_roles?: AdminStaffRole[]
  department_id: string | null
  department_name: string | null
  jurisdiction_id: string | null
  jurisdiction_name: string | null
  assigned_departments?: string[]
  assignment_count?: number
  status: AdminUserStatus
  assignment_id: string | null
  assignments?: AdminStaffAssignmentItem[]
  created_at: string
}

export interface AdminUserDetailResponse extends AdminUserListItem {
  audit_history?: AdminProvisioningAuditItem[]
}

export interface AdminUserListResponse {
  items: AdminUserListItem[]
  total: number
  limit: number
  offset: number
}

export interface AdminDepartmentOption {
  id: string
  source_department_id: string
  department_name: string
  jurisdiction_ids?: string[]
}

export interface AdminJurisdictionOption {
  id: string
  jurisdiction_code: string
  name: string
  jurisdiction_level: string
}

export interface AdminOptionsResponse {
  departments: AdminDepartmentOption[]
  jurisdictions: AdminJurisdictionOption[]
}

export interface AdminUnstaffedScopeItem {
  department_id: string
  department_name: string
  jurisdiction_id: string
  jurisdiction_name: string
}

export interface AdminUnstaffedScopesResponse {
  items: AdminUnstaffedScopeItem[]
  total: number
}

export interface AdminAppointOfficerPayload {
  user_id: string
  source_department_id: string
  jurisdiction_code?: string | null
  role?: AdminStaffRole
  expires_at?: string | null
  reason?: string | null
}

export interface AdminInviteOfficerPayload {
  email: string
  display_name?: string
  source_department_id: string
  jurisdiction_code?: string | null
  role?: AdminStaffRole
  expires_at?: string | null
  reason?: string | null
}

export interface AdminOfficerActionResponse {
  assignment_id: string
  user_id: string
  email: string | null
  role: AdminStaffRole
  expires_at?: string | null
  status: 'APPOINTED' | 'INVITED_AND_APPOINTED'
  message: string
}
