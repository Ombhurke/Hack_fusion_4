import React, { useCallback, useEffect, useState } from 'react'
import { AccessibilityProvider } from '../../accessibility/AccessibilityContext'
import { AccessibilityDialog } from '../../components/AccessibilityDialog'
import { CitizenAuthPanel } from '../../components/CitizenAuthPanel'
import { LanguageSelector } from '../../components/LanguageSelector'
import { LocaleProvider } from '../../i18n/LocaleContext'
import { useLocale } from '../../i18n/localeContextState'
import {
  processAuthCallbackAndRestoreSession,
  signOutCitizenSession,
  subscribeCitizenAuthState,
  type AuthActionError,
  type CitizenAuthSession,
} from '../../services/authService'
import {
  fetchOfficerPivotDrilldown,
  fetchOfficerPivotReport,
  LokSunoApiError,
} from '../../services/loksunoApi'
import type {
  PivotCell,
  PivotDrilldownResponse,
  PivotFilters,
  PivotReportResponse,
} from '../../types/officer'
import { PivotBuilderControls } from './PivotBuilderControls'
import { PivotDrilldownPanel } from './PivotDrilldownPanel'
import { PivotMatrixTable } from './PivotMatrixTable'

const INITIAL_FILTERS: PivotFilters = {
  row_dimension: 'department',
  col_dimension: 'priority',
  measure: 'total_intake',
  aggregation: 'count',
  data_source: 'LIVE_OPERATIONAL',
  department_id: '',
  jurisdiction_id: '',
  category: '',
  priority: '',
  status: '',
  date_from: '',
  date_to: '',
}

