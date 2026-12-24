import type {
  AdminAppointOfficerPayload,
  AdminInviteOfficerPayload,
  AdminOfficerActionResponse,
  AdminOptionsResponse,
  AdminSessionStatus,
  AdminSummary,
  AdminUnstaffedScopesResponse,
  AdminUserDetailResponse,
  AdminUserListResponse,
} from '../types/admin'
import { extractApiErrorDetail } from '../utils/apiError'
import { getCurrentAccessToken } from './authService'
import { LokSunoApiError } from './loksunoApi'

const API_BASE_URL = (import.meta.env.VITE_API_BASE_URL as string | undefined)?.trim() ?? ''

async function adminRequest<T>(path: string, init: RequestInit = {}): Promise<T> {
  const token = await getCurrentAccessToken()
  if (!token) {
    throw new LokSunoApiError(401, 'Authentication required. Please sign in.')
  }

  const headers = new Headers(init.headers)
  headers.set('Authorization', `Bearer ${token}`)
  if (init.body && !headers.has('Content-Type')) {
    headers.set('Content-Type', 'application/json')
  }

  const response = await fetch(`${API_BASE_URL}${path}`, {
    ...init,
    headers,
  })

  if (!response.ok) {
    let detail = `Request failed (${response.status})`
    try {
      const errBody = await response.json()
      detail = extractApiErrorDetail(errBody, detail)
    } catch {
      // ignore non-json error bodies
    }
    throw new LokSunoApiError(response.status, detail)
  }

  return (await response.json()) as T
}

export async function verifyAdminMe(): Promise<AdminSessionStatus> {
  return adminRequest<AdminSessionStatus>('/api/v1/admin/me')
}

export async function fetchAdminSummary(signal?: AbortSignal): Promise<AdminSummary> {
  return adminRequest<AdminSummary>('/api/v1/admin/summary', { signal })
}

export interface FetchAdminUsersParams {
  user_type?: 'all' | 'staff' | 'citizen' | 'officer' | 'supervisor' | 'dept_admin' | 'admin'
  officer_status?: 'all' | 'active' | 'expired' | 'inactive' | 'pending'
  department_id?: string
  jurisdiction_id?: string
  search?: string
  limit?: number
  offset?: number
}

export async function fetchAdminUsers(
  params: FetchAdminUsersParams = {},
  signal?: AbortSignal,
): Promise<AdminUserListResponse> {
  const query = new URLSearchParams()
  if (params.user_type) query.set('user_type', params.user_type)
  if (params.officer_status) query.set('officer_status', params.officer_status)
  if (params.department_id) query.set('department_id', params.department_id)
  if (params.jurisdiction_id) query.set('jurisdiction_id', params.jurisdiction_id)
  if (params.search?.trim()) query.set('search', params.search.trim())
  if (params.limit !== undefined) query.set('limit', String(params.limit))
  if (params.offset !== undefined) query.set('offset', String(params.offset))

  const qs = query.toString()
  return adminRequest<AdminUserListResponse>(`/api/v1/admin/users${qs ? `?${qs}` : ''}`, { signal })
}

export async function fetchAdminUserById(
  userId: string,
  signal?: AbortSignal,
): Promise<AdminUserDetailResponse> {
  return adminRequest<AdminUserDetailResponse>(`/api/v1/admin/users/${encodeURIComponent(userId)}`, {
    signal,
  })
}

export async function fetchAdminOptions(): Promise<AdminOptionsResponse> {
  return adminRequest<AdminOptionsResponse>('/api/v1/admin/options')
}

export async function fetchAdminUnstaffedScopes(
  limit = 20,
  signal?: AbortSignal,
): Promise<AdminUnstaffedScopesResponse> {
  return adminRequest<AdminUnstaffedScopesResponse>(
    `/api/v1/admin/unstaffed-scopes?limit=${encodeURIComponent(String(limit))}`,
    { signal },
  )
}

export async function appointExistingOfficer(
  payload: AdminAppointOfficerPayload,
): Promise<AdminOfficerActionResponse> {
  return adminRequest<AdminOfficerActionResponse>('/api/v1/admin/officers/appoint', {
    method: 'POST',
    body: JSON.stringify(payload),
  })
}

export async function inviteAndAppointOfficer(
  payload: AdminInviteOfficerPayload,
): Promise<AdminOfficerActionResponse> {
  return adminRequest<AdminOfficerActionResponse>('/api/v1/admin/officers/invite', {
    method: 'POST',
    body: JSON.stringify(payload),
  })
}
