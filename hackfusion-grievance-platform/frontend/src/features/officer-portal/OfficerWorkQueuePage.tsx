import React, { useCallback, useEffect, useId, useMemo, useState } from 'react'
import { AccessibilityProvider } from '../../accessibility/AccessibilityContext'
import { CitizenLoginPage } from '../public/AuthPages'
import { InlineNotice } from '../../components/ui'
import { WorkspaceShell } from '../../components/WorkspaceShell'
import { useAutoRefresh } from '../../hooks/useAutoRefresh'
import { resolveOfficerTrackingRef } from '../../routes/routeRegistry'
import { getOfficerNavItems } from './officerNav'
import { OfficerShellSkeleton } from './OfficerSkeleton'
import { LocaleProvider } from '../../i18n/LocaleContext'
import { translateCanonicalStatus, translatePriorityLevel } from '../../i18n/i18n'
import { useLocale } from '../../i18n/localeContextState'
import {
  processAuthCallbackAndRestoreSession,
  signOutAndRedirectToLogin,
  subscribeCitizenAuthState,
  type AuthActionError,
  type CitizenAuthSession,
} from '../../services/authService'
import {
  fetchOfficerGrievanceDetail,
  fetchOfficerWorkQueue,
  LokSunoApiError,
} from '../../services/loksunoApi'
import type { PriorityLevel } from '../../types/citizen'
import type {
  AssignmentFilterScope,
  OfficerQueueCaseCardItem,
  OfficerQueueFilters,
  OfficerWorkQueueResponse,
  QueueSortOption,
} from '../../types/officer'
import { fetchDepartmentStaff } from '../assignments/api'
import { BulkAssignmentPanel, type BulkOfficerOption } from '../bulk-assignment'
import { OfficerCaseWorkspace } from './OfficerCaseWorkspace'
import { OfficerQueueCard } from './OfficerQueueCard'

const PAGE_LIMIT = 20

const PRIORITY_TIERS: PriorityLevel[] = ['CRITICAL', 'HIGH', 'MEDIUM', 'LOW']

export type OfficerQueueViewMode = 'work_queue' | 'priority_queue'

function buildInitialFilters(viewMode: OfficerQueueViewMode): OfficerQueueFilters {
  const params =
    typeof window !== 'undefined' ? new URLSearchParams(window.location.search) : null
  const assignedParam = params?.get('assigned_scope')
  const assignedScope: AssignmentFilterScope =
    assignedParam === 'assigned_to_me' || assignedParam === 'unassigned' ? assignedParam : 'all'
  const priorityParam = params?.get('priority')
  const priority: PriorityLevel | '' =
    priorityParam === 'CRITICAL' ||
    priorityParam === 'HIGH' ||
    priorityParam === 'MEDIUM' ||
    priorityParam === 'LOW'
      ? priorityParam
      : ''

  return {
    department_id: params?.get('department_id') ?? '',
    status: params?.get('status') ?? '',
    category: params?.get('category') ?? '',
    subcategory: params?.get('subcategory') ?? '',
    jurisdiction_id: params?.get('jurisdiction_id') ?? '',
    assigned_scope: assignedScope,
    priority,
    date_from: params?.get('date_from') ?? '',
    date_to: params?.get('date_to') ?? '',
    search: '',
    sort: viewMode === 'priority_queue' ? 'priority_oldest' : 'newest',
    limit: PAGE_LIMIT,
    offset: 0,
  }
}

export interface OfficerWorkQueueContentProps {
  onOpenCase?: (item: OfficerQueueCaseCardItem) => void
  initialViewMode?: OfficerQueueViewMode
  initialTrackingRef?: string | null
}

