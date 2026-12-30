'use client'
import { useCallback, useEffect, useReducer, useRef } from 'react'
import { INITIAL_LOCATION_STATE, locationReducer } from './locationReducer'
import {
  isGeolocationBlockedByPolicy,
  isLowAccuracyReading,
  isSecureGeolocationContext,
  mapGeolocationError,
  normalizeCoordinates,
} from './location-service'
import type { Coordinates, LocationState } from './location-types'
import { GEOLOCATION_TIMEOUT_MS } from './map-config'

const TARGET_ACCURACY_METRES = 35
const MAX_REFINEMENT_READINGS = 3
const MAX_REFINEMENT_DURATION_MS = Math.min(GEOLOCATION_TIMEOUT_MS, 10_000)

export interface UseBrowserGeolocationResult {
  state: LocationState
  openConsentPrompt: () => void
  cancelConsent: () => void
  confirmConsentAndLocate: () => void
  selectGeocodedLocation: (coords: Coordinates, displayAddress: string) => void
  applyAgentGpsLocation: (payload: {
    coords: Coordinates
    accuracyMetres: number | null
    capturedAt: string
    displayAddress?: string | null
  }) => void
  chooseOnMap: () => void
  movePin: (coords: Coordinates) => void
  resetPinToGps: () => void
  confirmPin: () => void
  selectManualFallback: () => void
  clearLocation: () => void
}

/**
 * Explicit-consent bounded-refinement browser geolocation hook.
 * Stops immediately on acceptable accuracy (<=35m), max readings (3), timeout (10s),
 * cancellation, or unmount. Never continuously tracks citizens.
 */
