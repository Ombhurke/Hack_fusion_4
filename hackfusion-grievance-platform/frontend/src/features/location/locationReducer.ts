import type { LocationAction, LocationState } from './location-types'

/**
 * Pure location permission and pin confirmation state machine.
 * Adapted from Claude-Office's pure reducer and permission transition pattern
 * (src/officeReducer.ts and src/permissions.ts).
 */
export const INITIAL_LOCATION_STATE: LocationState = {
  status: 'idle',
  consentGranted: false,
  gpsOrigin: null,
  pinCoords: null,
  accuracyMetres: null,
  lowAccuracy: false,
  capturedAt: null,
  pinAdjusted: false,
  errorCode: null,
}

export function locationReducer(state: LocationState, action: LocationAction): LocationState {
  switch (action.type) {
    case 'OPEN_CONSENT_PROMPT':
      return {
        ...state,
        status: 'consent_prompt',
        errorCode: null,
      }

    case 'CANCEL_CONSENT':
      return {
        ...INITIAL_LOCATION_STATE,
      }

    case 'START_LOCATING':
      return {
        ...state,
        status: 'locating',
        consentGranted: true,
        errorCode: null,
      }

    case 'GPS_SUCCESS': {
      if (!state.consentGranted) {
        return state
      }
      return {
        status: 'pin_unconfirmed',
        consentGranted: true,
        gpsOrigin: action.coords,
        pinCoords: action.coords,
        accuracyMetres: action.accuracyMetres,
        lowAccuracy: action.lowAccuracy,
        capturedAt: action.capturedAt,
        pinAdjusted: false,
        errorCode: null,
      }
    }

    case 'GPS_ERROR':
      return {
        ...INITIAL_LOCATION_STATE,
        status: 'error',
        errorCode: action.errorCode,
      }

    case 'MOVE_PIN': {
      if (!state.consentGranted || !state.gpsOrigin) {
        return state
      }
      return {
        ...state,
        status: 'pin_unconfirmed',
        pinCoords: action.coords,
        pinAdjusted:
          action.coords.lat !== state.gpsOrigin.lat || action.coords.lng !== state.gpsOrigin.lng,
      }
    }

    case 'RESET_PIN_TO_GPS': {
      if (!state.consentGranted || !state.gpsOrigin) {
        return state
      }
      return {
        ...state,
        status: 'pin_unconfirmed',
        pinCoords: state.gpsOrigin,
        pinAdjusted: false,
      }
    }

    case 'CONFIRM_PIN': {
      if (!state.consentGranted || !state.pinCoords) {
        return state
      }
      return {
        ...state,
        status: 'pin_confirmed',
      }
    }

    case 'USE_MANUAL_FALLBACK':
      return {
        ...INITIAL_LOCATION_STATE,
        status: 'manual_fallback',
      }

    case 'CLEAR_LOCATION':
      return {
        ...INITIAL_LOCATION_STATE,
      }
  }
}
