import type {
  CategoryMasterItem,
  CitizenCorrectionHistoryResponse,
  CitizenProfile,
  CorrectionRequestItem,
  CreateGrievancePayload,
  GrievanceDetail,
  GrievanceFilterGroup,
  GrievanceListResponse,
  JurisdictionItem,
  LanguageCode,
  OfficerCorrectionQueueResponse,
} from '../types/citizen'
import type {
  AuditComparisonFilters,
  AuditComparisonResponse,
  DepartmentPerformanceFilters,
  DepartmentPerformanceResponse,
  DepartmentScorecardsResponse,
  HistoricalTrendsResponse,
  OfficerQueueFilters,
  OfficerWorkQueueResponse,
  OfficerWorkloadCalendarFilters,
  OfficerWorkloadCalendarResponse,
  OfficerWorkloadFilters,
  OfficerWorkloadResponse,
  PivotDrilldownResponse,
  PivotFilters,
  PivotReportResponse,
  ScorecardFilters,
  TrendsFilters,
} from '../types/officer'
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

export async function fetchOfficerWorkQueue(
  filters: OfficerQueueFilters = {},
): Promise<OfficerWorkQueueResponse> {
  const qs = new URLSearchParams()
  if (filters.department_id) qs.set('department_id', filters.department_id)
  if (filters.status) qs.set('status', filters.status)
  if (filters.category) qs.set('category', filters.category)
  if (filters.subcategory) qs.set('subcategory', filters.subcategory)
  if (filters.jurisdiction_id) qs.set('jurisdiction_id', filters.jurisdiction_id)
  if (filters.assigned_officer_id) qs.set('assigned_officer_id', filters.assigned_officer_id)
  if (filters.unassigned) qs.set('unassigned', 'true')
  if (filters.assigned_scope && filters.assigned_scope !== 'all') {
    qs.set('assigned_scope', filters.assigned_scope)
  }
  if (filters.priority) qs.set('priority', filters.priority)
  if (filters.date_from) qs.set('date_from', filters.date_from)
  if (filters.date_to) qs.set('date_to', filters.date_to)
  if (filters.search?.trim()) qs.set('search', filters.search.trim())
  if (filters.sort) qs.set('sort', filters.sort)
  qs.set('limit', String(filters.limit ?? 20))
  qs.set('offset', String(filters.offset ?? 0))

  return apiRequest<OfficerWorkQueueResponse>(`/api/v1/officer/grievances?${qs.toString()}`)
}

export async function fetchOfficerWorkload(
  filters: OfficerWorkloadFilters = {},
): Promise<OfficerWorkloadResponse> {
  const qs = new URLSearchParams()
  if (filters.department_id) qs.set('department_id', filters.department_id)
  if (filters.officer_key) qs.set('officer_key', filters.officer_key)
  if (filters.priority) qs.set('priority', filters.priority)
  if (filters.status) qs.set('status', filters.status)
  if (filters.jurisdiction_id) qs.set('jurisdiction_id', filters.jurisdiction_id)
  if (filters.sla_state && filters.sla_state !== 'all') {
    qs.set('sla_state', filters.sla_state)
  }
  if (filters.date_from) qs.set('date_from', filters.date_from)
  if (filters.date_to) qs.set('date_to', filters.date_to)
  if (filters.sort) qs.set('sort', filters.sort)

  return apiRequest<OfficerWorkloadResponse>(`/api/v1/officer/workload?${qs.toString()}`)
}

export async function fetchDepartmentPerformance(
  filters: DepartmentPerformanceFilters = {},
): Promise<DepartmentPerformanceResponse> {
  const qs = new URLSearchParams()
  if (filters.date_from) qs.set('date_from', filters.date_from)
  if (filters.date_to) qs.set('date_to', filters.date_to)
  if (filters.department_ids) {
    for (const deptId of filters.department_ids) {
      if (deptId) qs.append('department_ids', deptId)
    }
  }
  if (filters.metrics) {
    for (const metric of filters.metrics) {
      if (metric) qs.append('metrics', metric)
    }
  }
  if (filters.category) qs.set('category', filters.category)
  if (filters.jurisdiction_id) qs.set('jurisdiction_id', filters.jurisdiction_id)

  const query = qs.toString()
  return apiRequest<DepartmentPerformanceResponse>(
    query
      ? `/api/v1/officer/analytics/department-performance?${query}`
      : '/api/v1/officer/analytics/department-performance',
  )
}