export const OfficerPivotReportPageContent: React.FC = () => {
  const { t } = useLocale()

  const [authSession, setAuthSession] = useState<CitizenAuthSession | null>(null)
  const [authChecking, setAuthChecking] = useState<boolean>(true)
  const [authCallbackError, setAuthCallbackError] = useState<AuthActionError | null>(null)

  const [filters, setFilters] = useState<PivotFilters>(INITIAL_FILTERS)
  const [report, setReport] = useState<PivotReportResponse | null>(null)
  const [isLoading, setIsLoading] = useState<boolean>(false)
  const [accessDenied, setAccessDenied] = useState<boolean>(false)
  const [loadError, setLoadError] = useState<string | null>(null)

  const [activeDrill, setActiveDrill] = useState<{
    cell: PivotCell
    rowLabel: string
    colLabel: string
  } | null>(null)
  const [drillData, setDrillData] = useState<PivotDrilldownResponse | null>(null)
  const [drillLoading, setDrillLoading] = useState<boolean>(false)
  const [drillError, setDrillError] = useState<string | null>(null)

  useEffect(() => {
    let active = true
    void processAuthCallbackAndRestoreSession().then((res) => {
      if (!active) return
      setAuthSession(res.session)
      if (res.callbackOutcome === 'error' && res.error) {
        setAuthCallbackError(res.error)
      }
      setAuthChecking(false)
    })

    const unsubscribe = subscribeCitizenAuthState((nextSession) => {
      if (!active) return
      setAuthSession(nextSession)
      if (!nextSession) {
        setReport(null)
        setActiveDrill(null)
        setDrillData(null)
        setAccessDenied(false)
        setLoadError(null)
      }
    })

    return () => {
      active = false
      unsubscribe()
    }
  }, [])

  const loadPivot = useCallback(async () => {
    setIsLoading(true)
    setLoadError(null)
    setAccessDenied(false)
    try {
      const res = await fetchOfficerPivotReport(filters)
      setReport(res)
    } catch (err) {
      if (err instanceof LokSunoApiError && err.status === 403) {
        setAccessDenied(true)
        setReport(null)
      } else if (err instanceof LokSunoApiError && err.message) {
        setLoadError(err.message)
      } else {
        setLoadError(t('officerPivot.loadError'))
      }
    } finally {
      setIsLoading(false)
    }
  }, [filters, t])

  useEffect(() => {
    if (!authSession?.isAuthenticated) return
    const timer = window.setTimeout(() => {
      void loadPivot()
    }, 0)
    return () => window.clearTimeout(timer)
  }, [authSession?.isAuthenticated, authSession?.userId, loadPivot])

  const handleChangeFilter = <K extends keyof PivotFilters>(key: K, value: PivotFilters[K]) => {
    setActiveDrill(null)
    setDrillData(null)
    setDrillError(null)
    setFilters((prev) => ({ ...prev, [key]: value }))
  }

  const handleReset = () => {
    setActiveDrill(null)
    setDrillData(null)
    setDrillError(null)
    setFilters(INITIAL_FILTERS)
  }

  const loadDrilldownPage = async (
    cell: PivotCell,
    rowLabel: string,
    colLabel: string,
    offset: number,
  ) => {
    if (!report) return
    setActiveDrill({ cell, rowLabel, colLabel })
    setDrillLoading(true)
    setDrillError(null)
    try {
      const res = await fetchOfficerPivotDrilldown({
        row_dimension: report.row_dimension,
        row_key: cell.row_key,
        col_dimension: report.col_dimension,
        col_key: cell.col_key,
        measure: report.measure,
        filters,
        limit: 20,
        offset,
      })
      setDrillData(res)
    } catch (err) {
      if (err instanceof LokSunoApiError && err.message) {
        setDrillError(err.message)
      } else {
        setDrillError(t('officerPivot.drilldownError'))
      }
    } finally {
      setDrillLoading(false)
    }
  }

  if (authChecking) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-slate-50 px-4">
        <p role="status" className="text-sm text-slate-600">
          {t('officerPivot.loading')}
        </p>
      </div>
    )
  }

  if (!authSession?.isAuthenticated) {
    return (
      <div className="min-h-screen bg-slate-50">
        <div className="mx-auto max-w-md px-4 pt-6 text-center text-xs text-slate-600">
          {t('officerQueue.authNotice')}
        </div>
        <CitizenAuthPanel
          isVerifyingCallback={false}
          callbackError={authCallbackError}
          onClearAuthFeedback={() => setAuthCallbackError(null)}
        />
      </div>
    )
  }

  return (
    <div className="min-h-screen bg-slate-50 text-slate-900">
      <header className="border-b border-slate-200 bg-white">
        <div className="mx-auto flex max-w-6xl flex-wrap items-center justify-between gap-4 px-4 py-4 sm:px-6">
          <div className="flex items-center gap-3">
            <span className="inline-flex h-8 w-8 items-center justify-center rounded-md bg-slate-900 text-xs font-semibold text-white">
              LS
            </span>
            <div>
              <p className="text-sm font-semibold text-slate-900">{t('brand.name')}</p>
              <p className="text-xs text-slate-500">{t('officerPivot.portalSubtitle')}</p>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <div
              role="navigation"
              aria-label={t('officerPivot.portalSubtitle')}
              className="flex items-center rounded-md border border-slate-200 bg-slate-100 p-0.5"
            >
              <a
                href="/officer"
                className="rounded px-2.5 py-1 text-xs font-medium text-slate-600 hover:text-slate-900"
              >
                {t('officerPriority.workQueueTab')}
              </a>
              <a
                href="/officer/workload"
                className="rounded px-2.5 py-1 text-xs font-medium text-slate-600 hover:text-slate-900"
              >
                {t('officerWorkload.navTab')}
              </a>
              <a
                href="/officer/performance"
                className="rounded px-2.5 py-1 text-xs font-medium text-slate-600 hover:text-slate-900"
              >
                {t('officerPerformance.navTab')}
              </a>
              <a
                href="/officer/calendar"
                className="rounded px-2.5 py-1 text-xs font-medium text-slate-600 hover:text-slate-900"
              >
                {t('officerCalendar.navTab')}
              </a>
              <span
                aria-current="page"
                className="rounded bg-white px-2.5 py-1 text-xs font-medium text-slate-900 shadow-2xs"
              >
                {t('officerPivot.navTab')}
              </span>
              <a
                href="/officer/trends"
                className="rounded px-2.5 py-1 text-xs font-medium text-slate-600 hover:text-slate-900"
              >
                {t('officerTrends.navTab')}
              </a>
              <a
                href="/officer/scorecards"
                className="rounded px-2.5 py-1 text-xs font-medium text-slate-600 hover:text-slate-900"
              >
                {t('officerScorecards.navTab')}
              </a>
            </div>
            <LanguageSelector compact />
            <AccessibilityDialog />
            <button
              type="button"
              onClick={() => void signOutCitizenSession()}
              className="rounded-md border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
            >
              {t('nav.signOut')}
            </button>
          </div>
        </div>
      </header>

      <main className="mx-auto max-w-6xl space-y-6 px-4 py-6 sm:px-6">
        {accessDenied ? (
          <section
            role="alert"
            className="rounded-xl border border-red-200 bg-red-50 p-6 shadow-xs"
          >
            <h1 className="text-base font-semibold text-red-900">
              {t('officerQueue.accessDeniedHeading')}
            </h1>
            <p className="mt-1.5 text-sm text-red-800">{t('officerQueue.accessDeniedBody')}</p>
          </section>
        ) : (
          <>
            <section className="rounded-xl border border-slate-200 bg-white p-6 shadow-xs">
              <h1 className="text-lg font-semibold text-slate-900">{t('officerPivot.heading')}</h1>
              <p className="mt-1 text-xs text-slate-600">{t('officerPivot.subheading')}</p>
            </section>

            <PivotBuilderControls
              filters={filters}
              filterOptions={report?.filter_options}
              validMeasureAggregations={report?.valid_measure_aggregations ?? {}}
              onChangeFilter={handleChangeFilter}
              onReset={handleReset}
            />

            {loadError ? (
              <section
                role="alert"
                className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-red-200 bg-red-50 p-4 text-sm text-red-800"
              >
                <span>{loadError}</span>
                <button
                  type="button"
                  onClick={() => void loadPivot()}
                  className="rounded-md border border-red-300 bg-white px-3 py-1 text-xs font-medium text-red-800"
                >
                  {t('officerPerformance.retry')}
                </button>
              </section>
            ) : null}

            {isLoading && !report ? (
              <p role="status" className="text-sm text-slate-600">
                {t('officerPivot.loading')}
              </p>
            ) : report ? (
              !report.measure_available ? (
                <section
                  role="status"
                  className="rounded-xl border border-amber-200 bg-amber-50 p-5 text-xs text-amber-950"
                >
                  {report.unavailable_reason}
                </section>
              ) : report.is_empty ? (
                <section className="rounded-xl border border-slate-200 bg-white p-8 text-center shadow-xs">
                  <h2 className="text-base font-semibold text-slate-900">
                    {t('officerPivot.emptyHeading')}
                  </h2>
                  <p className="mt-1 text-sm text-slate-600">{t('officerPivot.emptyBody')}</p>
                </section>
              ) : (
                <PivotMatrixTable
                  report={report}
                  onDrilldownCell={(cell, rLbl, cLbl) => void loadDrilldownPage(cell, rLbl, cLbl, 0)}
                />
              )
            ) : null}

            {activeDrill ? (
              <PivotDrilldownPanel
                rowLabel={activeDrill.rowLabel}
                colLabel={activeDrill.colLabel}
                data={drillData}
                isLoading={drillLoading}
                errorMessage={drillError}
                onClose={() => {
                  setActiveDrill(null)
                  setDrillData(null)
                }}
                onPageChange={(nextOffset) =>
                  void loadDrilldownPage(
                    activeDrill.cell,
                    activeDrill.rowLabel,
                    activeDrill.colLabel,
                    nextOffset,
                  )
                }
              />
            ) : null}
          </>
        )}
      </main>
    </div>
  )
}

export const OfficerPivotReportPage: React.FC = () => (
  <AccessibilityProvider>
    <LocaleProvider>
      <OfficerPivotReportPageContent />
    </LocaleProvider>
  </AccessibilityProvider>
)

export default OfficerPivotReportPage
