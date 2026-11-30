import React, { useCallback, useEffect, useId, useState } from 'react'
import { AccessibilityProvider } from '../../accessibility/AccessibilityContext'
import { AccessibilityDialog } from '../../components/AccessibilityDialog'
import { CitizenAuthPanel } from '../../components/CitizenAuthPanel'
import { LanguageSelector } from '../../components/LanguageSelector'
import { LocaleProvider } from '../../i18n/LocaleContext'
import { translateCanonicalStatus, translatePriorityLevel } from '../../i18n/i18n'
import { useLocale } from '../../i18n/localeContextState'
import {
  processAuthCallbackAndRestoreSession,
  signOutCitizenSession,
  subscribeCitizenAuthState,
  type AuthActionError,
  type CitizenAuthSession,
} from '../../services/authService'
import { fetchOfficerWorkload, LokSunoApiError } from '../../services/loksunoApi'
import type { PriorityLevel } from '../../types/citizen'
import type {
  OfficerWorkloadFilters,
  OfficerWorkloadResponse,
  SlaStateFilter,
  WorkloadSortOption,
} from '../../types/officer'

const INITIAL_WORKLOAD_FILTERS: OfficerWorkloadFilters = {
  department_id: '',
  officer_key: '',
  priority: '',
  status: '',
  jurisdiction_id: '',
  sla_state: 'all',
  date_from: '',
  date_to: '',
  sort: 'highest_workload',
}

