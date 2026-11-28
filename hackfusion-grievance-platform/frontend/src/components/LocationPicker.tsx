import { forwardRef } from 'react'
import type { UseBrowserGeolocationResult } from '../features/location/useBrowserGeolocation'
import { useLocale } from '../i18n/localeContextState'
import type { CategoryMasterItem } from '../types/citizen'
import { LocationMapPicker } from './LocationMapPicker'

interface LocationPickerProps {
  geolocation: UseBrowserGeolocationResult
  categories?: CategoryMasterItem[]
  validationError?: string | null
  onClearValidation?: () => void
}

export const LocationPicker = forwardRef<HTMLButtonElement, LocationPickerProps>(
  ({ geolocation, categories, validationError, onClearValidation }, confirmButtonRef) => {
    const { t } = useLocale()
    const {
      state,
      openConsentPrompt,
      confirmConsentAndLocate,
      movePin,
      resetPinToGps,
      confirmPin,
      selectManualFallback,
    } = geolocation

    const isMapActive =
      (state.status === 'pin_unconfirmed' || state.status === 'pin_confirmed') &&
      state.pinCoords !== null

    return (
      <fieldset className="rounded-lg border border-slate-200 bg-slate-50/70 p-4">
        <legend className="px-1 text-sm font-medium text-slate-900">
          {t('newGrievance.locationSectionHeading')}
        </legend>

        <p className="mt-1 text-xs leading-relaxed text-slate-600">
          {t('newGrievance.locationSectionIntro')}
        </p>

        {state.status === 'idle' ? (
          <div className="mt-3 flex flex-wrap items-center gap-2.5">
            <button
              type="button"
              onClick={() => {
                onClearValidation?.()
                openConsentPrompt()
              }}
              className="inline-flex items-center gap-1.5 rounded-md border border-blue-700 bg-white px-3.5 py-2 text-xs font-medium text-blue-800 hover:bg-blue-50"
            >
              {t('newGrievance.useCurrentLocation')}
            </button>
            <button
              type="button"
              onClick={() => {
                onClearValidation?.()
                selectManualFallback()
              }}
              className="rounded-md border border-slate-300 bg-white px-3.5 py-2 text-xs font-medium text-slate-700 hover:bg-slate-100"
            >
              {t('newGrievance.continueManualArea')}
            </button>
          </div>
        ) : null}

        {state.status === 'consent_prompt' ? (
          <div
            role="region"
            aria-label={t('newGrievance.consentHeading')}
            className="mt-3 space-y-3 rounded-md border border-blue-200 bg-white p-3.5"
          >
            <p className="text-xs font-semibold text-slate-900">
              {t('newGrievance.consentHeading')}
            </p>
            <p className="text-xs leading-relaxed text-slate-700">
              {t('newGrievance.consentBody')}
            </p>
            <div className="flex flex-wrap items-center gap-2.5">
              <button
                type="button"
                onClick={() => {
                  onClearValidation?.()
                  confirmConsentAndLocate()
                }}
                className="rounded-md bg-blue-700 px-3.5 py-2 text-xs font-medium text-white hover:bg-blue-800"
              >
                {t('newGrievance.allowDetectLocation')}
              </button>
              <button
                type="button"
                onClick={() => {
                  onClearValidation?.()
                  selectManualFallback()
                }}
                className="rounded-md border border-slate-300 bg-white px-3.5 py-2 text-xs font-medium text-slate-700 hover:bg-slate-50"
              >
                {t('newGrievance.cancelUseManual')}
              </button>
            </div>
          </div>
        ) : null}

        {state.status === 'locating' ? (
          <p
            role="status"
            aria-live="polite"
            className="mt-3 rounded-md border border-slate-200 bg-white px-3.5 py-2.5 text-xs font-medium text-slate-700"
          >
            {t('newGrievance.locating')}
          </p>
        ) : null}

        {state.status === 'error' && state.errorCode ? (
          <div
            role="alert"
            className="mt-3 space-y-2.5 rounded-md border border-amber-300 bg-amber-50 p-3.5 text-xs text-amber-950"
          >
            <p>{t(`newGrievance.errors.${state.errorCode}`)}</p>
            <div className="flex flex-wrap items-center gap-2.5">
              <button
                type="button"
                onClick={() => {
                  onClearValidation?.()
                  openConsentPrompt()
                }}
                className="rounded-md border border-amber-400 bg-white px-3 py-1.5 font-medium text-amber-950 hover:bg-amber-100"
              >
                {t('newGrievance.tryAgain')}
              </button>
              <button
                type="button"
                onClick={() => {
                  onClearValidation?.()
                  selectManualFallback()
                }}
                className="rounded-md border border-slate-300 bg-white px-3 py-1.5 font-medium text-slate-800 hover:bg-slate-100"
              >
                {t('newGrievance.continueManualArea')}
              </button>
            </div>
          </div>
        ) : null}

        {state.status === 'manual_fallback' ? (
          <div className="mt-3 flex flex-wrap items-center justify-between gap-2.5 rounded-md border border-slate-200 bg-white px-3.5 py-2.5 text-xs text-slate-700">
            <span>{t('newGrievance.manualFallbackNote')}</span>
            <button
              type="button"
              onClick={() => {
                onClearValidation?.()
                openConsentPrompt()
              }}
              className="font-medium text-blue-700 hover:underline"
            >
              {t('newGrievance.useCurrentLocation')}
            </button>
          </div>
        ) : null}

        {isMapActive && state.pinCoords ? (
          <div className="mt-3 space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <span
                role="status"
                aria-live="polite"
                className={
                  state.status === 'pin_confirmed'
                    ? 'inline-flex items-center rounded-full border border-emerald-300 bg-emerald-50 px-2.5 py-0.5 text-xs font-medium text-emerald-900'
                    : 'inline-flex items-center rounded-full border border-amber-300 bg-amber-50 px-2.5 py-0.5 text-xs font-medium text-amber-950'
                }
              >
                {state.status === 'pin_confirmed'
                  ? t('newGrievance.pinConfirmedBadge')
                  : t('newGrievance.pinUnconfirmedBadge')}
              </span>
              <span translate="no" className="notranslate font-mono text-xs text-slate-700">
                {t('newGrievance.coordinatesLabel')}: {state.pinCoords.lat.toFixed(6)},{' '}
                {state.pinCoords.lng.toFixed(6)}
              </span>
            </div>

            <LocationMapPicker
              pinCoords={state.pinCoords}
              gpsOrigin={state.gpsOrigin}
              accuracyMetres={state.accuracyMetres}
              categories={categories}
              onMovePin={(coords) => {
                onClearValidation?.()
                movePin(coords)
              }}
            />

            <p className="text-xs text-slate-600">{t('newGrievance.mapHelper')}</p>

            <div className="space-y-1 text-xs text-slate-700">
              <p>
                {state.accuracyMetres !== null
                  ? t('newGrievance.accuracyLabel', {
                      metres: Math.round(state.accuracyMetres),
                    })
                  : t('newGrievance.accuracyUnavailable')}
              </p>
              {state.lowAccuracy ? (
                <p
                  role="status"
                  className="rounded border border-amber-300 bg-amber-50 px-2.5 py-1.5 text-amber-950"
                >
                  {t('newGrievance.lowAccuracyWarning')}
                </p>
              ) : null}
              {state.pinAdjusted ? (
                <p className="text-slate-600">{t('newGrievance.pinAdjustedNote')}</p>
              ) : null}
            </div>

            {validationError ? (
              <p
                role="alert"
                className="rounded border border-red-200 bg-red-50 px-2.5 py-1.5 text-xs text-red-900"
              >
                {validationError}
              </p>
            ) : null}

            <div className="flex flex-wrap items-center gap-2.5">
              {state.status !== 'pin_confirmed' ? (
                <button
                  ref={confirmButtonRef}
                  type="button"
                  onClick={() => {
                    onClearValidation?.()
                    confirmPin()
                  }}
                  className="rounded-md bg-emerald-800 px-3.5 py-2 text-xs font-medium text-white hover:bg-emerald-900"
                >
                  {t('newGrievance.confirmLocationButton')}
                </button>
              ) : null}

              {state.pinAdjusted ? (
                <button
                  type="button"
                  onClick={() => {
                    onClearValidation?.()
                    resetPinToGps()
                  }}
                  className="rounded-md border border-slate-300 bg-white px-3 py-2 text-xs font-medium text-slate-800 hover:bg-slate-100"
                >
                  {t('newGrievance.resetToGpsButton')}
                </button>
              ) : null}

              <button
                type="button"
                onClick={() => {
                  onClearValidation?.()
                  openConsentPrompt()
                }}
                className="rounded-md border border-slate-300 bg-white px-3 py-2 text-xs font-medium text-slate-800 hover:bg-slate-100"
              >
                {t('newGrievance.redetectGpsButton')}
              </button>

              <button
                type="button"
                onClick={() => {
                  onClearValidation?.()
                  selectManualFallback()
                }}
                className="rounded-md border border-slate-300 bg-white px-3 py-2 text-xs font-medium text-slate-700 hover:bg-slate-100"
              >
                {t('newGrievance.removePinUseManualButton')}
              </button>
            </div>
          </div>
        ) : null}
      </fieldset>
    )
  },
)

LocationPicker.displayName = 'LocationPicker'
