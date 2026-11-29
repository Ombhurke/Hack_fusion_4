import React, { useState } from 'react'
import { LocationMapPicker } from '../../components/LocationMapPicker'
import { StatusPill } from '../../components/StatusPill'
import { resolveCategoryLabel } from '../../i18n/controlledCatalog'
import { translateCanonicalStatus } from '../../i18n/i18n'
import { useLocale } from '../../i18n/localeContextState'
import { fetchCitizenGrievancesByRadius, LokSunoApiError } from '../../services/loksunoApi'
import {
  type CategoryMasterItem,
  RADIUS_SEARCH_PRESETS,
  type RadiusPresetMetres,
  type RadiusSearchResponse,
} from '../../types/citizen'
import type { Coordinates } from './location-types'
import { DEFAULT_MAP_VIEWPORT } from './map-config'
import {
  DEFAULT_RADIUS_METRES,
  formatDistanceValue,
  formatRadiusPresetLabel,
  isValidSearchCenter,
} from './radius-search-utils'
import { useBrowserGeolocation } from './useBrowserGeolocation'

interface RadiusSearchPanelProps {
  categories: CategoryMasterItem[]
  onOpenDetail: (refOrId: string) => void
}

const RADIUS_PAGE_SIZE = 10

export const RadiusSearchPanel: React.FC<RadiusSearchPanelProps> = ({
  categories,
  onOpenDetail,
}) => {
  const { t, tDynamic, nativeLanguage, formatDate } = useLocale()
  const geolocation = useBrowserGeolocation()
  const [centerOverride, setCenterOverride] = useState<Coordinates | null>(null)
  const [radiusMetres, setRadiusMetres] = useState<RadiusPresetMetres>(DEFAULT_RADIUS_METRES)
  const [isSearching, setIsSearching] = useState(false)
  const [searchError, setSearchError] = useState<string | null>(null)
  const [resultData, setResultData] = useState<RadiusSearchResponse | null>(null)

  const searchCenter: Coordinates =
    centerOverride ?? geolocation.state.pinCoords ?? DEFAULT_MAP_VIEWPORT.fallbackCenter

  const unitLabels = {
    metresUnit: t('myGrievances.radiusSearch.metresUnit'),
    kmUnit: t('myGrievances.radiusSearch.kmUnit'),
  }
  const activeRadiusLabel = formatRadiusPresetLabel(radiusMetres, unitLabels)

  const executeSearch = async (targetPage: number, nextRadius = radiusMetres) => {
    if (!isValidSearchCenter(searchCenter)) {
      setSearchError(t('myGrievances.radiusSearch.invalidCenterError'))
      return
    }
    setIsSearching(true)
    setSearchError(null)
    try {
      const response = await fetchCitizenGrievancesByRadius({
        latitude: searchCenter.lat,
        longitude: searchCenter.lng,
        radiusMetres: nextRadius,
        page: targetPage,
        pageSize: RADIUS_PAGE_SIZE,
      })
      setResultData(response)
    } catch (err) {
      setSearchError(
        err instanceof LokSunoApiError
          ? err.message
          : t('myGrievances.radiusSearch.errorMessage'),
      )
    } finally {
      setIsSearching(false)
    }
  }

  const handleReset = () => {
    setCenterOverride(null)
    geolocation.selectManualFallback()
    setRadiusMetres(DEFAULT_RADIUS_METRES)
    setResultData(null)
    setSearchError(null)
  }

  const totalPages = resultData ? Math.max(1, Math.ceil(resultData.total_count / resultData.page_size)) : 1

  return (
    <section
      aria-label={t('myGrievances.radiusSearch.heading')}
      className="space-y-4 rounded-xl border border-slate-200 bg-white p-5 shadow-xs"
    >
      <div className="space-y-1">
        <h2 className="text-base font-semibold text-slate-900">
          {t('myGrievances.radiusSearch.heading')}
        </h2>
        <p className="text-xs leading-relaxed text-slate-600">
          {t('myGrievances.radiusSearch.subtitle')}
        </p>
      </div>

      <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-slate-200 bg-slate-50 px-3.5 py-2.5 text-xs">
        <div className="space-y-0.5">
          <span translate="no" className="notranslate block font-mono font-medium text-slate-800">
            {t('myGrievances.radiusSearch.centerLabel', {
              lat: searchCenter.lat.toFixed(6),
              lng: searchCenter.lng.toFixed(6),
            })}
          </span>
          <span className="block text-slate-600">
            {t('myGrievances.radiusSearch.centerHint')}
          </span>
        </div>

        <button
          type="button"
          onClick={() => {
            setCenterOverride(null)
            geolocation.openConsentPrompt()
          }}
          className="rounded-md border border-blue-700 bg-white px-3 py-1.5 font-medium text-blue-800 hover:bg-blue-50"
        >
          {t('myGrievances.radiusSearch.useMyLocation')}
        </button>
      </div>

      {geolocation.state.status === 'consent_prompt' ? (
        <div
          role="region"
          aria-label={t('newGrievance.consentHeading')}
          className="space-y-2.5 rounded-md border border-blue-200 bg-blue-50/50 p-3.5 text-xs"
        >
          <p className="font-semibold text-slate-900">{t('newGrievance.consentHeading')}</p>
          <p className="leading-relaxed text-slate-700">{t('newGrievance.consentBody')}</p>
          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              onClick={() => {
                setCenterOverride(null)
                geolocation.confirmConsentAndLocate()
              }}
              className="rounded-md bg-blue-700 px-3.5 py-1.5 font-medium text-white hover:bg-blue-800"
            >
              {t('newGrievance.allowDetectLocation')}
            </button>
            <button
              type="button"
              onClick={() => geolocation.selectManualFallback()}
              className="rounded-md border border-slate-300 bg-white px-3.5 py-1.5 font-medium text-slate-700 hover:bg-slate-50"
            >
              {t('newGrievance.cancelUseManual')}
            </button>
          </div>
        </div>
      ) : null}

      {geolocation.state.status === 'locating' ? (
        <p
          role="status"
          aria-live="polite"
          className="rounded-md border border-slate-200 bg-slate-50 px-3.5 py-2 text-xs text-slate-700"
        >
          {t('newGrievance.locating')}
        </p>
      ) : null}

      {geolocation.state.status === 'error' && geolocation.state.errorCode ? (
        <div
          role="alert"
          className="rounded-md border border-amber-300 bg-amber-50 px-3.5 py-2.5 text-xs text-amber-950"
        >
          {t(`newGrievance.errors.${geolocation.state.errorCode}`)}
        </div>
      ) : null}

      <div className="flex flex-wrap items-center justify-between gap-3">
        <div
          role="group"
          aria-label={t('myGrievances.radiusSearch.radiusGroupLabel')}
          className="flex flex-wrap items-center gap-1.5"
        >
          <span className="mr-1 text-xs font-medium text-slate-700">
            {t('myGrievances.radiusSearch.radiusGroupLabel')}
          </span>
          {RADIUS_SEARCH_PRESETS.map((preset) => {
            const active = radiusMetres === preset
            return (
              <button
                key={preset}
                type="button"
                aria-pressed={active}
                onClick={() => setRadiusMetres(preset)}
                className={`rounded-md border px-2.5 py-1 text-xs font-medium transition-colors ${
                  active
                    ? 'border-blue-700 bg-blue-700 text-white'
                    : 'border-slate-300 bg-white text-slate-700 hover:bg-slate-50'
                }`}
              >
                {formatRadiusPresetLabel(preset, unitLabels)}
              </button>
            )
          })}
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            disabled={isSearching}
            aria-busy={isSearching}
            onClick={() => void executeSearch(1)}
            className="rounded-md bg-blue-700 px-3.5 py-1.5 text-xs font-medium text-white hover:bg-blue-800 disabled:opacity-50"
          >
            {isSearching
              ? t('myGrievances.radiusSearch.searchingButton')
              : t('myGrievances.radiusSearch.searchButton')}
          </button>
          <button
            type="button"
            onClick={handleReset}
            className="rounded-md border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
          >
            {t('myGrievances.radiusSearch.clearResetButton')}
          </button>
        </div>
      </div>

      <LocationMapPicker
        pinCoords={searchCenter}
        gpsOrigin={geolocation.state.gpsOrigin}
        accuracyMetres={geolocation.state.accuracyMetres}
        categories={categories}
        searchRadiusMetres={radiusMetres}
        radiusResultItems={resultData?.items ?? []}
        onOpenGrievanceDetail={onOpenDetail}
        onMovePin={(next) => {
          setCenterOverride(next)
          setSearchError(null)
        }}
      />

      {searchError ? (
        <div
          role="alert"
          className="rounded-md border border-red-200 bg-red-50 px-4 py-2.5 text-xs text-red-900"
        >
          {searchError}
        </div>
      ) : null}

      {isSearching ? (
        <p
          role="status"
          aria-live="polite"
          className="rounded-lg border border-slate-200 bg-slate-50 px-4 py-4 text-xs text-slate-700"
        >
          {t('myGrievances.radiusSearch.loading', { radius: activeRadiusLabel })}
        </p>
      ) : null}

      {!isSearching && resultData ? (
        <div className="space-y-3 rounded-lg border border-slate-200 bg-slate-50/60 p-4">
          <p role="status" aria-live="polite" className="text-xs font-semibold text-slate-800">
            {t('myGrievances.radiusSearch.resultsSummary', {
              count: resultData.total_count,
              radius: formatRadiusPresetLabel(
                resultData.radius_metres as RadiusPresetMetres,
                unitLabels,
              ),
            })}
          </p>

          {resultData.items.length === 0 ? (
            <div className="rounded-lg border border-slate-200 bg-white px-4 py-6 text-center">
              <p className="text-sm font-medium text-slate-900">
                {t('myGrievances.radiusSearch.emptyTitle', {
                  radius: formatRadiusPresetLabel(
                    resultData.radius_metres as RadiusPresetMetres,
                    unitLabels,
                  ),
                })}
              </p>
              <p className="mt-1 text-xs text-slate-600">
                {t('myGrievances.radiusSearch.emptyDescription')}
              </p>
            </div>
          ) : (
            <>
              <ul className="divide-y divide-slate-200 rounded-lg border border-slate-200 bg-white">
                {resultData.items.map((item) => {
                  const categoryLabel = resolveCategoryLabel(
                    item.category_id,
                    item.category_name,
                    nativeLanguage,
                  )
                  const distanceText = formatDistanceValue(item.distance_metres, unitLabels)
                  return (
                    <li
                      key={item.id}
                      className="flex flex-wrap items-center justify-between gap-3 px-4 py-3"
                    >
                      <div className="min-w-0 space-y-1">
                        <div className="flex flex-wrap items-center gap-2">
                          <span
                            translate="no"
                            className="notranslate font-mono text-xs font-medium text-slate-700"
                          >
                            {item.tracking_ref}
                          </span>
                          <StatusPill
                            canonicalStatus={item.canonical_status}
                            label={translateCanonicalStatus(
                              tDynamic,
                              item.canonical_status,
                              item.status_label,
                            )}
                          />
                          <span className="rounded border border-blue-200 bg-blue-50 px-2 py-0.5 text-[11px] font-medium text-blue-900">
                            {t('myGrievances.radiusSearch.distanceAway', {
                              distance: distanceText,
                            })}
                          </span>
                        </div>
                        <p
                          translate="no"
                          className="notranslate text-sm font-medium text-slate-900"
                        >
                          {item.title}
                        </p>
                        <p className="text-xs text-slate-600">
                          <span translate="no" className="notranslate">
                            {categoryLabel}
                          </span>{' '}
                          · {t('myGrievances.submittedOn', { date: formatDate(item.created_at) })}
                        </p>
                      </div>

                      <button
                        type="button"
                        onClick={() => onOpenDetail(item.tracking_ref)}
                        className="rounded-md border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-800 hover:bg-slate-50"
                      >
                        {t('myGrievances.openDetails')}
                      </button>
                    </li>
                  )
                })}
              </ul>

              {resultData.total_count > resultData.page_size ? (
                <div className="flex flex-wrap items-center justify-between gap-2 pt-1 text-xs">
                  <button
                    type="button"
                    disabled={resultData.page <= 1}
                    onClick={() => void executeSearch(resultData.page - 1)}
                    className="rounded-md border border-slate-300 bg-white px-3 py-1 font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-40"
                  >
                    {t('myGrievances.radiusSearch.previousPage')}
                  </button>
                  <span className="text-slate-600">
                    {t('myGrievances.radiusSearch.pageStatus', {
                      page: resultData.page,
                      totalPages,
                    })}
                  </span>
                  <button
                    type="button"
                    disabled={!resultData.has_more}
                    onClick={() => void executeSearch(resultData.page + 1)}
                    className="rounded-md border border-slate-300 bg-white px-3 py-1 font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-40"
                  >
                    {t('myGrievances.radiusSearch.nextPage')}
                  </button>
                </div>
              ) : null}
            </>
          )}
        </div>
      ) : null}
    </section>
  )
}