export const OfficerWorkQueueContent: React.FC<OfficerWorkQueueContentProps> = ({
  onOpenCase,
  initialViewMode = 'work_queue',
  initialTrackingRef = null,
}) => {
  const { t, tDynamic } = useLocale()
  const baseId = useId()

  const viewMode: OfficerQueueViewMode = initialViewMode
  const [authSession, setAuthSession] = useState<CitizenAuthSession | null>(null)
  const [authChecking, setAuthChecking] = useState<boolean>(true)
  const [, setAuthCallbackError] = useState<AuthActionError | null>(null)

  const [filters, setFilters] = useState<OfficerQueueFilters>(() =>
    buildInitialFilters(initialViewMode),
  )
  const [searchDraft, setSearchDraft] = useState<string>('')
  const [queueData, setQueueData] = useState<OfficerWorkQueueResponse | null>(null)
  const [isLoading, setIsLoading] = useState<boolean>(false)
  const [accessDenied, setAccessDenied] = useState<boolean>(false)
  const [loadError, setLoadError] = useState<string | null>(null)
  const [selectedCase, setSelectedCase] = useState<OfficerQueueCaseCardItem | null>(null)
  const [targetTrackingRef, setTargetTrackingRef] = useState<string | null>(() => {
    if (initialTrackingRef) return initialTrackingRef
    if (typeof window === 'undefined') return null
    return resolveOfficerTrackingRef(window.location.pathname, window.location.search)
  })
  const [directCaseLoading, setDirectCaseLoading] = useState(false)
  const [directCaseError, setDirectCaseError] = useState<string | null>(null)
  const [showBulkAssign, setShowBulkAssign] = useState(false)
  const [bulkOfficers, setBulkOfficers] = useState<BulkOfficerOption[]>([])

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
        setQueueData(null)
        setAccessDenied(false)
        setLoadError(null)
        setSelectedCase(null)
      }
    })

    return () => {
      active = false
      unsubscribe()
    }
  }, [])

  const loadQueue = useCallback(
    async (silent = false) => {
      if (!silent) {
        setIsLoading(true)
        setLoadError(null)
        setAccessDenied(false)
      }
      try {
        const response = await fetchOfficerWorkQueue(filters)
        setQueueData(response)
      } catch (err) {
        if (!silent) {
          if (err instanceof LokSunoApiError && err.status === 403) {
            setAccessDenied(true)
            setQueueData(null)
          } else if (err instanceof LokSunoApiError && err.message) {
            setLoadError(err.message)
          } else {
            setLoadError(t('officerQueue.loadError'))
          }
        }
      } finally {
        if (!silent) {
          setIsLoading(false)
        }
      }
    },
    [filters, t],
  )

  useEffect(() => {
    if (!authSession?.isAuthenticated) return
    const timer = window.setTimeout(() => {
      void loadQueue()
    }, 0)
    return () => window.clearTimeout(timer)
  }, [authSession?.isAuthenticated, authSession?.userId, loadQueue])

  useAutoRefresh(
    () => loadQueue(true),
    Boolean(authSession?.isAuthenticated && !accessDenied),
    10000,
  )

  const uniqueCategories = useMemo(() => {
    const items = queueData?.filter_options.categories ?? []
    const seen = new Map<string, string>()
    for (const c of items) {
      if (!seen.has(c.category_name)) {
        seen.set(c.category_name, c.category_name)
      }
    }
    return Array.from(seen.values())
  }, [queueData])

  const availableSubcategories = useMemo(() => {
    const items = queueData?.filter_options.categories ?? []
    const selectedCategory = filters.category
    const subs = new Set<string>()
    for (const c of items) {
      if (!selectedCategory || c.category_name === selectedCategory) {
        subs.add(c.subcategory)
      }
    }
    return Array.from(subs)
  }, [filters.category, queueData])

  const updateFilter = <K extends keyof OfficerQueueFilters>(
    key: K,
    value: OfficerQueueFilters[K],
  ) => {
    setFilters((prev) => ({
      ...prev,
      [key]: value,
      ...(key === 'category' ? { subcategory: '' } : {}),
      offset: 0,
    }))
  }

  const handleResetFilters = () => {
    setSearchDraft('')
    setFilters(buildInitialFilters(viewMode))
  }

  useEffect(() => {
    if (typeof window === 'undefined') return
    const syncRefFromUrl = () => {
      const nextRef = resolveOfficerTrackingRef(window.location.pathname, window.location.search)
      setTargetTrackingRef(nextRef)
      if (!nextRef) {
        setSelectedCase(null)
        setDirectCaseError(null)
      }
    }
    window.addEventListener('popstate', syncRefFromUrl)
    return () => window.removeEventListener('popstate', syncRefFromUrl)
  }, [])

  useEffect(() => {
    if (!authSession?.isAuthenticated || !targetTrackingRef) return
    if (
      selectedCase &&
      (selectedCase.tracking_ref === targetTrackingRef || selectedCase.id === targetTrackingRef)
    ) {
      return
    }
    let active = true
    const timer = window.setTimeout(() => {
      if (!active) return
      const existing = queueData?.items.find(
        (item) => item.tracking_ref === targetTrackingRef || item.id === targetTrackingRef,
      )
      if (existing) {
        setDirectCaseError(null)
        setSelectedCase(existing)
        return
      }
      setDirectCaseLoading(true)
      setDirectCaseError(null)
      void fetchOfficerGrievanceDetail(targetTrackingRef, authSession.userId ?? undefined)
        .then((loadedCase) => {
          if (!active) return
          setSelectedCase(loadedCase)
        })
        .catch((err) => {
          if (!active) return
          if (err instanceof LokSunoApiError) {
            setDirectCaseError(err.message)
          } else {
            setDirectCaseError('Unable to load the requested grievance case.')
          }
        })
        .finally(() => {
          if (active) setDirectCaseLoading(false)
        })
    }, 0)
    return () => {
      active = false
      window.clearTimeout(timer)
    }
  }, [authSession?.isAuthenticated, authSession?.userId, queueData?.items, selectedCase, targetTrackingRef])

  const handleOpenCase = (item: OfficerQueueCaseCardItem) => {
    if (onOpenCase) {
      onOpenCase(item)
      return
    }
    setDirectCaseError(null)
    setSelectedCase(item)
    setTargetTrackingRef(item.tracking_ref)
    if (
      typeof window !== 'undefined' &&
      window.history?.pushState &&
      window.location.pathname.startsWith('/officer')
    ) {
      const targetUrl = `/officer/grievances/${encodeURIComponent(item.tracking_ref)}`
      if (window.location.pathname !== targetUrl) {
        window.history.pushState({}, '', targetUrl)
      }
    }
  }

  const handleCloseCaseWorkspace = () => {
    setSelectedCase(null)
    setTargetTrackingRef(null)
    setDirectCaseError(null)
    if (typeof window !== 'undefined' && window.history?.pushState) {
      const currentPath = window.location.pathname
      const params = new URLSearchParams(window.location.search)
      if (currentPath.startsWith('/officer/grievances/') || params.has('trackingRef') || params.has('ref')) {
        params.delete('trackingRef')
        params.delete('ref')
        const nextPath = currentPath.startsWith('/officer/grievances/') ? '/officer/grievances' : currentPath
        const nextQs = params.toString()
        window.history.pushState({}, '', nextQs ? `${nextPath}?${nextQs}` : nextPath)
      }
    }
  }

  if (authChecking) {
    return <OfficerShellSkeleton label={t('officerQueue.loading')} activePath="/officer" />
  }

  if (!authSession?.isAuthenticated) {
    return (
      <div className="min-h-screen bg-[var(--ls-surface-paper)]">
        <div className="mx-auto max-w-md px-4 pt-6 text-center text-xs text-[var(--ls-muted)]">
          {t('officerQueue.authNotice')}
        </div>
        <CitizenLoginPage initialMode="officer" />
      </div>
    )
  }

  const startIndex = queueData && queueData.total_count > 0 ? queueData.offset + 1 : 0
  const endIndex = queueData ? queueData.offset + queueData.items.length : 0

  const handleToggleBulkAssign = () => {
    const next = !showBulkAssign
    setShowBulkAssign(next)
    const firstDept = queueData?.permitted_departments[0]?.department_id
    if (next && firstDept && bulkOfficers.length === 0) {
      void fetchDepartmentStaff(firstDept)
        .then((res) => {
          setBulkOfficers(
            res.staff.map((s) => ({
              userId: s.user_id,
              label: s.display_name || s.role,
            })),
          )
        })
        .catch(() => setBulkOfficers([]))
    }
  }

  const activeNavPath =
    viewMode === 'priority_queue'
      ? '/officer/priority'
      : typeof window !== 'undefined' && window.location.pathname.startsWith('/officer/grievances')
        ? '/officer/grievances'
        : '/officer'

  return (
    <WorkspaceShell
      workspaceLabel="OFFICER WORKSPACE"
      breadcrumb="LOKSUNO / OFFICER"
      title={viewMode === 'priority_queue' ? 'SLA & Priority Queue' : 'Officer Work Queue'}
      subtitle={t('officerQueue.subtitle')}
      navItems={getOfficerNavItems(activeNavPath)}
      userLabel={authSession.email}
      onSignOut={() => void signOutAndRedirectToLogin()}
      helpHref="/help"
    >
      <div className="space-y-6">
        {directCaseLoading ? (
          <InlineNotice
            tone="info"
            title="Loading requested grievance case"
            description={`Fetching server-authorized case record for ${targetTrackingRef ?? ''}...`}
          />
        ) : null}

        {directCaseError ? (
          <InlineNotice
            tone="danger"
            title="Unable to open grievance case"
            description={directCaseError}
            onDismiss={handleCloseCaseWorkspace}
          />
        ) : null}

        {accessDenied ? (
          <section
            role="alert"
            className="rounded-lg border border-red-200 bg-red-50 p-6 shadow-xs"
          >
            <h2 className="text-base font-semibold text-red-900">
              {t('officerQueue.accessDeniedHeading')}
            </h2>
            <p className="mt-1.5 text-sm text-red-800">{t('officerQueue.accessDeniedBody')}</p>
          </section>
        ) : (
          <>
            <section className="rounded-lg border border-[var(--ls-border)] bg-white p-6 shadow-xs">
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div>
                  <h2 className="text-lg font-semibold text-[var(--ls-ink)]">
                    {viewMode === 'priority_queue'
                      ? t('officerPriority.heading')
                      : t('officerQueue.heading')}
                  </h2>
                  {viewMode === 'priority_queue' ? (
                    <p className="mt-1 text-xs text-[var(--ls-muted)]">{t('officerPriority.subheading')}</p>
                  ) : null}
                  {queueData ? (
                    <p className="mt-1 text-xs text-[var(--ls-muted)]">
                      {t('officerQueue.scopeSummary', {
                        departments: queueData.permitted_departments
                          .map((d) => d.department_name)
                          .join(', '),
                        roles: queueData.staff_roles.join(', '),
                      })}
                    </p>
                  ) : null}
                </div>
                <button
                  type="button"
                  onClick={handleResetFilters}
                  className="rounded-md border border-[var(--ls-border)] bg-white px-3 py-1.5 text-xs font-medium text-[var(--ls-ink)] hover:bg-[var(--ls-surface-paper)]"
                >
                  {t('officerQueue.resetFilters')}
                </button>
              </div>

              <div
                className="mt-4 flex flex-wrap items-center gap-2"
                role="group"
                aria-label="Assignment quick scope"
              >
                {(
                  [
                    ['all', t('officerQueue.assignmentAll')],
                    ['assigned_to_me', t('officerQueue.assignmentMine')],
                    ['unassigned', t('officerQueue.assignmentUnassigned')],
                  ] as Array<[AssignmentFilterScope, string]>
                ).map(([scopeKey, scopeLabel]) => {
                  const activeScope = (filters.assigned_scope ?? 'all') === scopeKey
                  return (
                    <button
                      key={scopeKey}
                      type="button"
                      aria-pressed={activeScope}
                      onClick={() => updateFilter('assigned_scope', scopeKey)}
                      className={`rounded-md px-3 py-1.5 text-xs font-medium transition-colors ${
                        activeScope
                          ? 'bg-[#14213d] text-white'
                          : 'border border-[var(--ls-border)] bg-white text-[var(--ls-ink)] hover:bg-[var(--ls-surface-paper)]'
                      }`}
                    >
                      {scopeLabel}
                    </button>
                  )
                })}
              </div>

              <form
                aria-label={t('officerQueue.filtersAriaLabel')}
                onSubmit={(e) => {
                  e.preventDefault()
                  updateFilter('search', searchDraft)
                }}
                className="mt-5 grid grid-cols-1 gap-3 border-t border-[var(--ls-border)] pt-4 sm:grid-cols-2 lg:grid-cols-4"
              >
                <div className="sm:col-span-2">
                  <label
                    htmlFor={`${baseId}-search`}
                    className="block text-xs font-medium text-[var(--ls-ink)]"
                  >
                    {t('officerQueue.searchLabel')}
                  </label>
                  <div className="mt-1 flex gap-2">
                    <input
                      id={`${baseId}-search`}
                      type="text"
                      value={searchDraft}
                      onChange={(e) => setSearchDraft(e.target.value)}
                      placeholder={t('officerQueue.searchPlaceholder')}
                      className="w-full rounded-md border border-[var(--ls-border)] bg-white px-3 py-1.5 text-xs text-[var(--ls-ink)]"
                    />
                    <button
                      type="submit"
                      className="rounded-md bg-[var(--ls-brand-800)] px-3 py-1.5 text-xs font-medium text-white hover:bg-[var(--ls-brand-700)]"
                    >
                      {t('officerQueue.applySearch')}
                    </button>
                  </div>
                </div>

                <div>
                  <label
                    htmlFor={`${baseId}-dept`}
                    className="block text-xs font-medium text-[var(--ls-ink)]"
                  >
                    {t('officerQueue.departmentLabel')}
                  </label>
                  <select
                    id={`${baseId}-dept`}
                    value={filters.department_id ?? ''}
                    onChange={(e) => updateFilter('department_id', e.target.value)}
                    className="mt-1 w-full rounded-md border border-[var(--ls-border)] bg-white px-2.5 py-1.5 text-xs text-[var(--ls-ink)]"
                  >
                    <option value="">{t('officerQueue.allDepartments')}</option>
                    {(queueData?.filter_options.departments ?? []).map((dept) => (
                      <option key={`${dept.department_id}-${dept.role}`} value={dept.department_id}>
                        {dept.department_name}
                      </option>
                    ))}
                  </select>
                </div>

                <div>
                  <label
                    htmlFor={`${baseId}-status`}
                    className="block text-xs font-medium text-[var(--ls-ink)]"
                  >
                    {t('officerQueue.statusLabel')}
                  </label>
                  <select
                    id={`${baseId}-status`}
                    value={filters.status ?? ''}
                    onChange={(e) => updateFilter('status', e.target.value)}
                    className="mt-1 w-full rounded-md border border-[var(--ls-border)] bg-white px-2.5 py-1.5 text-xs text-[var(--ls-ink)]"
                  >
                    <option value="">{t('officerQueue.allStatuses')}</option>
                    {(queueData?.filter_options.statuses ?? []).map((st) => (
                      <option key={st} value={st}>
                        {translateCanonicalStatus(tDynamic, st, st)}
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
                    value={filters.category ?? ''}
                    onChange={(e) => updateFilter('category', e.target.value)}
                    className="mt-1 w-full rounded-md border border-[var(--ls-border)] bg-white px-2.5 py-1.5 text-xs text-[var(--ls-ink)]"
                  >
                    <option value="">{t('officerQueue.allCategories')}</option>
                    {uniqueCategories.map((catName) => (
                      <option key={catName} value={catName}>
                        {catName}
                      </option>
                    ))}
                  </select>
                </div>

                <div>
                  <label
                    htmlFor={`${baseId}-subcategory`}
                    className="block text-xs font-medium text-[var(--ls-ink)]"
                  >
                    {t('officerQueue.subcategoryLabel')}
                  </label>
                  <select
                    id={`${baseId}-subcategory`}
                    value={filters.subcategory ?? ''}
                    onChange={(e) => updateFilter('subcategory', e.target.value)}
                    className="mt-1 w-full rounded-md border border-[var(--ls-border)] bg-white px-2.5 py-1.5 text-xs text-[var(--ls-ink)]"
                  >
                    <option value="">{t('officerQueue.allSubcategories')}</option>
                    {availableSubcategories.map((sub) => (
                      <option key={sub} value={sub}>
                        {sub}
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
                    value={filters.jurisdiction_id ?? ''}
                    onChange={(e) => updateFilter('jurisdiction_id', e.target.value)}
                    className="mt-1 w-full rounded-md border border-[var(--ls-border)] bg-white px-2.5 py-1.5 text-xs text-[var(--ls-ink)]"
                  >
                    <option value="">{t('officerQueue.allJurisdictions')}</option>
                    {(queueData?.filter_options.jurisdictions ?? []).map((jur) => (
                      <option key={jur.id} value={jur.id}>
                        {jur.name}
                      </option>
                    ))}
                  </select>
                </div>

                <div>
                  <label
                    htmlFor={`${baseId}-assignment`}
                    className="block text-xs font-medium text-[var(--ls-ink)]"
                  >
                    {t('officerQueue.assignmentLabel')}
                  </label>
                  <select
                    id={`${baseId}-assignment`}
                    value={filters.assigned_scope ?? 'all'}
                    onChange={(e) =>
                      updateFilter('assigned_scope', e.target.value as AssignmentFilterScope)
                    }
                    className="mt-1 w-full rounded-md border border-[var(--ls-border)] bg-white px-2.5 py-1.5 text-xs text-[var(--ls-ink)]"
                  >
                    <option value="all">{t('officerQueue.assignmentAll')}</option>
                    <option value="assigned_to_me">{t('officerQueue.assignmentMine')}</option>
                    <option value="unassigned">{t('officerQueue.assignmentUnassigned')}</option>
                  </select>
                </div>

                <div>
                  <label
                    htmlFor={`${baseId}-priority`}
                    className="block text-xs font-medium text-[var(--ls-ink)]"
                  >
                    {t('officerQueue.priorityLabel')}
                  </label>
                  <select
                    id={`${baseId}-priority`}
                    value={filters.priority ?? ''}
                    onChange={(e) =>
                      updateFilter('priority', e.target.value as PriorityLevel | '')
                    }
                    className="mt-1 w-full rounded-md border border-[var(--ls-border)] bg-white px-2.5 py-1.5 text-xs text-[var(--ls-ink)]"
                  >
                    <option value="">{t('officerQueue.allPriorities')}</option>
                    {(queueData?.filter_options.priorities ?? []).map((p) => (
                      <option key={p} value={p}>
                        {translatePriorityLevel(tDynamic, p)}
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
                    value={filters.date_from ?? ''}
                    onChange={(e) => updateFilter('date_from', e.target.value)}
                    className="mt-1 w-full rounded-md border border-[var(--ls-border)] bg-white px-2.5 py-1.5 text-xs text-[var(--ls-ink)]"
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
                    value={filters.date_to ?? ''}
                    onChange={(e) => updateFilter('date_to', e.target.value)}
                    className="mt-1 w-full rounded-md border border-[var(--ls-border)] bg-white px-2.5 py-1.5 text-xs text-[var(--ls-ink)]"
                  />
                </div>

                <div>
                  <label
                    htmlFor={`${baseId}-sort`}
                    className="block text-xs font-medium text-[var(--ls-ink)]"
                  >
                    {t('officerQueue.sortLabel')}
                  </label>
                  <select
                    id={`${baseId}-sort`}
                    value={filters.sort ?? (viewMode === 'priority_queue' ? 'priority_oldest' : 'newest')}
                    onChange={(e) => updateFilter('sort', e.target.value as QueueSortOption)}
                    className="mt-1 w-full rounded-md border border-[var(--ls-border)] bg-white px-2.5 py-1.5 text-xs text-[var(--ls-ink)]"
                  >
                    {viewMode === 'priority_queue' ? (
                      <>
                        <option value="priority_oldest">
                          {t('officerPriority.sortPriorityOldest')}
                        </option>
                        <option value="priority_newest">
                          {t('officerPriority.sortPriorityNewest')}
                        </option>
                        <option value="priority_recently_updated">
                          {t('officerPriority.sortPriorityRecent')}
                        </option>
                        <option value="priority_sla_due">
                          {t('officerPriority.sortPrioritySla')}
                        </option>
                      </>
                    ) : null}
                    <option value="newest">{t('officerQueue.sortNewest')}</option>
                    <option value="oldest">{t('officerQueue.sortOldest')}</option>
                    <option value="recently_updated">
                      {t('officerQueue.sortRecentlyUpdated')}
                    </option>
                  </select>
                </div>
              </form>
            </section>

            {viewMode === 'priority_queue' && queueData ? (
              <section aria-label={t('officerPriority.heading')} className="space-y-3">
                <div className="grid grid-cols-2 gap-3 sm:grid-cols-5">
                  {(
                    [
                      { key: '' as const, count: queueData.priority_counts?.total ?? queueData.total_count, label: t('officerPriority.summaryAll') },
                      { key: 'CRITICAL' as const, count: queueData.priority_counts?.critical ?? queueData.items.filter((i) => i.priority === 'CRITICAL').length, label: translatePriorityLevel(tDynamic, 'CRITICAL') },
                      { key: 'HIGH' as const, count: queueData.priority_counts?.high ?? queueData.items.filter((i) => i.priority === 'HIGH').length, label: translatePriorityLevel(tDynamic, 'HIGH') },
                      { key: 'MEDIUM' as const, count: queueData.priority_counts?.medium ?? queueData.items.filter((i) => i.priority === 'MEDIUM').length, label: translatePriorityLevel(tDynamic, 'MEDIUM') },
                      { key: 'LOW' as const, count: queueData.priority_counts?.low ?? queueData.items.filter((i) => i.priority === 'LOW').length, label: translatePriorityLevel(tDynamic, 'LOW') },
                    ] as const
                  ).map((summary) => {
                    const active = (filters.priority ?? '') === summary.key
                    return (
                      <button
                        key={summary.key || 'ALL'}
                        type="button"
                        aria-pressed={active}
                        onClick={() => updateFilter('priority', summary.key)}
                        className={`rounded-lg border p-3.5 text-left transition-colors ${
                          active
                            ? 'border-[var(--ls-brand-800)] bg-[var(--ls-brand-100)] text-[var(--ls-ink)]'
                            : 'border-[var(--ls-border)] bg-white text-[var(--ls-ink)] hover:bg-[var(--ls-surface-paper)]'
                        }`}
                      >
                        <span className="block text-xs font-medium text-[var(--ls-muted)]">
                          {summary.label}
                        </span>
                        <span className="mt-1 block font-mono text-lg font-semibold text-[var(--ls-ink)]">
                          {summary.count}
                        </span>
                      </button>
                    )
                  })}
                </div>
                <p className="text-xs text-[var(--ls-muted)]">{t('officerPriority.slaSeparationNote')}</p>
              </section>
            ) : null}

            {loadError ? (
              <div
                role="alert"
                className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-red-200 bg-red-50 p-4 text-xs text-red-900"
              >
                <span>{loadError}</span>
                <button
                  type="button"
                  onClick={() => void loadQueue()}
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
                aria-label={t('officerQueue.loading')}
                className="rounded-lg border border-[#e5e5e5] bg-white p-5 shadow-xs space-y-4 animate-pulse"
              >
                {[0, 1, 2, 3].map((row) => (
                  <div key={row} className="flex items-center justify-between gap-4 border-b border-[#e5e5e5] pb-4 last:border-b-0 last:pb-0">
                    <div className="space-y-2 flex-1">
                      <div className="h-4 w-52 rounded bg-[#e5e5e5]" />
                      <div className="h-3 w-80 max-w-full rounded bg-[#e5e5e5]" />
                    </div>
                    <div className="h-6 w-24 rounded-full bg-[#14213d]/15" />
                  </div>
                ))}
                <span className="sr-only">{t('officerQueue.loading')}</span>
              </div>
            ) : null}

            {!isLoading && !loadError && queueData && queueData.items.length === 0 ? (
              <section className="rounded-lg border border-dashed border-[var(--ls-border)] bg-white p-8 text-center shadow-xs">
                <h2 className="text-sm font-semibold text-[var(--ls-ink)]">
                  {t('officerQueue.emptyTitle')}
                </h2>
                <p className="mt-1 text-xs text-[var(--ls-muted)]">{t('officerQueue.emptyBody')}</p>
              </section>
            ) : null}

            {!isLoading && queueData && queueData.items.length > 0 ? (
              <section className="space-y-4">
                <div className="flex flex-wrap items-center justify-end gap-2">
                  <button
                    type="button"
                    onClick={handleToggleBulkAssign}
                    className="rounded-md border border-[var(--ls-border)] bg-white px-3 py-1.5 text-xs font-semibold text-[var(--ls-ink)] hover:bg-[var(--ls-surface-paper)]"
                  >
                    {showBulkAssign ? 'Hide Bulk Assign (O9)' : 'Bulk Assign Cases (O9)'}
                  </button>
                </div>

                {showBulkAssign && (
                  <BulkAssignmentPanel
                    candidates={queueData.items.map((c) => ({
                      id: c.id,
                      trackingRef: c.tracking_ref,
                      title: c.title,
                    }))}
                    officers={bulkOfficers}
                    onCompleted={() => void loadQueue()}
                  />
                )}
                {viewMode === 'priority_queue' ? (
                  <div className="space-y-5">
                    {(filters.priority
                      ? [filters.priority]
                      : [
                          ...PRIORITY_TIERS,
                          ...(queueData.items.some((i) => !i.priority) ? (['UNSPECIFIED'] as const) : []),
                        ]
                    ).map((tier) => {
                      const tierItems =
                        tier === 'UNSPECIFIED'
                          ? queueData.items.filter((i) => !i.priority)
                          : queueData.items.filter((i) => i.priority === tier)
                      const tierLabel =
                        tier === 'UNSPECIFIED'
                          ? t('officerPriority.unspecifiedTier')
                          : translatePriorityLevel(tDynamic, tier)
                      return (
                        <section
                          key={tier}
                          aria-labelledby={`${baseId}-tier-${tier}`}
                          className="space-y-3"
                        >
                          <h2
                            id={`${baseId}-tier-${tier}`}
                            className="text-sm font-semibold text-[var(--ls-ink)]"
                          >
                            {t('officerPriority.summaryTierLabel', {
                              tier: tierLabel,
                              count: tierItems.length,
                            })}
                          </h2>
                          {tierItems.length === 0 ? (
                            <p className="rounded-lg border border-dashed border-[var(--ls-border)] bg-white p-4 text-xs text-[var(--ls-muted)]">
                              {t('officerPriority.tierGroupEmpty')}
                            </p>
                          ) : (
                            <ul className="space-y-3">
                              {tierItems.map((item) => (
                                <OfficerQueueCard
                                  key={item.id}
                                  item={item}
                                  onOpenCase={handleOpenCase}
                                  headingLevel={3}
                                />
                              ))}
                            </ul>
                          )}
                        </section>
                      )
                    })}
                  </div>
                ) : (
                  <ul className="space-y-3">
                    {queueData.items.map((item) => (
                      <OfficerQueueCard key={item.id} item={item} onOpenCase={handleOpenCase} />
                    ))}
                  </ul>
                )}

                <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-[var(--ls-border)] bg-white px-4 py-3 text-xs text-[var(--ls-ink)] shadow-xs">
                  <span>
                    {t('officerQueue.paginationRange', {
                      start: startIndex,
                      end: endIndex,
                      total: queueData.total_count,
                    })}
                  </span>
                  <div className="flex gap-2">
                    <button
                      type="button"
                      disabled={queueData.offset <= 0}
                      onClick={() =>
                        setFilters((prev) => ({
                          ...prev,
                          offset: Math.max(0, (prev.offset ?? 0) - PAGE_LIMIT),
                        }))
                      }
                      className="rounded-md border border-[var(--ls-border)] bg-white px-3 py-1.5 text-xs font-medium text-[var(--ls-ink)] hover:bg-[var(--ls-surface-paper)] disabled:opacity-50"
                    >
                      {t('officerQueue.prevPage')}
                    </button>
                    <button
                      type="button"
                      disabled={!queueData.has_more}
                      onClick={() =>
                        setFilters((prev) => ({
                          ...prev,
                          offset: (prev.offset ?? 0) + PAGE_LIMIT,
                        }))
                      }
                      className="rounded-md border border-[var(--ls-border)] bg-white px-3 py-1.5 text-xs font-medium text-[var(--ls-ink)] hover:bg-[var(--ls-surface-paper)] disabled:opacity-50"
                    >
                      {t('officerQueue.nextPage')}
                    </button>
                  </div>
                </div>
              </section>
            ) : null}

            {selectedCase ? (
              <OfficerCaseWorkspace
                item={selectedCase}
                onClose={handleCloseCaseWorkspace}
                onCaseUpdated={() => void loadQueue()}
              />
            ) : null}
          </>
        )}
      </div>
    </WorkspaceShell>
  )
}

export function OfficerWorkQueuePage({
  onOpenCase,
  initialViewMode = 'work_queue',
  initialTrackingRef = null,
}: OfficerWorkQueueContentProps) {
  return (
    <AccessibilityProvider>
      <LocaleProvider>
        <OfficerWorkQueueContent
          onOpenCase={onOpenCase}
          initialViewMode={initialViewMode}
          initialTrackingRef={initialTrackingRef}
        />
      </LocaleProvider>
    </AccessibilityProvider>
  )
}
