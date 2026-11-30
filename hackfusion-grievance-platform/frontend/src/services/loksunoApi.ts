import type {
  CategoryMasterItem,
  CitizenHeatmapResponse,
  CitizenMapLayersResponse,
  CitizenProfile,
  CreateGrievancePayload,
  DepartmentCatalogItem,
  DepartmentServiceAreasResponse,
  GrievanceDetail,
  GrievanceFilterGroup,
  GrievanceListResponse,
  JurisdictionItem,
  LanguageCode,
  TemporalDataSource,
  TemporalGeoViewResponse,
  TimeGrain,
} from '../types/citizen'
import { getCurrentAccessToken } from './authService'

const API_BASE_URL = (
  (import.meta.env.VITE_API_BASE_URL as string | undefined)?.trim() || 'http://127.0.0.1:8000'
).replace(/\/+$/, '')

export class LokSunoApiError extends Error {
  status: number

  constructor(status: number, message: string) {
    super(message)
    this.name = 'LokSunoApiError'
    this.status = status
  }
}

async function authorizedFetch(path: string, init: RequestInit = {}): Promise<Response> {
  const token = await getCurrentAccessToken()
  if (!token) {
    throw new LokSunoApiError(401, 'Your session has expired. Please sign in again.')
  }

  const headers = new Headers(init.headers)
  headers.set('Authorization', `Bearer ${token}`)
  if (init.body && !headers.has('Content-Type')) {
    headers.set('Content-Type', 'application/json')
  }

  let response: Response
  try {
    response = await fetch(`${API_BASE_URL}${path}`, {
      ...init,
      headers,
    })
  } catch {
    throw new LokSunoApiError(
      0,
      'Unable to reach the LokSuno server. Please verify the API service is running.',
    )
  }

  if (!response.ok) {
    let message = 'Request failed. Please review your input and try again.'
    try {
      const errBody = (await response.json()) as { detail?: unknown }
      if (typeof errBody.detail === 'string' && errBody.detail.trim()) {
        message = errBody.detail
      } else if (Array.isArray(errBody.detail) && errBody.detail.length > 0) {
        const first = errBody.detail[0] as { msg?: unknown }
        if (typeof first?.msg === 'string') {
          message = first.msg
        }
      }
    } catch {
      // Ignore non-JSON error bodies
    }
    throw new LokSunoApiError(response.status, message)
  }

  return response
}

async function apiRequest<T>(path: string, init: RequestInit = {}): Promise<T> {
  const response = await authorizedFetch(path, init)
  return (await response.json()) as T
}

export async function fetchMyProfile(): Promise<CitizenProfile> {
  return apiRequest<CitizenProfile>('/api/v1/me/profile')
}

export async function updateMyProfile(payload: {
  display_name: string
  preferred_language: LanguageCode
}): Promise<CitizenProfile> {
  return apiRequest<CitizenProfile>('/api/v1/me/profile', {
    method: 'PUT',
    body: JSON.stringify(payload),
  })
}

export async function fetchCategoryCatalog(): Promise<CategoryMasterItem[]> {
  return apiRequest<CategoryMasterItem[]>('/api/v1/catalog/categories')
}

export async function fetchJurisdictionCatalog(): Promise<JurisdictionItem[]> {
  return apiRequest<JurisdictionItem[]>('/api/v1/catalog/jurisdictions')
}

export async function createGrievance(payload: CreateGrievancePayload): Promise<GrievanceDetail> {
  return apiRequest<GrievanceDetail>('/api/v1/grievances', {
    method: 'POST',
    body: JSON.stringify(payload),
  })
}

export async function fetchMyGrievances(
  statusFilter: GrievanceFilterGroup = 'all',
): Promise<GrievanceListResponse> {
  const qs = new URLSearchParams({ status_filter: statusFilter })
  return apiRequest<GrievanceListResponse>(`/api/v1/grievances?${qs.toString()}`)
}

export async function fetchGrievanceDetail(refOrId: string): Promise<GrievanceDetail> {
  return apiRequest<GrievanceDetail>(`/api/v1/grievances/${encodeURIComponent(refOrId)}`)
}

function parseReceiptFilename(contentDisposition: string | null, fallbackRef: string): string {
  if (contentDisposition) {
    const match = /filename="([^"]+)"/i.exec(contentDisposition)
    if (match?.[1]?.trim()) {
      return match[1].trim()
    }
  }
  const safeRef = fallbackRef.replace(/[^A-Za-z0-9_-]/g, '-') || 'grievance'
  return `LokSuno-Receipt-${safeRef}.pdf`
}

export async function downloadGrievanceReceipt(
  refOrId: string,
): Promise<{ blob: Blob; filename: string }> {
  const response = await authorizedFetch(
    `/api/v1/grievances/${encodeURIComponent(refOrId)}/receipt.pdf`,
    {
      headers: {
        Accept: 'application/pdf',
      },
    },
  )
  const blob = await response.blob()
  const filename = parseReceiptFilename(response.headers.get('Content-Disposition'), refOrId)
  return { blob, filename }
}

export async function fetchCitizenMapLayers(): Promise<CitizenMapLayersResponse> {
  return apiRequest<CitizenMapLayersResponse>('/api/v1/map/layers')
}

export async function fetchCitizenHeatmap(options?: {
  categoryId?: string | null
  zoom?: number
}): Promise<CitizenHeatmapResponse> {
  const params = new URLSearchParams()
  if (options?.categoryId) {
    params.set('category_id', options.categoryId)
  }
  if (typeof options?.zoom === 'number' && Number.isFinite(options.zoom)) {
    params.set('zoom', String(Math.round(options.zoom)))
  }
  const qs = params.toString()
  return apiRequest<CitizenHeatmapResponse>(`/api/v1/map/heatmap${qs ? `?${qs}` : ''}`)
}

export async function fetchDepartmentsCatalog(): Promise<DepartmentCatalogItem[]> {
  return apiRequest<DepartmentCatalogItem[]>('/api/v1/catalog/departments')
}

export async function fetchDepartmentServiceAreas(options: {
  departmentId: string
  jurisdictionId?: string | null
}): Promise<DepartmentServiceAreasResponse> {
  const params = new URLSearchParams()
  params.set('department_id', options.departmentId)
  if (options.jurisdictionId) {
    params.set('jurisdiction_id', options.jurisdictionId)
  }
  return apiRequest<DepartmentServiceAreasResponse>(`/api/v1/map/service-areas?${params.toString()}`)
}

export async function fetchTemporalGeoViews(options: {
  grain: TimeGrain
  dataSource: TemporalDataSource
  dateFrom: string
  dateTo: string
  departmentId?: string | null
  jurisdictionId?: string | null
  activePeriod?: string | null
  comparePeriod?: string | null
}): Promise<TemporalGeoViewResponse> {
  const params = new URLSearchParams()
  params.set('grain', options.grain)
  params.set('data_source', options.dataSource)
  params.set('date_from', options.dateFrom)
  params.set('date_to', options.dateTo)
  if (options.departmentId) params.set('department_id', options.departmentId)
  if (options.jurisdictionId) params.set('jurisdiction_id', options.jurisdictionId)
  if (options.activePeriod) params.set('active_period', options.activePeriod)
  if (options.comparePeriod) params.set('compare_period', options.comparePeriod)
  return apiRequest<TemporalGeoViewResponse>(`/api/v1/map/temporal-views?${params.toString()}`)
}
