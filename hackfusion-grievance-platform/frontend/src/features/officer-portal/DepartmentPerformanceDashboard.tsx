import React, { useCallback, useEffect, useId, useMemo, useState } from 'react'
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
import { fetchDepartmentPerformance, LokSunoApiError } from '../../services/loksunoApi'
import type {
  DepartmentPerformanceFilters,
  DepartmentPerformanceMetrics,
  DepartmentPerformanceResponse,
  PerformanceMetricId,
  PerformanceSortOption,
} from '../../types/officer'

/**
 * Adapted from Claude-Office StatusStrip.tsx `formatSpan` to format
 * elapsed resolution duration in hours/days with clean civic precision.
 */
function formatDurationHours(hours: number | null | undefined, unavailableText: string): string {
  if (hours === null || hours === undefined || Number.isNaN(hours)) {
    return unavailableText
  }
  if (hours < 1) {
    return `${Math.round(hours * 60)} min`
  }
  if (hours < 48) {
    return `${hours.toFixed(1)} h`
  }
  const days = Math.floor(hours / 24)
  const remHours = Math.round(hours % 24)
  return remHours > 0 ? `${days} d ${remHours} h` : `${days} d`
}

function buildDrillInUrl(
  departmentId: string,
  filters: {
    category: string
    jurisdiction_id: string
    date_from: string
    date_to: string
  },
): string {
  const qs = new URLSearchParams()
  qs.set('department_id', departmentId)
  if (filters.category) qs.set('category', filters.category)
  if (filters.jurisdiction_id) qs.set('jurisdiction_id', filters.jurisdiction_id)
  if (filters.date_from) qs.set('date_from', filters.date_from)
  if (filters.date_to) qs.set('date_to', filters.date_to)
  return `/officer?${qs.toString()}`
}

interface FilterFormState {
  department_id: string
  category: string
  jurisdiction_id: string
  date_from: string
  date_to: string
}

const INITIAL_FORM: FilterFormState = {
  department_id: '',
  category: '',
  jurisdiction_id: '',
  date_from: '',
  date_to: '',
}

const COMPARISON_METRIC_OPTIONS: PerformanceMetricId[] = [
  'total_intake',
  'active_backlog',
  'unassigned_backlog',
  'resolved_or_closed_count',
  'resolution_rate_pct',
  'median_resolution_hours',
  'avg_resolution_hours',
  'p90_resolution_hours',
  'sla_compliance_rate_pct',
]

