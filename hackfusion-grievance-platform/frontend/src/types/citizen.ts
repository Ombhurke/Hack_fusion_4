import type { GrievanceLocationSubmission } from '../features/location/location-types'

export type LanguageCode = 'en' | 'hi' | 'mr'

export type PortalRoute =
  | 'dashboard'
  | 'new_grievance'
  | 'my_grievances'
  | 'grievance_detail'
  | 'profile'

export type GrievanceFilterGroup =
  | 'all'
  | 'under_review'
  | 'in_progress'
  | 'resolved'
  | 'closed'

export type PriorityLevel = 'CRITICAL' | 'HIGH' | 'MEDIUM' | 'LOW'

export interface CitizenProfile {
  id: string
  email: string | null
  display_name: string | null
  preferred_language: LanguageCode
  profile_complete: boolean
  account_role: 'citizen'
  created_at?: string | null
  updated_at?: string | null
}

export interface CategoryMasterItem {
  category_id: string
  category_name: string
  subcategory: string
  responsible_department_id: string
  responsible_department_code: string
  responsible_department_name: string
  sla_days: number
  default_priority: PriorityLevel
  sensitive: boolean
  identity_hiding: boolean
}

export interface JurisdictionItem {
  id: string
  jurisdiction_code: string
  name: string
  jurisdiction_level: string
}

export interface CreateGrievancePayload {
  title: string
  category_id: string
  subcategory: string
  description: string
  jurisdiction_id: string
  locality: string
  location?: GrievanceLocationSubmission | null
}

export interface GrievanceLocationDetail {
  location_source: 'BROWSER_GPS_CONFIRMED' | 'LOCALITY_FALLBACK' | 'UNKNOWN'
  latitude?: number | null
  longitude?: number | null
  accuracy_metres?: number | null
  captured_at?: string | null
  confirmed_by_citizen_at?: string | null
}

export interface GrievanceSummaryCounts {
  total: number
  under_review: number
  in_progress: number
  resolved: number
  closed: number
}

export interface GrievanceListItem {
  id: string
  tracking_ref: string
  title: string
  category_id: string
  category_name: string
  subcategory: string
  department_name: string
  taluka_name: string
  locality: string
  canonical_status: string
  status_label: string
  status_group: 'under_review' | 'in_progress' | 'resolved' | 'closed'
  is_sensitive: boolean
  sla_days: number
  sla_due_at: string | null
  created_at: string
  updated_at: string
}

export interface GrievanceListResponse {
  counts: GrievanceSummaryCounts
  items: GrievanceListItem[]
}

export interface GrievanceStatusHistoryItem {
  id: string
  from_status: string | null
  to_status: string
  to_status_label: string
  actor_kind: string
  reason_code: string
  safe_note: string | null
  created_at: string
}

export interface GrievanceDetail {
  id: string
  tracking_ref: string
  title: string
  description: string
  category_id: string
  category_name: string
  subcategory: string
  department_name: string
  taluka_name: string
  locality: string
  canonical_status: string
  status_label: string
  priority: PriorityLevel
  is_sensitive: boolean
  identity_hiding: boolean
  sla_days: number
  sla_due_at: string | null
  created_at: string
  updated_at: string
  status_history: GrievanceStatusHistoryItem[]
  location?: GrievanceLocationDetail | null
}

export interface MapGrievanceMarkerItem {
  id: string
  tracking_ref: string
  title: string
  category_id: string
  category_name: string
  canonical_status: string
  status_label: string
  latitude: number
  longitude: number
  accuracy_metres: number | null
  created_at: string
}

export interface MapBoundaryFeatureItem {
  id: string
  code: string
  name: string
  geometry: {
    type: string
    coordinates: unknown
  }
}

export interface MapLayerAvailabilityItem {
  id:
    | 'my_submitted_grievances'
    | 'grievance_clusters'
    | 'grievance_heatmap'
    | 'shared_grievance_heatmap'
    | 'taluka_boundaries'
    | 'department_service_areas'
  available: boolean
  unavailable_reason: string | null
  feature_count: number
}

export interface CitizenMapLayersResponse {
  layers: MapLayerAvailabilityItem[]
  my_grievances: MapGrievanceMarkerItem[]
  taluka_boundaries: MapBoundaryFeatureItem[]
  department_service_areas: MapBoundaryFeatureItem[]
}

