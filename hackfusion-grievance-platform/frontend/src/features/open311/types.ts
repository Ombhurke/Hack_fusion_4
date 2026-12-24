export interface Open311ServiceItem {
  service_code: string
  service_name: string
  description: string
  metadata: boolean
  type: string
  keywords: string[]
  group: string
}

export type Open311CoordinateProvenance =
  | 'explicit_coordinates'
  | 'map_pin'
  | 'address_only'

export interface Open311CreateRequest {
  service_code: string
  description: string
  address_string?: string
  lat?: number
  long?: number
  coordinate_provenance?: Open311CoordinateProvenance
  first_name?: string
  last_name?: string
  phone?: string
  email?: string
  idempotency_token?: string
}

export interface Open311CreatedResponse {
  service_request_id: string
  service_notice?: string
  account_id?: string
}

export interface Open311RequestStatusResponse {
  service_request_id: string
  status: 'open' | 'closed'
  status_notes?: string
  service_name: string
  service_code: string
  description: string
  agency_responsible: string
  service_notice?: string
  requested_datetime: string
  updated_datetime: string
  address?: string
  lat?: number
  long?: number
}