export const DepartmentPerformanceDashboardContent: React.FC = () => {
  const { t } = useLocale()
  const baseId = useId()

  const [authSession, setAuthSession] = useState<CitizenAuthSession | null>(null)
  const [authChecking, setAuthChecking] = useState<boolean>(true)
  const [authCallbackError, setAuthCallbackError] = useState<AuthActionError | null>(null)

  const [formFilters, setFormFilters] = useState<FilterFormState>(INITIAL_FORM)
  const [selectedMetric, setSelectedMetric] = useState<PerformanceMetricId>('resolution_rate_pct')
  const [sortBy, setSortBy] = useState<PerformanceSortOption>('department_name')

  const [data, setData] = useState<DepartmentPerformanceResponse | null>(null)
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

  const loadPerformance = useCallback(async () => {
    setIsLoading(true)
    setLoadError(null)
    setAccessDenied(false)
    try {
      const apiFilters: DepartmentPerformanceFilters = {
        date_from: formFilters.date_from || undefined,
        date_to: formFilters.date_to || undefined,
        department_ids: formFilters.department_id ? [formFilters.department_id] : undefined,
        category: formFilters.category || undefined,
        jurisdiction_id: formFilters.jurisdiction_id || undefined,
      }
      const response = await fetchDepartmentPerformance(apiFilters)
      setData(response)
    } catch (err) {
      if (err instanceof LokSunoApiError && err.status === 403) {
        setAccessDenied(true)
        setData(null)
      } else if (err instanceof LokSunoApiError && err.message) {
        setLoadError(err.message)
      } else {
        setLoadError(t('officerPerformance.loadError'))
      }
    } finally {
      setIsLoading(false)
    }
  }, [formFilters, t])

  useEffect(() => {
    if (!authSession?.isAuthenticated) return
    const timer = window.setTimeout(() => {
      void loadPerformance()
    }, 0)
    return () => window.clearTimeout(timer)
  }, [authSession?.isAuthenticated, authSession?.userId, loadPerformance])

  const departments = data?.departments
  const sortedDepartments = useMemo<DepartmentPerformanceMetrics[]>(() => {
    if (!departments) return []
    const items = [...departments]
    items.sort((a, b) => {
      if (sortBy === 'total_intake') return b.total_intake - a.total_intake
      if (sortBy === 'active_backlog') return b.active_backlog - a.active_backlog
      if (sortBy === 'resolution_rate_pct') {
        return (b.resolution_rate_pct ?? -1) - (a.resolution_rate_pct ?? -1)
      }
      if (sortBy === 'median_resolution_hours') {
        return (
          (a.median_resolution_hours ?? Number.MAX_SAFE_INTEGER) -
          (b.median_resolution_hours ?? Number.MAX_SAFE_INTEGER)
        )
      }
      return a.department_name.localeCompare(b.department_name)
    })
    return items
  }, [departments, sortBy])

  const maxChartScale = useMemo(() => {
    if (!sortedDepartments.length) {
      return { intake: 1, backlog: 1, resolved: 1, medianHours: 1 }
    }
    return {
      intake: Math.max(1, ...sortedDepartments.map((d) => d.total_intake)),
      backlog: Math.max(1, ...sortedDepartments.map((d) => d.active_backlog)),
      resolved: Math.max(1, ...sortedDepartments.map((d) => d.resolved_or_closed_count)),
      medianHours: Math.max(1, ...sortedDepartments.map((d) => d.median_resolution_hours ?? 0)),
    }
  }, [sortedDepartments])

  if (authChecking) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-slate-50 px-4">
        <p role="status" className="text-sm text-slate-600">
          {t('officerPerformance.loading')}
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

  const uniqueCategoryNames = Array.from(
    new Set((data?.filter_options.categories ?? []).map((c) => c.category_name)),
  )

  const resetFilters = () => {
    setFormFilters(INITIAL_FORM)
    setSortBy('department_name')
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
              <p className="text-xs text-slate-500">{t('officerPerformance.portalSubtitle')}</p>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <div
              role="navigation"
              aria-label={t('officerPerformance.portalSubtitle')}
              className="flex items-center rounded-md border border-slate-200 bg-slate-100 p-0.5"
            >
              <a
                href="/officer"
                className="rounded px-2.5 py-1 text-xs font-medium text-slate-600 hover:text-slate-900"
              >
                {t('officerPriority.workQueueTab')}
              </a>
              <a
                href="/officer/priority"
                className="rounded px-2.5 py-1 text-xs font-medium text-slate-600 hover:text-slate-900"
              >
                {t('officerPriority.priorityQueueTab')}
              </a>
              <a
                href="/officer/workload"
                className="rounded px-2.5 py-1 text-xs font-medium text-slate-600 hover:text-slate-900"
              >
                {t('officerWorkload.navTab')}
              </a>
              <span
                aria-current="page"
                className="rounded bg-white px-2.5 py-1 text-xs font-medium text-slate-900 shadow-2xs"
              >
                {t('officerPerformance.navTab')}
              </span>
              <a
                href="/officer/calendar"
                className="rounded px-2.5 py-1 text-xs font-medium text-slate-600 hover:text-slate-900"
              >
                {t('officerCalendar.navTab')}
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
              <div className="flex flex-wrap items-start justify-between gap-4">
                <div>
                  <h1 className="text-lg font-semibold text-slate-900">
                    {t('officerPerformance.heading')}
                  </h1>
                  <p className="mt-1 text-xs text-slate-600">
                    {t('officerPerformance.subheading')}
                  </p>
                </div>
                <div className="flex flex-wrap items-center gap-2">
                  <span className="inline-flex items-center gap-1.5 rounded-full border border-emerald-200 bg-emerald-50 px-2.5 py-1 text-xs font-medium text-emerald-800">
                    <span className="h-1.5 w-1.5 rounded-full bg-emerald-600" />
                    {t('officerPerformance.provenanceLiveBadge')}
                  </span>
                  <span className="rounded-full border border-slate-200 bg-slate-50 px-2.5 py-1 text-xs text-slate-700">
                    {data?.can_compare_departments
                      ? t('officerPerformance.supervisorScopeBadge')
                      : t('officerPerformance.singleDeptScopeBadge')}
                  </span>
                </div>
              </div>

              <div className="mt-4 rounded-lg border border-slate-200 bg-slate-50 px-4 py-3 text-xs text-slate-700">
                <p>{t('officerPerformance.attributionNotice')}</p>
              </div>
            </section>

            {/* Filter & Metric Controls */}
            <section
              aria-label={t('officerPerformance.filtersHeading')}
              className="rounded-xl border border-slate-200 bg-white p-6 shadow-xs"
            >
              <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
                <div>
                  <label
                    htmlFor={`${baseId}-dept`}
                    className="block text-xs font-medium text-slate-700"
                  >
                    {t('officerQueue.departmentLabel')}
                  </label>
                  <select
                    id={`${baseId}-dept`}
                    value={formFilters.department_id}
                    onChange={(e) =>
                      setFormFilters((prev) => ({ ...prev, department_id: e.target.value }))
                    }
                    className="mt-1 block w-full rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-sm text-slate-900"
                  >
                    <option value="">
                      {data?.can_compare_departments
                        ? t('officerPerformance.allAuthorizedDepts')
                        : t('officerQueue.allDepartments')}
                    </option>
                    {uniqueDepartments.map((dept) => (
                      <option key={dept.department_id} value={dept.department_id}>
                        {dept.department_name}
                      </option>
                    ))}
                  </select>
                </div>

                <div>
                  <label
                    htmlFor={`${baseId}-category`}
                    className="block text-xs font-medium text-slate-700"
                  >
                    {t('officerQueue.categoryLabel')}
                  </label>
                  <select
                    id={`${baseId}-category`}
                    value={formFilters.category}
                    onChange={(e) =>
                      setFormFilters((prev) => ({ ...prev, category: e.target.value }))
                    }
                    className="mt-1 block w-full rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-sm text-slate-900"
                  >
                    <option value="">{t('officerQueue.allCategories')}</option>
                    {uniqueCategoryNames.map((catName) => (
                      <option key={catName} value={catName}>
                        {catName}
                      </option>
                    ))}
                  </select>
                </div>

                <div>
                  <label
                    htmlFor={`${baseId}-jurisdiction`}
                    className="block text-xs font-medium text-slate-700"
                  >
                    {t('officerQueue.jurisdictionLabel')}
                  </label>
                  <select
                    id={`${baseId}-jurisdiction`}
                    value={formFilters.jurisdiction_id}
                    onChange={(e) =>
                      setFormFilters((prev) => ({ ...prev, jurisdiction_id: e.target.value }))
                    }
                    className="mt-1 block w-full rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-sm text-slate-900"
                  >
                    <option value="">{t('officerQueue.allJurisdictions')}</option>
                    {(data?.filter_options.jurisdictions ?? []).map((jur) => (
                      <option key={jur.id} value={jur.id}>
                        {jur.name}
                      </option>
                    ))}
                  </select>
                </div>

                <div>
                  <label
                    htmlFor={`${baseId}-metric`}
                    className="block text-xs font-medium text-slate-700"
                  >
                    {t('officerPerformance.metricSelectorLabel')}
                  </label>
                  <select
                    id={`${baseId}-metric`}
                    value={selectedMetric}
                    onChange={(e) => setSelectedMetric(e.target.value as PerformanceMetricId)}
                    className="mt-1 block w-full rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-sm text-slate-900"
                  >
                    {COMPARISON_METRIC_OPTIONS.map((metricId) => (
                      <option key={metricId} value={metricId}>
                        {t(`officerPerformance.metrics.${metricId}`)}
                      </option>
                    ))}
                  </select>
                </div>

                <div>
                  <label
                    htmlFor={`${baseId}-date-from`}
                    className="block text-xs font-medium text-slate-700"
                  >
                    {t('officerQueue.dateFromLabel')}
                  </label>
                  <input
                    id={`${baseId}-date-from`}
                    type="date"
                    value={formFilters.date_from}
                    onChange={(e) =>
                      setFormFilters((prev) => ({ ...prev, date_from: e.target.value }))
                    }
                    className="mt-1 block w-full rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-sm text-slate-900"
                  />
                </div>

                <div>
                  <label
                    htmlFor={`${baseId}-date-to`}
                    className="block text-xs font-medium text-slate-700"
                  >
                    {t('officerQueue.dateToLabel')}
                  </label>
                  <input
                    id={`${baseId}-date-to`}
                    type="date"
                    value={formFilters.date_to}
                    onChange={(e) =>
                      setFormFilters((prev) => ({ ...prev, date_to: e.target.value }))
                    }
                    className="mt-1 block w-full rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-sm text-slate-900"
                  />
                </div>

                <div>
                  <label
                    htmlFor={`${baseId}-sort`}
                    className="block text-xs font-medium text-slate-700"
                  >
                    {t('officerPerformance.sortLabel')}
                  </label>
                  <select
                    id={`${baseId}-sort`}
                    value={sortBy}
                    onChange={(e) => setSortBy(e.target.value as PerformanceSortOption)}
                    className="mt-1 block w-full rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-sm text-slate-900"
                  >
                    <option value="department_name">
                      {t('officerPerformance.sortOptions.department_name')}
                    </option>
                    <option value="total_intake">
                      {t('officerPerformance.sortOptions.total_intake')}
                    </option>
                    <option value="active_backlog">
                      {t('officerPerformance.sortOptions.active_backlog')}
                    </option>
                    <option value="resolution_rate_pct">
                      {t('officerPerformance.sortOptions.resolution_rate_pct')}
                    </option>
                    <option value="median_resolution_hours">
                      {t('officerPerformance.sortOptions.median_resolution_hours')}
                    </option>
                  </select>
                </div>

                <div className="flex items-end">
                  <button
                    type="button"
                    onClick={resetFilters}
                    className="w-full rounded-md border border-slate-300 bg-white px-3 py-1.5 text-sm font-medium text-slate-700 hover:bg-slate-50"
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
                  onClick={() => void loadPerformance()}
                  className="rounded-md border border-red-300 bg-white px-3 py-1 text-xs font-medium text-red-800 hover:bg-red-100"
                >
                  {t('officerPerformance.retry')}
                </button>
              </section>
            ) : null}

            {isLoading && !data ? (
              <section className="rounded-xl border border-slate-200 bg-white p-8 text-center">
                <p role="status" className="text-sm text-slate-600">
                  {t('officerPerformance.loading')}
                </p>
              </section>
            ) : data ? (
              <>
                {/* Summary Cards */}
                <section aria-label={t('officerPerformance.summaryHeading')}>
                  <div className="grid grid-cols-2 gap-4 sm:grid-cols-3 lg:grid-cols-6">
                    <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-xs">
                      <p className="text-xs text-slate-600">
                        {t('officerPerformance.cards.totalIntake')}
                      </p>
                      <p className="mt-1.5 text-2xl font-semibold tabular-nums text-slate-900">
                        {data.summary.total_intake}
                      </p>
                    </div>
                    <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-xs">
                      <p className="text-xs text-slate-600">
                        {t('officerPerformance.cards.activeBacklog')}
                      </p>
                      <p className="mt-1.5 text-2xl font-semibold tabular-nums text-slate-900">
                        {data.summary.active_backlog}
                      </p>
                    </div>
                    <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-xs">
                      <p className="text-xs text-slate-600">
                        {t('officerPerformance.cards.resolvedTotal')}
                      </p>
                      <p className="mt-1.5 text-2xl font-semibold tabular-nums text-emerald-700">
                        {data.summary.resolved_or_closed_count}
                      </p>
                      <p className="mt-0.5 text-[11px] tabular-nums text-slate-500">
                        {data.summary.resolved_only_count} {t('officerPerformance.resolvedLabel')} /{' '}
                        {data.summary.closed_count} {t('officerPerformance.closedLabel')}
                      </p>
                    </div>
                    <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-xs">
                      <p className="text-xs text-slate-600">
                        {t('officerPerformance.cards.resolutionRate')}
                      </p>
                      <p className="mt-1.5 text-2xl font-semibold tabular-nums text-slate-900">
                        {data.summary.resolution_rate_pct !== null
                          ? `${data.summary.resolution_rate_pct}%`
                          : t('officerPerformance.notAvailableShort')}
                      </p>
                    </div>
                    <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-xs">
                      <p className="text-xs text-slate-600">
                        {t('officerPerformance.cards.medianDuration')}
                      </p>
                      <p className="mt-1.5 text-2xl font-semibold tabular-nums text-slate-900">
                        {formatDurationHours(
                          data.summary.median_resolution_hours,
                          t('officerPerformance.notAvailableShort'),
                        )}
                      </p>
                    </div>
                    <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-xs">
                      <p className="text-xs text-slate-600">
                        {t('officerPerformance.cards.unassignedBacklog')}
                      </p>
                      <p className="mt-1.5 text-2xl font-semibold tabular-nums text-amber-700">
                        {data.summary.unassigned_backlog}
                      </p>
                    </div>
                  </div>
                </section>

                {/* Unavailable SLA Metrics Banner (O5 Dependency) */}
                <section
                  aria-label={t('officerPerformance.slaHeading')}
                  className="rounded-xl border border-amber-200 bg-amber-50 p-5 shadow-xs"
                >
                  <div className="flex flex-wrap items-start justify-between gap-3">
                    <div>
                      <h2 className="text-sm font-semibold text-amber-950">
                        {t('officerPerformance.slaHeading')}
                      </h2>
                      <p className="mt-1 text-xs text-amber-900">
                        {data.unavailable_metrics[0]?.reason ??
                          t('officerPerformance.slaUnavailableFallback')}
                      </p>
                    </div>
                    <span className="rounded-full border border-amber-300 bg-white px-2.5 py-0.5 text-xs font-medium text-amber-900">
                      {t('officerPerformance.unavailableBadge')}
                    </span>
                  </div>
                </section>

                {/* Empty State or Comparison Charts & Table */}
                {data.is_empty ? (
                  <section className="rounded-xl border border-slate-200 bg-white p-8 text-center shadow-xs">
                    <h2 className="text-base font-semibold text-slate-900">
                      {t('officerPerformance.emptyHeading')}
                    </h2>
                    <p className="mt-1 text-sm text-slate-600">
                      {t('officerPerformance.emptyBody')}
                    </p>
                  </section>
                ) : (
                  <>
                    {/* Visual Comparison Charts */}
                    <section
                      aria-label={t('officerPerformance.chartsHeading')}
                      className="rounded-xl border border-slate-200 bg-white p-6 shadow-xs"
                    >
                      <h2 className="text-base font-semibold text-slate-900">
                        {t('officerPerformance.chartsHeading')}
                      </h2>
                      <p className="mt-1 text-xs text-slate-600">
                        {t('officerPerformance.chartsSubheading')}
                      </p>

                      <div className="mt-5 grid grid-cols-1 gap-6 lg:grid-cols-2">
                        {/* Intake & Backlog Comparison */}
                        <div className="rounded-lg border border-slate-200 p-4">
                          <h3 className="text-sm font-medium text-slate-900">
                            {t('officerPerformance.chartIntakeBacklog')}
                          </h3>
                          <div className="mt-3 space-y-3">
                            {sortedDepartments.map((dept) => (
                              <div key={`${dept.department_id}-intake`} className="space-y-1">
                                <div className="flex items-center justify-between text-xs">
                                  <span className="font-medium text-slate-800">
                                    {dept.department_name}
                                  </span>
                                  <span className="tabular-nums text-slate-600">
                                    {dept.total_intake} / {dept.active_backlog}
                                  </span>
                                </div>
                                <div className="space-y-1">
                                  <div className="h-2 w-full overflow-hidden rounded bg-slate-100">
                                    <div
                                      className="h-2 rounded bg-slate-800"
                                      style={{
                                        width: `${Math.round((dept.total_intake / maxChartScale.intake) * 100)}%`,
                                      }}
                                    />
                                  </div>
                                  <div className="h-2 w-full overflow-hidden rounded bg-slate-100">
                                    <div
                                      className="h-2 rounded bg-amber-500"
                                      style={{
                                        width: `${Math.round((dept.active_backlog / maxChartScale.backlog) * 100)}%`,
                                      }}
                                    />
                                  </div>
                                </div>
                              </div>
                            ))}
                          </div>
                        </div>

                        {/* Resolution Rate & Duration Comparison */}
                        <div className="rounded-lg border border-slate-200 p-4">
                          <h3 className="text-sm font-medium text-slate-900">
                            {t('officerPerformance.chartResolution')}
                          </h3>
                          <div className="mt-3 space-y-3">
                            {sortedDepartments.map((dept) => (
                              <div key={`${dept.department_id}-res`} className="space-y-1">
                                <div className="flex items-center justify-between text-xs">
                                  <span className="font-medium text-slate-800">
                                    {dept.department_name}
                                  </span>
                                  <span className="tabular-nums text-slate-600">
                                    {dept.resolution_rate_pct !== null
                                      ? `${dept.resolution_rate_pct}%`
                                      : t('officerPerformance.notAvailableShort')}{' '}
                                    ·{' '}
                                    {formatDurationHours(
                                      dept.median_resolution_hours,
                                      t('officerPerformance.notAvailableShort'),
                                    )}
                                  </span>
                                </div>
                                <div className="h-2 w-full overflow-hidden rounded bg-slate-100">
                                  <div
                                    className="h-2 rounded bg-emerald-600"
                                    style={{
                                      width: `${Math.round(dept.resolution_rate_pct ?? 0)}%`,
                                    }}
                                  />
                                </div>
                              </div>
                            ))}
                          </div>
                        </div>
                      </div>
                    </section>

                    {/* Side-by-Side Department Comparison Table */}
                    <section className="rounded-xl border border-slate-200 bg-white p-6 shadow-xs">
                      <h2 className="text-base font-semibold text-slate-900">
                        {t('officerPerformance.comparisonTableHeading')}
                      </h2>
                      <div className="mt-4 overflow-x-auto">
                        <table className="min-w-full divide-y divide-slate-200 text-left text-xs">
                          <thead className="bg-slate-50 text-slate-600">
                            <tr>
                              <th scope="col" className="px-3 py-2.5 font-medium">
                                {t('officerPerformance.columns.department')}
                              </th>
                              <th scope="col" className="px-3 py-2.5 text-right font-medium">
                                {t('officerPerformance.columns.intake')}
                              </th>
                              <th scope="col" className="px-3 py-2.5 text-right font-medium">
                                {t('officerPerformance.columns.activeBacklog')}
                              </th>
                              <th scope="col" className="px-3 py-2.5 text-right font-medium">
                                {t('officerPerformance.columns.unassigned')}
                              </th>
                              <th scope="col" className="px-3 py-2.5 text-right font-medium">
                                {t('officerPerformance.columns.resolvedClosed')}
                              </th>
                              <th scope="col" className="px-3 py-2.5 text-right font-medium">
                                {t('officerPerformance.columns.resolutionRate')}
                              </th>
                              <th scope="col" className="px-3 py-2.5 text-right font-medium">
                                {t('officerPerformance.columns.medianDuration')}
                              </th>
                              <th scope="col" className="px-3 py-2.5 text-right font-medium">
                                {t('officerPerformance.columns.prioritySplit')}
                              </th>
                              <th scope="col" className="px-3 py-2.5 text-right font-medium">
                                {t('officerPerformance.columns.drillIn')}
                              </th>
                            </tr>
                          </thead>
                          <tbody className="divide-y divide-slate-200 bg-white">
                            {sortedDepartments.map((dept) => (
                              <tr key={dept.department_id} className="hover:bg-slate-50">
                                <td className="px-3 py-3 font-medium text-slate-900">
                                  <div>{dept.department_name}</div>
                                  <div className="text-[11px] font-normal text-slate-500">
                                    {dept.department_code}
                                  </div>
                                </td>
                                <td className="px-3 py-3 text-right tabular-nums">
                                  {dept.total_intake}
                                </td>
                                <td className="px-3 py-3 text-right tabular-nums">
                                  {dept.active_backlog}
                                </td>
                                <td className="px-3 py-3 text-right tabular-nums text-amber-700">
                                  {dept.unassigned_backlog}
                                </td>
                                <td className="px-3 py-3 text-right tabular-nums">
                                  <span>{dept.resolved_or_closed_count}</span>
                                  <span className="block text-[11px] text-slate-500">
                                    {dept.resolved_only_count} / {dept.closed_count}
                                  </span>
                                </td>
                                <td className="px-3 py-3 text-right tabular-nums font-medium">
                                  {dept.resolution_rate_pct !== null
                                    ? `${dept.resolution_rate_pct}%`
                                    : t('officerPerformance.notAvailableShort')}
                                </td>
                                <td className="px-3 py-3 text-right tabular-nums">
                                  {formatDurationHours(
                                    dept.median_resolution_hours,
                                    t('officerPerformance.notAvailableShort'),
                                  )}
                                </td>
                                <td className="px-3 py-3 text-right tabular-nums text-slate-600">
                                  C:{dept.priority_backlog.critical} H:{dept.priority_backlog.high}{' '}
                                  M:{dept.priority_backlog.medium} L:{dept.priority_backlog.low}
                                </td>
                                <td className="px-3 py-3 text-right">
                                  <a
                                    href={buildDrillInUrl(dept.department_id, formFilters)}
                                    className="inline-flex items-center rounded-md border border-slate-300 bg-white px-2.5 py-1 text-xs font-medium text-slate-700 hover:bg-slate-50"
                                  >
                                    {t('officerPerformance.openQueueLink')}
                                  </a>
                                </td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </div>

                      {/* Subgroup Breakdowns with Small-Count Suppression */}
                      <div className="mt-6 grid grid-cols-1 gap-4 md:grid-cols-2">
                        {sortedDepartments.map((dept) => (
                          <div
                            key={`${dept.department_id}-cats`}
                            className="rounded-lg border border-slate-200 p-4"
                          >
                            <h3 className="text-xs font-semibold text-slate-900">
                              {dept.department_name} — {t('officerPerformance.categoryBreakdown')}
                            </h3>
                            {dept.category_distribution.length === 0 ? (
                              <p className="mt-2 text-xs text-slate-500">
                                {t('officerPerformance.noBreakdownData')}
                              </p>
                            ) : (
                              <ul className="mt-2 space-y-1.5 text-xs">
                                {dept.category_distribution.map((bucket) => (
                                  <li
                                    key={bucket.key}
                                    className="flex items-center justify-between gap-2"
                                  >
                                    <span className="text-slate-700">{bucket.label}</span>
                                    {bucket.suppressed ? (
                                      <span className="rounded bg-slate-100 px-2 py-0.5 text-[11px] text-slate-600">
                                        {t('officerPerformance.suppressedCell')}
                                      </span>
                                    ) : (
                                      <span className="font-medium tabular-nums text-slate-900">
                                        {bucket.count}
                                      </span>
                                    )}
                                  </li>
                                ))}
                              </ul>
                            )}
                          </div>
                        ))}
                      </div>
                    </section>
                  </>
                )}

                {/* Synthetic Historical Baseline (Strictly Separate Provenance) */}
                {data.synthetic_historical.length > 0 ? (
                  <section
                    aria-label={t('officerPerformance.syntheticHeading')}
                    className="rounded-xl border border-slate-200 bg-white p-6 shadow-xs"
                  >
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div>
                        <h2 className="text-base font-semibold text-slate-900">
                          {t('officerPerformance.syntheticHeading')}
                        </h2>
                        <p className="mt-1 text-xs text-slate-600">
                          {t('officerPerformance.syntheticSubheading')}
                        </p>
                      </div>
                      <span className="rounded-full border border-slate-300 bg-slate-100 px-2.5 py-0.5 text-xs font-medium text-slate-700">
                        SYNTHETIC_DEMO
                      </span>
                    </div>
                    <div className="mt-4 grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3">
                      {data.synthetic_historical.map((hist) => (
                        <div
                          key={hist.department_id}
                          className="rounded-lg border border-slate-200 bg-slate-50 p-4 text-xs"
                        >
                          <p className="font-semibold text-slate-900">{hist.department_name}</p>
                          <div className="mt-2 space-y-1 text-slate-700">
                            <p className="flex justify-between">
                              <span>{t('officerPerformance.syntheticTotal')}</span>
                              <span className="font-medium tabular-nums">{hist.total_records}</span>
                            </p>
                            <p className="flex justify-between">
                              <span>{t('officerPerformance.syntheticResolved')}</span>
                              <span className="font-medium tabular-nums">
                                {hist.resolved_or_closed_count}
                              </span>
                            </p>
                            <p className="flex justify-between">
                              <span>{t('officerPerformance.syntheticAvgDays')}</span>
                              <span className="font-medium tabular-nums">
                                {hist.avg_resolution_days !== null
                                  ? `${hist.avg_resolution_days} d`
                                  : t('officerPerformance.notAvailableShort')}
                              </span>
                            </p>
                          </div>
                        </div>
                      ))}
                    </div>
                  </section>
                ) : null}

                {/* Data Quality & Metric Dictionary */}
                {data.data_quality_warnings.length > 0 ? (
                  <section
                    aria-label={t('officerPerformance.dataQualityHeading')}
                    className="rounded-xl border border-slate-200 bg-white p-6 shadow-xs"
                  >
                    <h2 className="text-sm font-semibold text-slate-900">
                      {t('officerPerformance.dataQualityHeading')}
                    </h2>
                    <ul className="mt-2 list-disc space-y-1 pl-5 text-xs text-slate-700">
                      {data.data_quality_warnings.map((warning) => (
                        <li key={warning}>{warning}</li>
                      ))}
                    </ul>
                  </section>
                ) : null}
              </>
            ) : null}
          </>
        )}
      </main>
    </div>
  )
}

export const DepartmentPerformanceDashboard: React.FC = () => (
  <AccessibilityProvider>
    <LocaleProvider>
      <DepartmentPerformanceDashboardContent />
    </LocaleProvider>
  </AccessibilityProvider>
)

export default DepartmentPerformanceDashboard