export function useBrowserGeolocation(): UseBrowserGeolocationResult {
  const [state, dispatch] = useReducer(locationReducer, INITIAL_LOCATION_STATE)
  const requestEpochRef = useRef(0)
  const watchIdRef = useRef<number | null>(null)
  const timerRef = useRef<number | null>(null)

  const stopActiveAcquisition = useCallback(() => {
    requestEpochRef.current += 1
    if (watchIdRef.current !== null && typeof navigator !== 'undefined' && navigator.geolocation) {
      try {
        navigator.geolocation.clearWatch?.(watchIdRef.current)
      } catch {
        // Ignore clearWatch errors on mocked/legacy providers
      }
      watchIdRef.current = null
    }
    if (timerRef.current !== null && typeof window !== 'undefined') {
      window.clearTimeout(timerRef.current)
      timerRef.current = null
    }
  }, [])

  useEffect(() => {
    return () => {
      stopActiveAcquisition()
    }
  }, [stopActiveAcquisition])

  const openConsentPrompt = useCallback(() => {
    dispatch({ type: 'OPEN_CONSENT_PROMPT' })
  }, [])

  const cancelConsent = useCallback(() => {
    stopActiveAcquisition()
    dispatch({ type: 'CANCEL_CONSENT' })
  }, [stopActiveAcquisition])

  const confirmConsentAndLocate = useCallback(() => {
    stopActiveAcquisition()
    if (!isSecureGeolocationContext()) {
      dispatch({ type: 'GPS_ERROR', errorCode: 'INSECURE_CONTEXT' })
      return
    }
    if (isGeolocationBlockedByPolicy()) {
      dispatch({ type: 'GPS_ERROR', errorCode: 'PERMISSIONS_POLICY' })
      return
    }
    if (typeof navigator === 'undefined' || !('geolocation' in navigator)) {
      dispatch({ type: 'GPS_ERROR', errorCode: 'UNSUPPORTED' })
      return
    }

    const epoch = requestEpochRef.current
    dispatch({ type: 'START_LOCATING' })

    let bestReading: {
      coords: Coordinates
      accuracyMetres: number | null
      capturedAt: string
    } | null = null
    let readingsCount = 0

    const finalizeReading = () => {
      if (epoch !== requestEpochRef.current) return
      stopActiveAcquisition()
      if (!bestReading) {
        dispatch({ type: 'GPS_ERROR', errorCode: 'POSITION_UNAVAILABLE' })
        return
      }
      dispatch({
        type: 'GPS_SUCCESS',
        coords: bestReading.coords,
        accuracyMetres: bestReading.accuracyMetres,
        lowAccuracy: isLowAccuracyReading(bestReading.accuracyMetres),
        capturedAt: bestReading.capturedAt,
      })
    }

    const handlePosition = (position: GeolocationPosition, isSingleShot: boolean) => {
      if (epoch !== requestEpochRef.current) return
      const normalized = normalizeCoordinates({
        lat: position.coords.latitude,
        lng: position.coords.longitude,
      })
      if (!normalized) {
        if (isSingleShot || !bestReading) {
          stopActiveAcquisition()
          dispatch({ type: 'GPS_ERROR', errorCode: 'POSITION_UNAVAILABLE' })
        }
        return
      }
      const rawAcc = position.coords.accuracy
      const accuracyMetres =
        typeof rawAcc === 'number' && Number.isFinite(rawAcc) && rawAcc >= 0
          ? Math.round(rawAcc * 100) / 100
          : null
      const capturedAt = new Date(position.timestamp || Date.now()).toISOString()

      const isBetter =
        bestReading === null ||
        (accuracyMetres !== null &&
          (bestReading.accuracyMetres === null || accuracyMetres < bestReading.accuracyMetres))
      if (isBetter) {
        bestReading = { coords: normalized, accuracyMetres, capturedAt }
      }
      readingsCount += 1

      if (
        isSingleShot ||
        (accuracyMetres !== null && accuracyMetres <= TARGET_ACCURACY_METRES) ||
        readingsCount >= MAX_REFINEMENT_READINGS
      ) {
        finalizeReading()
      }
    }

    const handleError = (error: GeolocationPositionError) => {
      if (epoch !== requestEpochRef.current) return
      stopActiveAcquisition()
      if (bestReading) {
        dispatch({
          type: 'GPS_SUCCESS',
          coords: bestReading.coords,
          accuracyMetres: bestReading.accuracyMetres,
          lowAccuracy: isLowAccuracyReading(bestReading.accuracyMetres),
          capturedAt: bestReading.capturedAt,
        })
        return
      }
      dispatch({ type: 'GPS_ERROR', errorCode: mapGeolocationError(error) })
    }

    const geoOptions: PositionOptions = {
      enableHighAccuracy: true,
      timeout: GEOLOCATION_TIMEOUT_MS,
      maximumAge: 0,
    }

    if (
      typeof navigator.geolocation.getCurrentPosition === 'function'
    ) {
      navigator.geolocation.getCurrentPosition(
        (pos) => {
          if (epoch !== requestEpochRef.current) return
          const normalized = normalizeCoordinates({
            lat: pos.coords.latitude,
            lng: pos.coords.longitude,
          })
          const rawAcc = pos.coords.accuracy
          const accuracyMetres =
            typeof rawAcc === 'number' && Number.isFinite(rawAcc) && rawAcc >= 0
              ? Math.round(rawAcc * 100) / 100
              : null
          // If reading is already accurate or watchPosition is unavailable, finish immediately.
          if (
            !normalized ||
            (accuracyMetres !== null && accuracyMetres <= TARGET_ACCURACY_METRES) ||
            typeof navigator.geolocation.watchPosition !== 'function' ||
            typeof window === 'undefined'
          ) {
            handlePosition(pos, true)
            return
          }
          // Otherwise run a bounded refinement window (max 2 more readings, <=10s).
          bestReading = {
            coords: normalized,
            accuracyMetres,
            capturedAt: new Date(pos.timestamp || Date.now()).toISOString(),
          }
          readingsCount = 1
          timerRef.current = window.setTimeout(() => {
            if (epoch === requestEpochRef.current) finalizeReading()
          }, MAX_REFINEMENT_DURATION_MS)
          watchIdRef.current = navigator.geolocation.watchPosition(
            (nextPos) => handlePosition(nextPos, false),
            handleError,
            geoOptions,
          )
        },
        handleError,
        geoOptions,
      )
      return
    }

    if (typeof navigator.geolocation.watchPosition === 'function' && typeof window !== 'undefined') {
      timerRef.current = window.setTimeout(() => {
        if (epoch !== requestEpochRef.current) return
        if (bestReading) {
          finalizeReading()
        } else {
          stopActiveAcquisition()
          dispatch({ type: 'GPS_ERROR', errorCode: 'TIMEOUT' })
        }
      }, MAX_REFINEMENT_DURATION_MS)
      watchIdRef.current = navigator.geolocation.watchPosition(
        (pos) => handlePosition(pos, false),
        handleError,
        geoOptions,
      )
      return
    }
  }, [stopActiveAcquisition])

  const selectGeocodedLocation = useCallback((coords: Coordinates, displayAddress: string) => {
    stopActiveAcquisition()
    const normalized = normalizeCoordinates(coords)
    if (!normalized) return
    dispatch({ type: 'SELECT_GEOCODED_LOCATION', coords: normalized, displayAddress })
  }, [stopActiveAcquisition])

  const applyAgentGpsLocation = useCallback(
    (payload: {
      coords: Coordinates
      accuracyMetres: number | null
      capturedAt: string
      displayAddress?: string | null
    }) => {
      stopActiveAcquisition()
      const normalized = normalizeCoordinates(payload.coords)
      if (!normalized) return
      const accuracyMetres =
        payload.accuracyMetres !== null &&
        Number.isFinite(payload.accuracyMetres) &&
        payload.accuracyMetres >= 0
          ? Math.round(payload.accuracyMetres * 100) / 100
          : null
      dispatch({
        type: 'APPLY_AGENT_GPS_LOCATION',
        coords: normalized,
        accuracyMetres,
        lowAccuracy: isLowAccuracyReading(accuracyMetres),
        capturedAt: payload.capturedAt,
        displayAddress: payload.displayAddress ?? null,
      })
    },
    [stopActiveAcquisition],
  )

  const chooseOnMap = useCallback(() => {
    stopActiveAcquisition()
    dispatch({ type: 'CHOOSE_ON_MAP' })
  }, [stopActiveAcquisition])

  const movePin = useCallback((coords: Coordinates) => {
    const normalized = normalizeCoordinates(coords)
    if (!normalized) return
    dispatch({ type: 'MOVE_PIN', coords: normalized })
  }, [])

  const resetPinToGps = useCallback(() => {
    dispatch({ type: 'RESET_PIN_TO_GPS' })
  }, [])

  const confirmPin = useCallback(() => {
    dispatch({ type: 'CONFIRM_PIN' })
  }, [])

  const selectManualFallback = useCallback(() => {
    stopActiveAcquisition()
    dispatch({ type: 'USE_MANUAL_FALLBACK' })
  }, [stopActiveAcquisition])

  const clearLocation = useCallback(() => {
    stopActiveAcquisition()
    dispatch({ type: 'CLEAR_LOCATION' })
  }, [stopActiveAcquisition])

  return {
    state,
    openConsentPrompt,
    cancelConsent,
    confirmConsentAndLocate,
    selectGeocodedLocation,
    applyAgentGpsLocation,
    chooseOnMap,
    movePin,
    resetPinToGps,
    confirmPin,
    selectManualFallback,
    clearLocation,
  }
}