export async function fetchOfficerWorkloadCalendar(
  filters: OfficerWorkloadCalendarFilters = {},
): Promise<OfficerWorkloadCalendarResponse> {
  const qs = new URLSearchParams()
  if (filters.start_date) qs.set('start_date', filters.start_date)
  if (filters.end_date) qs.set('end_date', filters.end_date)
  if (filters.view) qs.set('view', filters.view)
  if (filters.department_id) qs.set('department_id', filters.department_id)
  if (filters.officer_key) qs.set('officer_key', filters.officer_key)
  if (filters.priority) qs.set('priority', filters.priority)
  if (filters.status) qs.set('status', filters.status)
  if (filters.jurisdiction_id) qs.set('jurisdiction_id', filters.jurisdiction_id)
  if (filters.assigned_scope && filters.assigned_scope !== 'all') {
    qs.set('assigned_scope', filters.assigned_scope)
  }

  const query = qs.toString()
  return apiRequest<OfficerWorkloadCalendarResponse>(
    query ? `/api/v1/officer/workload-calendar?${query}` : '/api/v1/officer/workload-calendar',
  )
}

export async function fetchGrievanceAuditComparison(
  refOrId: string,
  filters: AuditComparisonFilters = {},
): Promise<AuditComparisonResponse> {
  const qs = new URLSearchParams()
  if (filters.event_type) qs.set('event_type', filters.event_type)
  if (filters.actor_type) qs.set('actor_type', filters.actor_type)
  if (filters.field_name) qs.set('field_name', filters.field_name)
  if (filters.date_from) qs.set('date_from', filters.date_from)
  if (filters.date_to) qs.set('date_to', filters.date_to)
  if (filters.limit !== undefined) qs.set('limit', String(filters.limit))
  if (filters.offset !== undefined) qs.set('offset', String(filters.offset))

  const query = qs.toString()
  const encodedRef = encodeURIComponent(refOrId.trim())
  return apiRequest<AuditComparisonResponse>(
    query
      ? `/api/v1/officer/grievances/${encodedRef}/audit-comparison?${query}`
      : `/api/v1/officer/grievances/${encodedRef}/audit-comparison`,
  )
}

export async function fetchOfficerPivotReport(
  filters: PivotFilters = {},
): Promise<PivotReportResponse> {
  const qs = new URLSearchParams()
  if (filters.row_dimension) qs.set('row_dimension', filters.row_dimension)
  if (filters.col_dimension) qs.set('col_dimension', filters.col_dimension)
  if (filters.measure) qs.set('measure', filters.measure)
  if (filters.aggregation) qs.set('aggregation', filters.aggregation)
  if (filters.data_source) qs.set('data_source', filters.data_source)
  if (filters.department_id) qs.set('department_id', filters.department_id)
  if (filters.jurisdiction_id) qs.set('jurisdiction_id', filters.jurisdiction_id)
  if (filters.category) qs.set('category', filters.category)
  if (filters.priority) qs.set('priority', filters.priority)
  if (filters.status) qs.set('status', filters.status)
  if (filters.date_from) qs.set('date_from', filters.date_from)
  if (filters.date_to) qs.set('date_to', filters.date_to)
  const query = qs.toString()
  return apiRequest<PivotReportResponse>(
    query ? `/api/v1/officer/analytics/pivot?${query}` : '/api/v1/officer/analytics/pivot',
  )
}

export async function fetchOfficerPivotDrilldown(params: {
  row_dimension: string
  row_key: string
  col_dimension?: string | null
  col_key?: string | null
  measure: string
  filters?: PivotFilters
  limit?: number
  offset?: number
}): Promise<PivotDrilldownResponse> {
  const qs = new URLSearchParams()
  qs.set('row_dimension', params.row_dimension)
  qs.set('row_key', params.row_key)
  if (params.col_dimension && params.col_key) {
    qs.set('col_dimension', params.col_dimension)
    qs.set('col_key', params.col_key)
  }
  qs.set('measure', params.measure)
  const f = params.filters ?? {}
  if (f.data_source) qs.set('data_source', f.data_source)
  if (f.department_id) qs.set('department_id', f.department_id)
  if (f.jurisdiction_id) qs.set('jurisdiction_id', f.jurisdiction_id)
  if (f.category) qs.set('category', f.category)
  if (f.priority) qs.set('priority', f.priority)
  if (f.status) qs.set('status', f.status)
  if (f.date_from) qs.set('date_from', f.date_from)
  if (f.date_to) qs.set('date_to', f.date_to)
  if (params.limit !== undefined) qs.set('limit', String(params.limit))
  if (params.offset !== undefined) qs.set('offset', String(params.offset))
  return apiRequest<PivotDrilldownResponse>(`/api/v1/officer/analytics/pivot/drilldown?${qs.toString()}`)
}

