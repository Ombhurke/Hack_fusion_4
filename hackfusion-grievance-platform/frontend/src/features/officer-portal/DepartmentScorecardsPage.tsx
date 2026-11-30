import React, { useCallback, useEffect, useId, useState } from 'react'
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
import { fetchDepartmentScorecards, LokSunoApiError } from '../../services/loksunoApi'
import type { DepartmentScorecardsResponse, ScorecardFilters } from '../../types/officer'

const INITIAL_FILTERS: ScorecardFilters = {
  department_id: '',
  jurisdiction_id: '',
  category: '',
  date_from: '',
  date_to: '',
}

export const DepartmentScorecardsPageContent: React.FC = () => {
  const { t } = useLocale()
  const baseId = useId()

  const [authSession, setAuthSession] = useState<CitizenAuthSession | null>(null)
  const [authChecking, setAuthChecking] = useState<boolean>(true)
  const [authCallbackError, setAuthCallbackError] = useState<AuthActionError | null>(null)

  const [filters, setFilters] = useState<ScorecardFilters>(INITIAL_FILTERS)
  const [data, setData] = useState<DepartmentScorecardsResponse | null>(null)
  const [isLoading, setIsLoading] = useState<boolean>(false)
  const [accessDenied, setAccessDenied] = useState<boolean>(false)
  const [loadError, setLoadError] = useState<string | null>(null)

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
        setData(null)
        setAccessDenied(false)
        setLoadError(null)
      }
    })

    return () => {
      active = false
      unsubscribe()
    }
  }, [])

  const loadScorecards = useCallback(async () => {
    setIsLoading(true)
    setLoadError(null)
    setAccessDenied(false)
    try {
      const res = await fetchDepartmentScorecards(filters)
      setData(res)
    } catch (err) {
      if (err instanceof LokSunoApiError && err.status === 403) {
        setAccessDenied(true)
        setData(null)
      } else if (err instanceof LokSunoApiError && err.message) {
        setLoadError(err.message)
      } else {
        setLoadError(t('officerScorecards.loadError'))
      }
    } finally {
      setIsLoading(false)
    }
  }, [filters, t])

  useEffect(() => {
    if (!authSession?.isAuthenticated) return
    const timer = window.setTimeout(() => {
      void loadScorecards()
    }, 0)
    return () => window.clearTimeout(timer)
  }, [authSession?.isAuthenticated, authSession?.userId, loadScorecards])

  if (authChecking) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-slate-50 px-4">
        <p role="status" className="text-sm text-slate-600">
          {t('officerScorecards.loading')}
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

  const uniqueDepartments = Array.from(
    new Map(
      (data?.filter_options.departments ?? []).map((dept) => [dept.department_id, dept]),
    ).values(),
  )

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
              <p className="text-xs text-slate-500">{t('officerScorecards.portalSubtitle')}</p>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <div
              role="navigation"
              aria-label={t('officerScorecards.portalSubtitle')}
              className="flex items-center rounded-md border border-slate-200 bg-slate-100 p-0.5"
            >
              <a
                href="/officer"
                className="rounded px-2.5 py-1 text-xs font-medium text-slate-600 hover:text-slate-900"
              >
                {t('officerPriority.workQueueTab')}
              </a>
              <a
                href="/officer/performance"
                className="rounded px-2.5 py-1 text-xs font-medium text-slate-600 hover:text-slate-900"
              >
                {t('officerPerformance.navTab')}
              </a>
              <a
                href="/officer/pivot"
                className="rounded px-2.5 py-1 text-xs font-medium text-slate-600 hover:text-slate-900"
              >
                {t('officerPivot.navTab')}
              </a>
              <a
                href="/officer/trends"
                className="rounded px-2.5 py-1 text-xs font-medium text-slate-600 hover:text-slate-900"
              >
                {t('officerTrends.navTab')}
              </a>
              <span
                aria-current="page"
                className="rounded bg-white px-2.5 py-1 text-xs font-medium text-slate-900 shadow-2xs"
              >
                {t('officerScorecards.navTab')}
              </span>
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
              <h1 className="text-lg font-semibold text-slate-900">
                {t('officerScorecards.heading')}
              </h1>
              <p className="mt-1 text-xs text-slate-600">{t('officerScorecards.subheading')}</p>
              <p className="mt-2 text-xs text-slate-500">
                {t('officerScorecards.noCompositeNote')}
              </p>
            </section>

            {/* Filters */}
            <section
              aria-label={t('officerScorecards.filtersHeading')}
              className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs"
            >
              <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
                <div>
                  <label
                    htmlFor={`${baseId}-dept`}
                    className="block text-xs font-medium text-slate-700"
                  >
                    {t('officerQueue.departmentLabel')}
                  </label>
                  <select
                    id={`${baseId}-dept`}
                    value={filters.department_id ?? ''}
                    onChange={(e) => setFilters((p) => ({ ...p, department_id: e.target.value }))}
                    className="mt-1 block w-full rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-sm text-slate-900"
                  >
                    <option value="">{t('officerQueue.allDepartments')}</option>
                    {uniqueDepartments.map((d) => (
                      <option key={d.department_id} value={d.department_id}>
                        {d.department_name}
                      </option>
                    ))}
                  </select>
                </div>
                <div>
                  <label
                    htmlFor={`${baseId}-from`}
                    className="block text-xs font-medium text-slate-700"
                  >
                    {t('officerQueue.dateFromLabel')}
                  </label>
                  <input
                    id={`${baseId}-from`}
                    type="date"
                    value={filters.date_from ?? ''}
                    onChange={(e) => setFilters((p) => ({ ...p, date_from: e.target.value }))}
                    className="mt-1 block w-full rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-sm text-slate-900"
                  />
                </div>
                <div>
                  <label
                    htmlFor={`${baseId}-to`}
                    className="block text-xs font-medium text-slate-700"
                  >
                    {t('officerQueue.dateToLabel')}
                  </label>
                  <input
                    id={`${baseId}-to`}
                    type="date"
                    value={filters.date_to ?? ''}
                    onChange={(e) => setFilters((p) => ({ ...p, date_to: e.target.value }))}
                    className="mt-1 block w-full rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-sm text-slate-900"
                  />
                </div>
                <div className="flex items-end">
                  <button
                    type="button"
                    onClick={() => setFilters(INITIAL_FILTERS)}
                    className="w-full rounded-md border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
                  >
                    {t('officerQueue.resetFilters')}
                  </button>
                </div>
              </div>
            </section>

            {loadError ? (
              <section
                role="alert"
                className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-red-200 bg-red-50 p-4 text-sm text-red-800"
              >
                <span>{loadError}</span>
                <button
                  type="button"
                  onClick={() => void loadScorecards()}
                  className="rounded-md border border-red-300 bg-white px-3 py-1 text-xs font-medium text-red-800"
                >
                  {t('officerPerformance.retry')}
                </button>
              </section>
            ) : null}

            {isLoading && !data ? (
              <p role="status" className="text-sm text-slate-600">
                {t('officerScorecards.loading')}
              </p>
            ) : data ? (
              data.is_empty ? (
                <section className="rounded-xl border border-slate-200 bg-white p-8 text-center shadow-xs">
                  <h2 className="text-base font-semibold text-slate-900">
                    {t('officerScorecards.emptyHeading')}
                  </h2>
                  <p className="mt-1 text-sm text-slate-600">{t('officerScorecards.emptyBody')}</p>
                </section>
              ) : (
                <div className="space-y-6">
                  {data.scorecards.map((card) => (
                    <section
                      key={card.department_id}
                      aria-label={card.department_name}
                      className="rounded-xl border border-slate-200 bg-white p-6 shadow-xs"
                    >
                      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-200 pb-3">
                        <div>
                          <h2 className="text-base font-semibold text-slate-900">
                            {card.department_name}
                          </h2>
                          <p className="text-xs text-slate-500">
                            {card.department_code} ·{' '}
                            {card.reporting_period_from || card.reporting_period_to
                              ? `${card.reporting_period_from ?? '…'} – ${card.reporting_period_to ?? '…'}`
                              : t('officerScorecards.allTimePeriod')}
                          </p>
                        </div>
                        <span className="rounded-full border border-emerald-200 bg-emerald-50 px-2.5 py-0.5 text-xs font-medium text-emerald-800">
                          {card.data_provenance}
                        </span>
                      </div>

                      <div className="mt-4 grid grid-cols-1 gap-3 md:grid-cols-2">
                        {card.metrics.map((m) => (
                          <div
                            key={m.metric_id}
                            className="rounded-lg border border-slate-200 bg-slate-50 p-4 text-xs"
                          >
                            <div className="flex items-start justify-between gap-2">
                              <span className="font-semibold text-slate-900">{m.label}</span>
                              {m.availability === 'unavailable' ? (
                                <span className="rounded border border-amber-300 bg-amber-50 px-2 py-0.5 text-[11px] font-medium text-amber-900">
                                  {t('officerPerformance.unavailableBadge')}
                                </span>
                              ) : (
                                <span className="text-base font-semibold tabular-nums text-slate-900">
                                  {m.value}
                                  {m.unit}
                                </span>
                              )}
                            </div>
                            <p className="mt-1 text-slate-700">{m.definition}</p>
                            <p className="mt-1 text-[11px] text-slate-500">
                              {t('officerScorecards.numeratorLabel')}: {m.numerator} ·{' '}
                              {t('officerScorecards.denominatorLabel')}: {m.denominator}
                            </p>
                            {m.unavailable_reason ? (
                              <p className="mt-1 text-[11px] text-amber-900">
                                {m.unavailable_reason}
                              </p>
                            ) : null}
                          </div>
                        ))}
                      </div>
                    </section>
                  ))}
                </div>
              )
            ) : null}
          </>
        )}
      </main>
    </div>
  )
}

export const DepartmentScorecardsPage: React.FC = () => (
  <AccessibilityProvider>
    <LocaleProvider>
      <DepartmentScorecardsPageContent />
    </LocaleProvider>
  </AccessibilityProvider>
)

export default DepartmentScorecardsPage
