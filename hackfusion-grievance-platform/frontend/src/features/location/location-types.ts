export interface Coordinates {
  lat: number
  lng: number
}

export type GpsErrorCode =
  | 'PERMISSION_DENIED'
  | 'POSITION_UNAVAILABLE'
  | 'TIMEOUT'
  | 'UNSUPPORTED'
  | 'INSECURE_CONTEXT'
  | 'PERMISSIONS_POLICY'
  | 'UNKNOWN'

export type LocationCaptureStatus =
  | 'idle'
  | 'consent_prompt'
  | 'locating'
  | 'pin_unconfirmed'
  | 'pin_confirmed'
  | 'manual_fallback'
  | 'error'

export interface LocationState {
  status: LocationCaptureStatus
  consentGranted: boolean
  gpsOrigin: Coordinates | null
  pinCoords: Coordinates | null
  accuracyMetres: number | null
  lowAccuracy: boolean
  capturedAt: string | null
  pinAdjusted: boolean
  errorCode: GpsErrorCode | null
}

export type LocationAction =
  | { type: 'OPEN_CONSENT_PROMPT' }
  | { type: 'CANCEL_CONSENT' }
  | { type: 'START_LOCATING' }
  | {
      type: 'GPS_SUCCESS'
      coords: Coordinates
      accuracyMetres: number | null
      lowAccuracy: boolean
      capturedAt: string
    }
  | { type: 'GPS_ERROR'; errorCode: GpsErrorCode }
  | { type: 'MOVE_PIN'; coords: Coordinates }
  | { type: 'RESET_PIN_TO_GPS' }
  | { type: 'CONFIRM_PIN' }
  | { type: 'USE_MANUAL_FALLBACK' }
  | { type: 'CLEAR_LOCATION' }

export interface GrievanceLocationSubmission {
  latitude: number
  longitude: number
  accuracy_metres: number | null
  location_source: 'BROWSER_GPS_CONFIRMED'
  consent_granted: true
  confirmed_by_citizen: true
  captured_at: string | null
}