export const OfficerWorkloadDashboardContent: React.FC = () => {
  const { t, tDynamic } = useLocale()
  const baseId = useId()

  const [authSession, setAuthSession] = useState<CitizenAuthSession | null>(null)
  const [authChecking, setAuthChecking] = useState<boolean>(true)
  const [authCallbackError, setAuthCallbackError] = useState<AuthActionError | null>(null)

  const [filters, setFilters] = useState<OfficerWorkloadFilters>(INITIAL_WORKLOAD_FILTERS)
  const [data, setData] = useState<OfficerWorkloadResponse | null>(null)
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

  const loadWorkload = useCallback(async () => {
    setIsLoading(true)
    setLoadError(null)
    setAccessDenied(false)
    try {
      const response = await fetchOfficerWorkload(filters)
      setData(response)
    } catch (err) {
      if (err instanceof LokSunoApiError && err.status === 403) {
        setAccessDenied(true)
        setData(null)
      } else if (err instanceof LokSunoApiError && err.message) {
        setLoadError(err.message)
      } else {
        setLoadError(t('officerWorkload.loadError'))
      }
    } finally {
      setIsLoading(false)
    }
  }, [filters, t])

  useEffect(() => {
    if (!authSession?.isAuthenticated) return
    const timer = window.setTimeout(() => {
      void loadWorkload()
    }, 0)
    return () => window.clearTimeout(timer)
  }, [authSession?.isAuthenticated, authSession?.userId, loadWorkload])

  const updateFilter = <K extends keyof OfficerWorkloadFilters>(
    key: K,
    value: OfficerWorkloadFilters[K],
  ) => {
    setFilters((prev) => ({
      ...prev,
      [key]: value,
    }))
  }

  if (authChecking) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-slate-50 px-4">
        <p role="status" className="text-sm text-slate-600">
          {t('officerWorkload.loading')}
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

  const showDirectoryNameSort =
    Boolean(data?.data_availability.staff_directory_available) ||
    Boolean(data?.officer_workloads.some((w) => w.directory_available))

  const summary = data?.department_summary

  return (
    <div className="min-h-screen bg-slate-50 text-slate-900">
      <header className="border-b border-slate-200 bg-white">
        <div className="mx-auto flex max-w-6xl flex-wrap items-center justify-between gap-3 px-4 py-3.5 sm:px-6">
          <div>
            <span
              translate="no"
              className="notranslate block text-base font-semibold tracking-tight text-slate-900"
            >
              {t('brand.name')}
            </span>
            <span className="block text-xs text-slate-600">{t('officerWorkload.heading')}</span>
          </div>

          <div className="flex flex-wrap items-center gap-2 sm:gap-3">
            <div className="inline-flex rounded-md border border-slate-200 bg-slate-50 p-0.5">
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
              <span
                aria-current="page"
                className="rounded bg-white px-2.5 py-1 text-xs font-medium text-slate-900 shadow-2xs"
              >
                {t('officerWorkload.navTab')}
              </span>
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
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div>
                  <h1 className="text-lg font-semibold text-slate-900">
                    {t('officerWorkload.heading')}
                  </h1>
                  <p className="mt-1 text-xs text-slate-600">{t('officerWorkload.subheading')}</p>
                  {data ? (
                    <p className="mt-1 text-xs text-slate-500">
                      {t('officerQueue.scopeSummary', {
                        departments: data.permitted_departments
                          .map((d) => d.department_name)
                          .join(', '),
                        roles: data.staff_roles.join(', '),
                      })}
                    </p>
                  ) : null}
                </div>
                <button
                  type="button"
                  onClick={() => setFilters(INITIAL_WORKLOAD_FILTERS)}
                  className="rounded-md border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
                >
                  {t('officerQueue.resetFilters')}
                </button>
              </div>

              <div className="mt-4 grid grid-cols-1 gap-3 border-t border-slate-100 pt-4 sm:grid-cols-2 lg:grid-cols-4">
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
                    onChange={(e) => updateFilter('department_id', e.target.value)}
                    className="mt-1 w-full rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-xs text-slate-900"
                  >
                    <option value="">{t('officerQueue.allDepartments')}</option>
                    {(data?.filter_options.departments ?? []).map((dept) => (
                      <option key={`${dept.department_id}-${dept.role}`} value={dept.department_id}>
                        {dept.department_name}
                      </option>
                    ))}
                  </select>
                </div>

                <div>
                  <label
                    htmlFor={`${baseId}-officer`}
                    className="block text-xs font-medium text-slate-700"
                  >
                    {t('officerWorkload.officerFilterLabel')}
                  </label>
                  <select
                    id={`${baseId}-officer`}
                    value={filters.officer_key ?? ''}
                    onChange={(e) => updateFilter('officer_key', e.target.value)}
                    className="mt-1 w-full rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-xs text-slate-900"
                  >
                    <option value="">{t('officerWorkload.allOfficers')}</option>
                    {(data?.officer_filter_options ?? []).map((opt) => (
                      <option key={opt.officer_key} value={opt.officer_key}>
                        {opt.display_label}
                      </option>
                    ))}
                  </select>
                </div>

                <div>
                  <label
                    htmlFor={`${baseId}-priority`}
                    className="block text-xs font-medium text-slate-700"
                  >
                    {t('officerQueue.priorityLabel')}
                  </label>
                  <select
                    id={`${baseId}-priority`}
                    value={filters.priority ?? ''}
                    onChange={(e) =>
                      updateFilter('priority', e.target.value as PriorityLevel | '')
                    }
                    className="mt-1 w-full rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-xs text-slate-900"
                  >
                    <option value="">{t('officerQueue.allPriorities')}</option>
                    {(data?.filter_options.priorities ?? []).map((p) => (
                      <option key={p} value={p}>
                        {translatePriorityLevel(tDynamic, p)}
                      </option>
                    ))}
                  </select>
                </div>

                <div>
                  <label
                    htmlFor={`${baseId}-status`}
                    className="block text-xs font-medium text-slate-700"
                  >
                    {t('officerQueue.statusLabel')}
                  </label>
                  <select
                    id={`${baseId}-status`}
                    value={filters.status ?? ''}
                    onChange={(e) => updateFilter('status', e.target.value)}
                    className="mt-1 w-full rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-xs text-slate-900"
                  >
                    <option value="">{t('officerQueue.allStatuses')}</option>
                    {(data?.filter_options.statuses ?? []).map((st) => (
                      <option key={st} value={st}>
                        {translateCanonicalStatus(tDynamic, st, st)}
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
                    value={filters.jurisdiction_id ?? ''}
                    onChange={(e) => updateFilter('jurisdiction_id', e.target.value)}
                    className="mt-1 w-full rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-xs text-slate-900"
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
                    htmlFor={`${baseId}-sla`}
                    className="block text-xs font-medium text-slate-700"
                  >
                    {t('officerWorkload.slaFilterLabel')}
                  </label>
                  <select
                    id={`${baseId}-sla`}
                    value={filters.sla_state ?? 'all'}
                    onChange={(e) => updateFilter('sla_state', e.target.value as SlaStateFilter)}
                    className="mt-1 w-full rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-xs text-slate-900"
                  >
                    <option value="all">{t('officerWorkload.slaAll')}</option>
                    <option value="overdue">{t('officerWorkload.slaOverdue')}</option>
                    <option value="on_track">{t('officerWorkload.slaOnTrack')}</option>
                    <option value="no_sla">{t('officerWorkload.slaMissing')}</option>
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
                    value={filters.date_from ?? ''}
                    onChange={(e) => updateFilter('date_from', e.target.value)}
                    className="mt-1 w-full rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-xs text-slate-900"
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
                    value={filters.date_to ?? ''}
                    onChange={(e) => updateFilter('date_to', e.target.value)}
                    className="mt-1 w-full rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-xs text-slate-900"
                  />
                </div>

                <div>
                  <label
                    htmlFor={`${baseId}-sort`}
                    className="block text-xs font-medium text-slate-700"
                  >
                    {t('officerQueue.sortLabel')}
                  </label>
                  <select
                    id={`${baseId}-sort`}
                    value={filters.sort ?? 'highest_workload'}
                    onChange={(e) => updateFilter('sort', e.target.value as WorkloadSortOption)}
                    className="mt-1 w-full rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-xs text-slate-900"
                  >
                    <option value="highest_workload">{t('officerWorkload.sortHighest')}</option>
                    <option value="lowest_workload">{t('officerWorkload.sortLowest')}</option>
                    <option value="most_critical">{t('officerWorkload.sortCritical')}</option>
                    <option value="most_overdue">{t('officerWorkload.sortOverdue')}</option>
                    {showDirectoryNameSort ? (
                      <option value="officer_label">{t('officerWorkload.sortOfficerLabel')}</option>
                    ) : null}
                  </select>
                </div>
              </div>
            </section>

            {loadError ? (
              <div
                role="alert"
                className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-red-200 bg-red-50 p-4 text-xs text-red-900"
              >
                <span>{loadError}</span>
                <button
                  type="button"
                  onClick={() => void loadWorkload()}
                  className="rounded-md border border-red-300 bg-white px-3 py-1.5 text-xs font-medium text-red-900"
                >
                  {t('common.retry')}
                </button>
              </div>
            ) : null}

            {isLoading ? (
              <div
                role="status"
                aria-live="polite"
                className="rounded-xl border border-slate-200 bg-white p-6 text-sm text-slate-600 shadow-xs"
              >
                {t('officerWorkload.loading')}
              </div>
            ) : null}

            {!isLoading && data ? (
              <>
                <div className="rounded-xl border border-slate-200 bg-white p-4 text-xs text-slate-700 shadow-xs">
                  <p>{t('officerWorkload.fairnessNotice')}</p>
                  {!data.data_availability.staff_directory_available ? (
                    <p className="mt-1 text-slate-500">{data.data_availability.note}</p>
                  ) : null}
                </div>

                {summary && summary.total_grievances === 0 ? (
                  <section className="rounded-xl border border-dashed border-slate-300 bg-white p-8 text-center shadow-xs">
                    <h2 className="text-sm font-semibold text-slate-900">
                      {t('officerWorkload.emptyTitle')}
                    </h2>
                    <p className="mt-1 text-xs text-slate-600">
                      {t('officerWorkload.emptyBody')}
                    </p>
                  </section>
                ) : summary ? (
                  <>
                    <section
                      aria-label={t('officerWorkload.heading')}
                      className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-6"
                    >
                      {[
                        { label: t('officerWorkload.cardTotal'), value: summary.total_grievances },
                        {
                          label: t('officerWorkload.cardAssigned'),
                          value: summary.assigned_grievances,
                        },
                        {
                          label: t('officerWorkload.cardUnassigned'),
                          value: summary.unassigned_grievances,
                        },
                        {
                          label: t('officerWorkload.cardActive'),
                          value: summary.active_grievances,
                        },
                        {
                          label: t('officerWorkload.cardResolved'),
                          value: summary.resolved_grievances,
                        },
                        {
                          label: t('officerWorkload.cardOverdue'),
                          value: summary.overdue_grievances,
                        },
                      ].map((metric) => (
                        <div
                          key={metric.label}
                          className="rounded-xl border border-slate-200 bg-white p-4 shadow-xs"
                        >
                          <span className="block text-xs text-slate-600">{metric.label}</span>
                          <span className="mt-1 block font-mono text-xl font-semibold text-slate-900">
                            {metric.value}
                          </span>
                        </div>
                      ))}
                    </section>

                    <section className="rounded-xl border border-slate-200 bg-white p-6 shadow-xs">
                      <h2 className="text-sm font-semibold text-slate-900">
                        {t('officerWorkload.comparisonHeading')}
                      </h2>

                      {data.officer_workloads.length === 0 ? (
                        <div className="mt-4 rounded-lg border border-dashed border-slate-200 bg-slate-50 p-5 text-center">
                          <p className="text-sm font-medium text-slate-800">
                            {t('officerWorkload.noOfficersTitle')}
                          </p>
                          <p className="mt-1 text-xs text-slate-600">
                            {t('officerWorkload.noOfficersBody')}
                          </p>
                        </div>
                      ) : (
                        <div className="mt-4 overflow-x-auto">
                          <table className="w-full border-collapse text-left text-xs">
                            <thead>
                              <tr className="border-b border-slate-200 text-slate-500">
                                <th className="py-2 pr-3 font-medium">
                                  {t('officerWorkload.colOfficer')}
                                </th>
                                <th className="py-2 px-3 font-medium">
                                  {t('officerWorkload.colShare')}
                                </th>
                                <th className="py-2 px-2 text-right font-medium">
                                  {t('officerWorkload.colTotal')}
                                </th>
                                <th className="py-2 px-2 text-right font-medium">
                                  {t('officerWorkload.colActive')}
                                </th>
                                <th className="py-2 px-2 text-right font-medium">
                                  {t('officerWorkload.colCritical')}
                                </th>
                                <th className="py-2 px-2 text-right font-medium">
                                  {t('officerWorkload.colHigh')}
                                </th>
                                <th className="py-2 px-2 text-right font-medium">
                                  {t('officerWorkload.colMedium')}
                                </th>
                                <th className="py-2 px-2 text-right font-medium">
                                  {t('officerWorkload.colLow')}
                                </th>
                                <th className="py-2 pl-2 text-right font-medium">
                                  {t('officerWorkload.colOverdue')}
                                </th>
                              </tr>
                            </thead>
                            <tbody className="divide-y divide-slate-100">
                              {data.officer_workloads.map((row) => (
                                <tr key={row.officer_key} className="text-slate-800">
                                  <td className="py-3 pr-3 font-medium">{row.display_label}</td>
                                  <td className="min-w-[160px] py-3 px-3">
                                    <div className="flex items-center gap-2">
                                      <div className="h-2.5 flex-1 overflow-hidden rounded-full bg-slate-100">
                                        <div
                                          className="h-full rounded-full bg-blue-700"
                                          style={{
                                            width: `${Math.min(100, Math.max(0, row.share_of_total_percent))}%`,
                                          }}
                                        />
                                      </div>
                                      <span className="w-11 text-right font-mono text-[11px] text-slate-600">
                                        {t('officerWorkload.sharePercent', {
                                          percent: row.share_of_total_percent,
                                        })}
                                      </span>
                                    </div>
                                  </td>
                                  <td className="py-3 px-2 text-right font-mono font-semibold">
                                    {row.assigned_total}
                                  </td>
                                  <td className="py-3 px-2 text-right font-mono">
                                    {row.active_assigned}
                                  </td>
                                  <td className="py-3 px-2 text-right font-mono">
                                    {row.critical_count}
                                  </td>
                                  <td className="py-3 px-2 text-right font-mono">
                                    {row.high_count}
                                  </td>
                                  <td className="py-3 px-2 text-right font-mono">
                                    {row.medium_count}
                                  </td>
                                  <td className="py-3 px-2 text-right font-mono">
                                    {row.low_count}
                                  </td>
                                  <td className="py-3 pl-2 text-right font-mono">
                                    {row.overdue_count}
                                  </td>
                                </tr>
                              ))}
                            </tbody>
                          </table>
                        </div>
                      )}
                    </section>

                    <div className="grid grid-cols-1 gap-6 lg:grid-cols-3">
                      <section className="rounded-xl border border-slate-200 bg-white p-6 shadow-xs">
                        <h2 className="text-sm font-semibold text-slate-900">
                          {t('officerWorkload.unassignedHeading')}
                        </h2>
                        <p className="mt-2 font-mono text-2xl font-semibold text-slate-900">
                          {data.unassigned_workload.total_unassigned}
                        </p>
                        <div className="mt-2 space-y-1 text-xs text-slate-600">
                          <p>
                            {t('officerWorkload.unassignedActiveCount', {
                              count: data.unassigned_workload.active_unassigned,
                            })}
                          </p>
                          <p>
                            {t('officerWorkload.unassignedResolvedCount', {
                              count: data.unassigned_workload.resolved_unassigned,
                            })}
                          </p>
                        </div>
                      </section>

                      <section className="rounded-xl border border-slate-200 bg-white p-6 shadow-xs">
                        <h2 className="text-sm font-semibold text-slate-900">
                          {t('officerWorkload.priorityHeading')}
                        </h2>
                        <dl className="mt-3 space-y-2 text-xs">
                          {(
                            [
                              ['CRITICAL', data.priority_breakdown.critical],
                              ['HIGH', data.priority_breakdown.high],
                              ['MEDIUM', data.priority_breakdown.medium],
                              ['LOW', data.priority_breakdown.low],
                            ] as const
                          ).map(([tier, val]) => (
                            <div key={tier} className="flex items-center justify-between">
                              <dt className="text-slate-600">
                                {translatePriorityLevel(tDynamic, tier)}
                              </dt>
                              <dd className="font-mono font-semibold text-slate-900">{val}</dd>
                            </div>
                          ))}
                        </dl>
                      </section>

                      <section className="rounded-xl border border-slate-200 bg-white p-6 shadow-xs">
                        <h2 className="text-sm font-semibold text-slate-900">
                          {t('officerWorkload.statusHeading')}
                        </h2>
                        <dl className="mt-3 space-y-2 text-xs">
                          {Object.entries(data.status_breakdown).map(([statusKey, count]) => (
                            <div key={statusKey} className="flex items-center justify-between">
                              <dt className="text-slate-600">
                                {translateCanonicalStatus(tDynamic, statusKey, statusKey)}
                              </dt>
                              <dd className="font-mono font-semibold text-slate-900">{count}</dd>
                            </div>
                          ))}
                        </dl>
                      </section>
                    </div>
                  </>
                ) : null}
              </>
            ) : null}
          </>
        )}
      </main>
    </div>
  )
}

export function OfficerWorkloadDashboard() {
  return (
    <AccessibilityProvider>
      <LocaleProvider>
        <OfficerWorkloadDashboardContent />
      </LocaleProvider>
    </AccessibilityProvider>
  )
}