export interface HeatmapCellItem {
  cell_lat: number
  cell_lng: number
  count: number
  intensity: number
}

export interface CitizenHeatmapResponse {
  available: boolean
  unavailable_reason: string | null
  scope: 'citizen_own' | 'cross_citizen_restricted'
  grid_size_deg: number
  min_cell_threshold: number
  total_eligible_records: number
  suppressed_records: number
  max_cell_count: number
  cells: HeatmapCellItem[]
  shared_heatmap_available: boolean
  shared_heatmap_unavailable_reason: string
}

export type ServiceAreaAvailabilityStatus =
  | 'VERIFIED_AVAILABLE'
  | 'UNAVAILABLE_SYNTHETIC_UNIFORM_MAPPING'
  | 'UNAVAILABLE_MISSING_POLYGON'
  | 'UNAVAILABLE_NO_COVERAGE'

export type ServiceAreaVerificationStatus =
  | 'VERIFIED'
  | 'UNVERIFIED_SYNTHETIC_UNIFORM'
  | 'UNAVAILABLE'

export interface DepartmentCatalogItem {
  id: string
  source_department_id: string
  department_name: string
  service_scope: string
  jurisdiction_type: string
}

export interface ServiceAreaProvenance {
  source_label: string
  is_authoritative: boolean
  is_synthetic_uniform_mapping: boolean
  osm_reference_only_disclaimer: string
  notes: string
}

export interface DepartmentServiceAreaFeature {
  id: string
  department_id: string
  department_name: string
  jurisdiction_id: string
  jurisdiction_code: string
  jurisdiction_name: string
  jurisdiction_level: string
  coverage_source: string
  verification_status: ServiceAreaVerificationStatus
  verified_at: string | null
  highlighted: boolean
  geometry: Record<string, unknown>
}

export interface ServiceAreaLegendItem {
  id: string
  label: string
  color: string
  style: 'solid' | 'dashed' | 'muted'
}

export interface DepartmentServiceAreasResponse {
  department: DepartmentCatalogItem
  jurisdiction_id: string | null
  coverage_available: boolean
  availability_status: ServiceAreaAvailabilityStatus
  verification_status: ServiceAreaVerificationStatus
  unavailable_reason: string | null
  source_provenance: ServiceAreaProvenance
  features: DepartmentServiceAreaFeature[]
  legend: ServiceAreaLegendItem[]
}

export type TimeGrain = 'daily' | 'weekly' | 'monthly'
export type TemporalDataSource = 'LIVE_OPERATIONAL' | 'SYNTHETIC_DEMO'

export interface TemporalProvenance {
  data_source: TemporalDataSource
  source_label: string
  is_synthetic: boolean
  timezone: string
  aggregation_level: string
  k_suppression_threshold: number
  boundary_disclaimer: string
}

export interface TemporalPeriodBucket {
  period_start: string
  period_label: string
  total_count: number | null
  suppressed: boolean
  jurisdiction_count: number
}

export interface TemporalJurisdictionAggregate {
  period_start: string
  jurisdiction_id: string
  jurisdiction_code: string
  jurisdiction_name: string
  jurisdiction_level: string
  count: number | null
  suppressed: boolean
  intensity: number
  boundary_available: boolean
  geometry: Record<string, unknown> | null
}

export interface MissingBoundaryJurisdiction {
  jurisdiction_id: string
  jurisdiction_code: string
  jurisdiction_name: string
  jurisdiction_level: string
  reason: string
}

export interface TemporalComparisonSummary {
  active_period: string
  compare_period: string
  active_total: number | null
  compare_total: number | null
  delta: number | null
  suppressed: boolean
}

export interface TemporalLegendBucket {
  id: string
  label: string
  color: string
  min_intensity: number
  max_intensity: number
}

export interface TemporalGeoViewResponse {
  grain: TimeGrain
  data_source: TemporalDataSource
  date_from: string
  date_to: string
  department_id: string | null
  jurisdiction_id: string | null
  active_period: string | null
  compare_period: string | null
  periods: TemporalPeriodBucket[]
  jurisdiction_aggregates: TemporalJurisdictionAggregate[]
  missing_boundary_jurisdictions: MissingBoundaryJurisdiction[]
  comparison_summary: TemporalComparisonSummary | null
  legend: TemporalLegendBucket[]
  source_provenance: TemporalProvenance
}