export async function fetchOfficerTrends(
  filters: TrendsFilters = {},
): Promise<HistoricalTrendsResponse> {
  const qs = new URLSearchParams()
  if (filters.grain) qs.set('grain', filters.grain)
  if (filters.data_source) qs.set('data_source', filters.data_source)
  if (filters.department_id) qs.set('department_id', filters.department_id)
  if (filters.jurisdiction_id) qs.set('jurisdiction_id', filters.jurisdiction_id)
  if (filters.category) qs.set('category', filters.category)
  if (filters.priority) qs.set('priority', filters.priority)
  if (filters.status) qs.set('status', filters.status)
  if (filters.date_from) qs.set('date_from', filters.date_from)
  if (filters.date_to) qs.set('date_to', filters.date_to)
  const q = qs.toString()
  return apiRequest<HistoricalTrendsResponse>(
    q ? `/api/v1/officer/analytics/trends?${q}` : '/api/v1/officer/analytics/trends',
  )
}

export async function fetchDepartmentScorecards(
  filters: ScorecardFilters = {},
): Promise<DepartmentScorecardsResponse> {
  const qs = new URLSearchParams()
  if (filters.department_id) qs.append('department_ids', filters.department_id)
  if (filters.jurisdiction_id) qs.set('jurisdiction_id', filters.jurisdiction_id)
  if (filters.category) qs.set('category', filters.category)
  if (filters.date_from) qs.set('date_from', filters.date_from)
  if (filters.date_to) qs.set('date_to', filters.date_to)
  const q = qs.toString()
  return apiRequest<DepartmentScorecardsResponse>(
    q ? `/api/v1/officer/analytics/scorecards?${q}` : '/api/v1/officer/analytics/scorecards',
  )
}

export async function fetchCitizenCorrectionHistory(
  refOrId: string,
): Promise<CitizenCorrectionHistoryResponse> {
  return apiRequest<CitizenCorrectionHistoryResponse>(
    `/api/v1/grievances/${encodeURIComponent(refOrId.trim())}/correction-history`,
  )
}

export async function submitCitizenCorrectionRequest(
  refOrId: string,
  payload: {
    requested_changes: Record<string, string | null>
    correction_reason: string
    expected_version?: number
  },
): Promise<CorrectionRequestItem> {
  return apiRequest<CorrectionRequestItem>(
    `/api/v1/grievances/${encodeURIComponent(refOrId.trim())}/correction-requests`,
    {
      method: 'POST',
      body: JSON.stringify(payload),
    },
  )
}

export async function cancelCitizenCorrectionRequest(
  refOrId: string,
  requestId: string,
): Promise<CorrectionRequestItem> {
  return apiRequest<CorrectionRequestItem>(
    `/api/v1/grievances/${encodeURIComponent(refOrId.trim())}/correction-requests/${encodeURIComponent(requestId)}/cancel`,
    { method: 'POST' },
  )
}

export async function fetchOfficerCorrectionRequests(
  statusFilter = '',
): Promise<OfficerCorrectionQueueResponse> {
  const qs = new URLSearchParams()
  if (statusFilter) qs.set('status', statusFilter)
  const query = qs.toString()
  return apiRequest<OfficerCorrectionQueueResponse>(
    query ? `/api/v1/officer/correction-requests?${query}` : '/api/v1/officer/correction-requests',
  )
}

export async function decideOfficerCorrectionRequest(
  requestId: string,
  approve: boolean,
  decisionReason: string,
): Promise<CorrectionRequestItem> {
  const action = approve ? 'approve' : 'reject'
  return apiRequest<CorrectionRequestItem>(
    `/api/v1/officer/correction-requests/${encodeURIComponent(requestId)}/${action}`,
    {
      method: 'POST',
      body: JSON.stringify({ decision_reason: decisionReason }),
    },
  )
}
