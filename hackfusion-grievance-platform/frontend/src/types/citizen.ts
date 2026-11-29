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

export const RADIUS_SEARCH_PRESETS = [250, 500, 1000, 2000, 5000] as const
export type RadiusPresetMetres = (typeof RADIUS_SEARCH_PRESETS)[number]

export interface RadiusSearchGrievanceItem {
  id: string
  tracking_ref: string
  title: string
  category_id: string
  category_name: string
  subcategory: string
  canonical_status: string
  status_label: string
  created_at: string
  distance_metres: number
  latitude: number
  longitude: number
}

export interface RadiusSearchResponse {
  center_lat: number
  center_lng: number
  radius_metres: number
  total_count: number
  page: number
  page_size: number
  has_more: boolean
  items: RadiusSearchGrievanceItem[]
}

export type AreaShapeKind = 'polygon' | 'rectangle'

export interface GeoJsonPolygonGeometry {
  type: 'Polygon'
  coordinates: [number, number][][]
}

export interface AreaSearchGrievanceItem {
  id: string
  tracking_ref: string
  title: string
  category_id: string
  category_name: string
  subcategory: string
  canonical_status: string
  status_label: string
  created_at: string
  latitude: number
  longitude: number
}

export interface AreaSearchResponse {
  shape_kind: AreaShapeKind
  vertex_count: number
  area_sq_km: number
  total_count: number
  page: number
  page_size: number
  has_more: boolean
  items: AreaSearchGrievanceItem[]
}

export interface GeocodingResultItem {
  provider: string
  display_address: string
  locality_hint: string | null
  latitude: number
  longitude: number
  bounding_box: number[] | null
  place_type: string | null
  importance: number | null
}

export interface ForwardGeocodeResponse {
  provider: string
  query: string
  cached: boolean
  results: GeocodingResultItem[]
}

export interface ReverseGeocodeResponse {
  provider: string
  latitude: number
  longitude: number
  cached: boolean
  found: boolean
  result: GeocodingResultItem | null
  disclaimer: string
}
