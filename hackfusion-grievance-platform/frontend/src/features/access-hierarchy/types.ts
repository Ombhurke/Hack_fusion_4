export type UserTier = 'citizen' | 'officer' | 'admin'
export type ProvisionAction = 'ASSIGN' | 'REVOKE' | 'PROMOTE' | 'DEMOTE'

export interface RolePermissionEntry {
  permission_code: string
  description: string
  category: string
}

export interface TierDefinition {
  role: UserTier
  tier_level: number
  display_title: string
  permissions: RolePermissionEntry[]
}

export interface RolePermissionMatrixResponse {
  tiers: TierDefinition[]
  total_permissions: number
}

export interface AccessCheckRequest {
  permission_code: string
}

export interface AccessCheckResponse {
  permission_code: string
  is_allowed: boolean
  effective_role: UserTier
  is_platform_admin?: boolean
  reason: string
}

export interface StaffProvisioningRequest {
  target_user_id: string
  assigned_role: 'officer' | 'admin'
  department_id?: string | null
  jurisdiction_id?: string | null
  assignment_id?: string | null
  action?: ProvisionAction
  expires_at?: string | null
  reason: string
}

export interface StaffProvisioningResponse {
  provisioning_id: string
  target_user_id: string
  new_role: UserTier
  action: ProvisionAction
  audit_storage_mode: 'persisted' | 'migration_pending'
}
