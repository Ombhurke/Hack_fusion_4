import React, { useCallback, useEffect, useId, useMemo, useState } from 'react'
import { AccessibilityProvider } from '../../accessibility/AccessibilityContext'
import { CitizenLoginPage } from '../public/AuthPages'
import { WorkspaceShell } from '../../components/WorkspaceShell'
import { LocaleProvider } from '../../i18n/LocaleContext'
import { getOfficerNavItems } from './officerNav'
import { getCachedOfficerIsAdmin } from './officerScopeCache'
import { OfficerContentSkeleton, OfficerShellSkeleton } from './OfficerSkeleton'
import { useLocale } from '../../i18n/localeContextState'
import {
  processAuthCallbackAndRestoreSession,
  signOutAndRedirectToLogin,
  subscribeCitizenAuthState,
  type AuthActionError,
  type CitizenAuthSession,
} from '../../services/authService'
import { fetchDepartmentPerformance, LokSunoApiError } from '../../services/loksunoApi'
import type {
  DepartmentPerformanceFilters,
  DepartmentPerformanceMetrics,
  DepartmentPerformanceResponse,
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
  return `/officer/grievances?${qs.toString()}`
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

export interface DepartmentPerformanceSectionProps {
  authReady?: boolean
  userId?: string | null
}

export const DepartmentPerformanceSection: React.FC<DepartmentPerformanceSectionProps> = ({
  authReady = true,
  userId = null,
}) => {
  const { t } = useLocale()
  const baseId = useId()

  const [formFilters, setFormFilters] = useState<FilterFormState>(INITIAL_FORM)
  const [sortBy, setSortBy] = useState<PerformanceSortOption>('department_name')
  const [filtersOpen, setFiltersOpen] = useState<boolean>(false)

  const [data, setData] = useState<DepartmentPerformanceResponse | null>(null)
  const [isLoading, setIsLoading] = useState<boolean>(false)
  const [accessDenied, setAccessDenied] = useState<boolean>(false)
  const [loadError, setLoadError] = useState<string | null>(null)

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
    if (!authReady) return
    const timer = window.setTimeout(() => {
      void loadPerformance()
    }, 0)
    return () => window.clearTimeout(timer)
  }, [authReady, userId, loadPerformance])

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

  const uniqueDepartments = Array.from(
    new Map(
      (data?.filter_options.departments ?? []).map((dept) => [dept.department_id, dept]),
    ).values(),
  )

  const uniqueCategoryNames = Array.from(
    new Set((data?.filter_options.categories ?? []).map((c) => c.category_name)),
  )

  const activeFilterCount = [
    formFilters.department_id,
    formFilters.category,
    formFilters.jurisdiction_id,
    formFilters.date_from,
    formFilters.date_to,
  ].filter(Boolean).length

  const resetFilters = () => {
    setFormFilters(INITIAL_FORM)
    setSortBy('department_name')
  }

  return (
    <div className="space-y-4">
      {accessDenied ? (
        <section
          role="alert"
          className="rounded-lg border border-[var(--ls-state-danger-border)] bg-[var(--ls-state-danger-bg)] p-6 shadow-xs"
        >
          <h1 className="text-base font-semibold text-[var(--ls-state-danger-fg)]">
            {t('officerQueue.accessDeniedHeading')}
          </h1>
          <p className="mt-1.5 text-sm text-[var(--ls-state-danger-fg)]">{t('officerQueue.accessDeniedBody')}</p>
        </section>
      ) : (
        <>
          {/* Compact Filter Controls */}
          <section
            aria-label={t('officerPerformance.filtersHeading')}
            className="rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface)] px-4 py-3 shadow-xs"
          >
            <div className="flex flex-wrap items-center justify-between gap-2">
              <button
                type="button"
                aria-expanded={filtersOpen}
                onClick={() => setFiltersOpen((prev) => !prev)}
                className="rounded-md border border-[var(--ls-border)] bg-[var(--ls-surface)] px-3 py-1.5 text-xs font-semibold text-[var(--ls-ink)] hover:bg-[var(--ls-surface-subtle)]"
              >
                {filtersOpen ? 'Hide filters' : 'Filters'}
                {activeFilterCount > 0 ? ` (${activeFilterCount})` : ''}
              </button>
              <button
                type="button"
                onClick={resetFilters}
                className="rounded-md border border-[var(--ls-border)] bg-[var(--ls-surface)] px-3 py-1.5 text-xs font-medium text-[var(--ls-ink)] hover:bg-[var(--ls-surface-subtle)]"
              >
                {t('officerQueue.resetFilters')}
              </button>
            </div>
            {filtersOpen ? (
              <div className="mt-3 grid grid-cols-1 gap-3 border-t border-[var(--ls-border)] pt-3 sm:grid-cols-2 lg:grid-cols-3">
                <div>
                  <label
                    htmlFor={`${baseId}-dept`}
                    className="block text-xs font-medium text-[var(--ls-ink)]"
                  >
                    {t('officerQueue.departmentLabel')}
                  </label>
                  <select
                    id={`${baseId}-dept`}
                    value={formFilters.department_id}
                    onChange={(e) =>
                      setFormFilters((prev) => ({ ...prev, department_id: e.target.value }))
                    }
                    className="mt-1 block w-full rounded-md border border-[var(--ls-border)] bg-[var(--ls-surface)] px-2.5 py-1.5 text-sm text-[var(--ls-ink)]"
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
                    className="block text-xs font-medium text-[var(--ls-ink)]"
                  >
                    {t('officerQueue.categoryLabel')}
                  </label>
                  <select
                    id={`${baseId}-category`}
                    value={formFilters.category}
                    onChange={(e) =>
                      setFormFilters((prev) => ({ ...prev, category: e.target.value }))
                    }
                    className="mt-1 block w-full rounded-md border border-[var(--ls-border)] bg-[var(--ls-surface)] px-2.5 py-1.5 text-sm text-[var(--ls-ink)]"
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
                    className="block text-xs font-medium text-[var(--ls-ink)]"
                  >
                    {t('officerQueue.jurisdictionLabel')}
                  </label>
                  <select
                    id={`${baseId}-jurisdiction`}
                    value={formFilters.jurisdiction_id}
                    onChange={(e) =>
                      setFormFilters((prev) => ({ ...prev, jurisdiction_id: e.target.value }))
                    }
                    className="mt-1 block w-full rounded-md border border-[var(--ls-border)] bg-[var(--ls-surface)] px-2.5 py-1.5 text-sm text-[var(--ls-ink)]"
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
                    htmlFor={`${baseId}-date-from`}
                    className="block text-xs font-medium text-[var(--ls-ink)]"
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
                    className="mt-1 block w-full rounded-md border border-[var(--ls-border)] bg-[var(--ls-surface)] px-2.5 py-1.5 text-sm text-[var(--ls-ink)]"
                  />
                </div>

                <div>
                  <label
                    htmlFor={`${baseId}-date-to`}
                    className="block text-xs font-medium text-[var(--ls-ink)]"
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
                    className="mt-1 block w-full rounded-md border border-[var(--ls-border)] bg-[var(--ls-surface)] px-2.5 py-1.5 text-sm text-[var(--ls-ink)]"
                  />
                </div>

                <div>
                  <label
                    htmlFor={`${baseId}-sort`}
                    className="block text-xs font-medium text-[var(--ls-ink)]"
                  >
                    {t('officerPerformance.sortLabel')}
                  </label>
                  <select
                    id={`${baseId}-sort`}
                    value={sortBy}
                    onChange={(e) => setSortBy(e.target.value as PerformanceSortOption)}
                    className="mt-1 block w-full rounded-md border border-[var(--ls-border)] bg-[var(--ls-surface)] px-2.5 py-1.5 text-sm text-[var(--ls-ink)]"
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
              </div>
            ) : null}
          </section>

          {loadError ? (
            <section
              role="alert"
              className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-[var(--ls-state-danger-border)] bg-[var(--ls-state-danger-bg)] p-4 text-sm text-[var(--ls-state-danger-fg)]"
            >
              <span>{loadError}</span>
              <button
                type="button"
                onClick={() => void loadPerformance()}
                className="rounded-md border border-[var(--ls-state-danger-border)] bg-[var(--ls-surface)] px-3 py-1 text-xs font-medium text-[var(--ls-state-danger-fg)] hover:bg-[var(--ls-state-danger-bg)]"
              >
                {t('officerPerformance.retry')}
              </button>
            </section>
          ) : null}

          {isLoading && !data ? (
            <OfficerContentSkeleton label={t('officerPerformance.loading')} />
          ) : data ? (
            <>
              {/* Live Summary KPIs */}
              <section aria-label={t('officerPerformance.summaryHeading')}>
                <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-6">
                  <div className="rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface)] px-4 py-3 shadow-xs">
                    <p className="text-xs text-[var(--ls-muted)]">
                      {t('officerPerformance.cards.totalIntake')}
                    </p>
                    <p className="mt-1 text-2xl font-semibold tabular-nums text-[var(--ls-ink)]">
                      {data.summary.total_intake}
                    </p>
                  </div>
                  <div className="rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface)] px-4 py-3 shadow-xs">
                    <p className="text-xs text-[var(--ls-muted)]">
                      {t('officerPerformance.cards.activeBacklog')}
                    </p>
                    <p className="mt-1 text-2xl font-semibold tabular-nums text-[var(--ls-ink)]">
                      {data.summary.active_backlog}
                    </p>
                  </div>
                  <div className="rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface)] px-4 py-3 shadow-xs">
                    <p className="text-xs text-[var(--ls-muted)]">
                      {t('officerPerformance.cards.resolvedTotal')}
                    </p>
                    <p className="mt-1 text-2xl font-semibold tabular-nums text-[var(--ls-ink)]">
                      {data.summary.resolved_or_closed_count}
                    </p>
                    <p className="mt-0.5 text-[11px] tabular-nums text-[var(--ls-muted)]">
                      {data.summary.resolved_only_count} {t('officerPerformance.resolvedLabel')} /{' '}
                      {data.summary.closed_count} {t('officerPerformance.closedLabel')}
                    </p>
                  </div>
                  <div className="rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface)] px-4 py-3 shadow-xs">
                    <p className="text-xs text-[var(--ls-muted)]">
                      {t('officerPerformance.cards.resolutionRate')}
                    </p>
                    <p className="mt-1 text-2xl font-semibold tabular-nums text-[var(--ls-ink)]">
                      {data.summary.resolution_rate_pct !== null
                        ? `${data.summary.resolution_rate_pct}%`
                        : t('officerPerformance.notAvailableShort')}
                    </p>
                  </div>
                  <div className="rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface)] px-4 py-3 shadow-xs">
                    <p className="text-xs text-[var(--ls-muted)]">
                      {t('officerPerformance.cards.medianDuration')}
                    </p>
                    <p className="mt-1 text-2xl font-semibold tabular-nums text-[var(--ls-ink)]">
                      {formatDurationHours(
                        data.summary.median_resolution_hours,
                        t('officerPerformance.notAvailableShort'),
                      )}
                    </p>
                  </div>
                  <div className="rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface)] px-4 py-3 shadow-xs">
                    <p className="text-xs text-[var(--ls-muted)]">
                      {t('officerPerformance.cards.unassignedBacklog')}
                    </p>
                    <p className="mt-1 text-2xl font-semibold tabular-nums text-[var(--ls-state-warning-fg)]">
                      {data.summary.unassigned_backlog}
                    </p>
                  </div>
                </div>
              </section>

              {/* Empty State or Department Breakdown Table */}
              {data.is_empty ? (
                <section className="rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface)] p-8 text-center shadow-xs">
                  <h2 className="text-base font-semibold text-[var(--ls-ink)]">
                    {t('officerPerformance.emptyHeading')}
                  </h2>
                  <p className="mt-1 text-sm text-[var(--ls-muted)]">
                    {t('officerPerformance.emptyBody')}
                  </p>
                </section>
              ) : (
                <section className="rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface)] p-5 shadow-xs">
                  <h2 className="text-sm font-semibold text-[var(--ls-ink)]">
                    {t('officerPerformance.comparisonTableHeading')}
                  </h2>
                  <div className="mt-3 overflow-x-auto">
                    <table className="min-w-full divide-y divide-[var(--ls-border)] text-left text-xs">
                      <thead className="bg-[var(--ls-surface-subtle)] text-[var(--ls-muted)]">
                        <tr>
                          <th scope="col" className="px-3 py-2 font-medium">
                            {t('officerPerformance.columns.department')}
                          </th>
                          <th scope="col" className="px-3 py-2 text-right font-medium">
                            {t('officerPerformance.columns.intake')}
                          </th>
                          <th scope="col" className="px-3 py-2 text-right font-medium">
                            {t('officerPerformance.columns.activeBacklog')}
                          </th>
                          <th scope="col" className="px-3 py-2 text-right font-medium">
                            {t('officerPerformance.columns.unassigned')}
                          </th>
                          <th scope="col" className="px-3 py-2 text-right font-medium">
                            {t('officerPerformance.columns.resolvedClosed')}
                          </th>
                          <th scope="col" className="px-3 py-2 text-right font-medium">
                            {t('officerPerformance.columns.resolutionRate')}
                          </th>
                          <th scope="col" className="px-3 py-2 text-right font-medium">
                            {t('officerPerformance.columns.medianDuration')}
                          </th>
                          <th scope="col" className="px-3 py-2 text-right font-medium">
                            {t('officerPerformance.columns.prioritySplit')}
                          </th>
                          <th scope="col" className="px-3 py-2 text-right font-medium">
                            {t('officerPerformance.columns.drillIn')}
                          </th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-[var(--ls-border)] bg-[var(--ls-surface)]">
                        {sortedDepartments.map((dept) => (
                          <tr
                            key={dept.department_id}
                            className="hover:bg-[var(--ls-surface-subtle)]"
                          >
                            <td className="px-3 py-2.5 font-medium text-[var(--ls-ink)]">
                              <div>{dept.department_name}</div>
                              <div className="text-[11px] font-normal text-[var(--ls-muted)]">
                                {dept.department_code}
                              </div>
                            </td>
                            <td className="px-3 py-2.5 text-right tabular-nums">
                              {dept.total_intake}
                            </td>
                            <td className="px-3 py-2.5 text-right tabular-nums">
                              {dept.active_backlog}
                            </td>
                            <td className="px-3 py-2.5 text-right tabular-nums text-[var(--ls-state-warning-fg)]">
                              {dept.unassigned_backlog}
                            </td>
                            <td className="px-3 py-2.5 text-right tabular-nums">
                              <span>{dept.resolved_or_closed_count}</span>
                              <span className="block text-[11px] text-[var(--ls-muted)]">
                                {dept.resolved_only_count} / {dept.closed_count}
                              </span>
                            </td>
                            <td className="px-3 py-2.5 text-right tabular-nums font-medium">
                              {dept.resolution_rate_pct !== null
                                ? `${dept.resolution_rate_pct}%`
                                : t('officerPerformance.notAvailableShort')}
                            </td>
                            <td className="px-3 py-2.5 text-right tabular-nums">
                              {formatDurationHours(
                                dept.median_resolution_hours,
                                t('officerPerformance.notAvailableShort'),
                              )}
                            </td>
                            <td className="px-3 py-2.5 text-right tabular-nums text-[var(--ls-muted)]">
                              C:{dept.priority_backlog.critical} H:{dept.priority_backlog.high}{' '}
                              M:{dept.priority_backlog.medium} L:{dept.priority_backlog.low}
                            </td>
                            <td className="px-3 py-2.5 text-right">
                              <a
                                href={buildDrillInUrl(dept.department_id, formFilters)}
                                className="inline-flex items-center rounded-md border border-[var(--ls-border)] bg-[var(--ls-surface)] px-2.5 py-1 text-xs font-medium text-[var(--ls-ink)] hover:bg-[var(--ls-surface-subtle)]"
                              >
                                {t('officerPerformance.openQueueLink')}
                              </a>
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>

                  {/* Category Breakdown (with privacy suppression for counts < 5) */}
                  {sortedDepartments.some(
                    (dept) => (dept.category_distribution?.length ?? 0) > 0,
                  ) ? (
                    <div className="mt-4 grid grid-cols-1 gap-3 border-t border-[var(--ls-border)] pt-4 md:grid-cols-2">
                      {sortedDepartments
                        .filter((dept) => (dept.category_distribution?.length ?? 0) > 0)
                        .map((dept) => (
                          <div
                            key={`${dept.department_id}-cats`}
                            className="rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface-subtle)] px-3.5 py-3"
                          >
                            <h3 className="text-xs font-semibold text-[var(--ls-ink)]">
                              {dept.department_name} — {t('officerPerformance.categoryBreakdown')}
                            </h3>
                            <ul className="mt-2 space-y-1 text-xs">
                              {(dept.category_distribution ?? []).map((bucket) => (
                                <li
                                  key={bucket.key}
                                  className="flex items-center justify-between gap-2"
                                >
                                  <span className="text-[var(--ls-ink)]">{bucket.label}</span>
                                  {bucket.suppressed ? (
                                    <span className="rounded bg-[var(--ls-surface-subtle)] px-2 py-0.5 text-[11px] text-[var(--ls-muted)]">
                                      {t('officerPerformance.suppressedCell')}
                                    </span>
                                  ) : (
                                    <span className="font-medium tabular-nums text-[var(--ls-ink)]">
                                      {bucket.count}
                                    </span>
                                  )}
                                </li>
                              ))}
                            </ul>
                          </div>
                        ))}
                    </div>
                  ) : null}
                </section>
              )}

              {/* Data Quality Warnings (only shown when non-empty) */}
              {(data.data_quality_warnings?.length ?? 0) > 0 ? (
                <section
                  aria-label={t('officerPerformance.dataQualityHeading')}
                  className="rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface)] px-4 py-3 shadow-xs"
                >
                  <h2 className="text-xs font-semibold text-[var(--ls-ink)]">
                    {t('officerPerformance.dataQualityHeading')}
                  </h2>
                  <ul className="mt-1.5 list-disc space-y-0.5 pl-4 text-xs text-[var(--ls-muted)]">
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
    </div>
  )
}

export const DepartmentPerformanceDashboardContent: React.FC = () => {
  const { t } = useLocale()
  const [authSession, setAuthSession] = useState<CitizenAuthSession | null>(null)
  const [authChecking, setAuthChecking] = useState<boolean>(true)
  const [, setAuthCallbackError] = useState<AuthActionError | null>(null)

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
    })

    return () => {
      active = false
      unsubscribe()
    }
  }, [])

  if (authChecking) {
    return (
      <OfficerShellSkeleton
        label={t('officerPerformance.loading')}
        activePath="/officer/analytics"
      />
    )
  }

  if (!authSession?.isAuthenticated) {
    return (
      <div className="min-h-screen bg-[var(--ls-surface-subtle)]">
        <div className="mx-auto max-w-md px-4 pt-6 text-center text-xs text-[var(--ls-muted)]">
          {t('officerQueue.authNotice')}
        </div>
        <CitizenLoginPage initialMode="officer" />
      </div>
    )
  }

  return (
    <WorkspaceShell
      workspaceLabel="OFFICER WORKSPACE"
      title={t('officerPerformance.navTab')}
      subtitle="Track resolution pace and SLA compliance across every team."
      navItems={getOfficerNavItems('/officer/analytics', { isAdmin: getCachedOfficerIsAdmin() })}
      userLabel={authSession.email}
      onSignOut={() => void signOutAndRedirectToLogin()}
      helpHref="/help"
    >
      <DepartmentPerformanceSection
        authReady={authSession.isAuthenticated}
        userId={authSession.userId}
      />
    </WorkspaceShell>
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
