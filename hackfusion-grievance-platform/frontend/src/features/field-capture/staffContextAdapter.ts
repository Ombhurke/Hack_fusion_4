import { fetchFieldStaffContext } from '../../services/loksunoApi'
import type { FieldStaffContextResponse } from '../../types/citizen'

/**
 * Typed O1/O2 staff identity and assignment adapter.
 * Production runtime calls the authenticated backend and fails closed when unavailable.
 */
export interface StaffContextAdapter {
  getActiveStaffContext: () => Promise<FieldStaffContextResponse>
}

export const defaultStaffContextAdapter: StaffContextAdapter = {
  getActiveStaffContext: fetchFieldStaffContext,
}
