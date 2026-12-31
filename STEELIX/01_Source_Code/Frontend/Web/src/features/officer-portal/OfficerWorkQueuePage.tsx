import React, { useCallback, useContext, useEffect, useId, useMemo, useRef, useState } from 'react'
import { AccessibilityProvider } from '../../accessibility/AccessibilityContext'
import {
  Button,
  InlineNotice,
  Popover,
} from '../../components/ui'
import { WorkspaceShell } from '../../components/WorkspaceShell'
import { useAutoRefresh } from '../../hooks/useAutoRefresh'
import { LocaleProvider } from '../../i18n/LocaleContext'
import { translateCanonicalStatus, translatePriorityLevel } from '../../i18n/i18n'
import { useLocale } from '../../i18n/localeContextState'
import { resolveOfficerTrackingRef } from '../../routes/routeRegistry'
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
import { StaffScopeContext } from '../../services/staffScopeContext'
import type { PriorityLevel } from '../../types/citizen'
import type {
  AssignmentFilterScope,
  OfficerQueueCaseCardItem,
  OfficerQueueFilters,
  OfficerWorkQueueResponse,
  QueueSlaState,
  QueueSortOption,
} from '../../types/officer'
import { fetchDepartmentStaff } from '../assignments/api'
import { BulkAssignmentPanel, type BulkOfficerOption } from '../bulk-assignment'
import { CitizenLoginPage } from '../public/AuthPages'
import { isOverdue } from './caseDates'
import { OfficerCaseWorkspace } from './OfficerCaseWorkspace'
import { getAgenticNavItems, getOfficerNavItems, getOfficerUserMenuItems } from './officerNav'
import {
  loadOfficerWorkspacePrefs,
  loadPersistedInboxState,
  saveOfficerWorkspacePrefs,
  savePersistedInboxState,
  type OfficerWorkspacePrefs,
} from './officerPrefs'
import {
  formatCompactLocation,
  getPriorityDotClass,
  getQueueNextStepKey,
  getWorkflowLabel,
  splitCaseDateParts,
} from './officerQueueHelpers'
import {
  IconCalendar,
  IconChevronRight,
  IconList,
  IconMapPin,
  IconMonitor,
  IconSearch,
  IconSliders,
  IconUserPlus,
  NextStepBadge,
} from './officerQueueVisuals'
import { StepTrack, TimeLeftBar } from './officerVisuals'
import { caseStep, hoursUntil, VISUAL_COLORS } from './officerVisualTokens'
import { OfficerShellSkeleton } from './OfficerSkeleton'
import { OfficerWorkloadCalendar } from './OfficerWorkloadCalendar'

const PRIORITY_TIERS: PriorityLevel[] = ['CRITICAL', 'HIGH', 'MEDIUM', 'LOW']

export type OfficerQueueViewMode = 'work_queue' | 'priority_queue'
type QueueScopeOption = 'all' | 'assigned_to_me' | 'action_required' | 'unassigned' | 'overdue' | 'priority' | 'due_soon'
type QueueLayoutMode = 'list' | 'calendar'

function buildInitialFilters(
  viewMode: OfficerQueueViewMode,
  prefs: OfficerWorkspacePrefs,
): OfficerQueueFilters {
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

  const effectivePriorityMode =
    viewMode === 'priority_queue' ||
    params?.get('view') === 'priority' ||
    params?.get('view') === 'sla'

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
    search: params?.get('q') ?? '',
    sort: effectivePriorityMode ? 'priority_sla_due' : 'newest',
    limit: prefs.pageSize,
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
  const { t, tDynamic, language } = useLocale()
  const baseId = useId()
  const outerStaffScope = useContext(StaffScopeContext)
  const listScrollContainerRef = useRef<HTMLDivElement | null>(null)
  const savedScrollYRef = useRef<number>(0)

  const [authSession, setAuthSession] = useState<CitizenAuthSession | null>(null)
  const [authChecking, setAuthChecking] = useState<boolean>(true)
  const [, setAuthCallbackError] = useState<AuthActionError | null>(null)

  const [prefs, setPrefs] = useState<OfficerWorkspacePrefs>(() => loadOfficerWorkspacePrefs(null))
  const [filters, setFilters] = useState<OfficerQueueFilters>(() =>
    buildInitialFilters(initialViewMode, loadOfficerWorkspacePrefs(null)),
  )
  const [searchDraft, setSearchDraft] = useState<string>(() => filters.search ?? '')
  const [layoutMode, setLayoutMode] = useState<QueueLayoutMode>(() => {
    if (typeof window === 'undefined') return 'list'
    const p = new URLSearchParams(window.location.search)
    return p.get('layout') === 'calendar' || window.location.pathname.startsWith('/officer/calendar')
      ? 'calendar'
      : 'list'
  })
  const [isAgenticMode, setIsAgenticMode] = useState<boolean>(() => {
    if (typeof window === 'undefined') return false
    return new URLSearchParams(window.location.search).get('mode') === 'agentic'
  })
  const [scopeTab, setScopeTab] = useState<QueueScopeOption>(() => {
    if (initialViewMode === 'priority_queue') return 'priority'
    if (typeof window === 'undefined') return 'all'
    const p = new URLSearchParams(window.location.search)
    const v = (p.get('view') ?? '').toLowerCase()
    if (v === 'priority' || v === 'sla' || window.location.pathname.startsWith('/officer/priority') || window.location.pathname.startsWith('/officer/sla')) {
      return 'priority'
    }
    const a = p.get('assigned_scope')
    if (a === 'assigned_to_me' || a === 'unassigned') return a
    return 'all'
  })

  const [queueData, setQueueData] = useState<OfficerWorkQueueResponse | null>(null)
  const [queueMeta, setQueueMeta] = useState<OfficerWorkQueueResponse | null>(null)
  const [isLoading, setIsLoading] = useState<boolean>(false)
  const [accessDenied, setAccessDenied] = useState<boolean>(false)
  const [loadError, setLoadError] = useState<string | null>(null)
  const [loadErrorStatus, setLoadErrorStatus] = useState<number | null>(null)
  const [selectedCase, setSelectedCase] = useState<OfficerQueueCaseCardItem | null>(null)
  const [targetTrackingRef, setTargetTrackingRef] = useState<string | null>(() => {
    if (initialTrackingRef) return initialTrackingRef
    if (typeof window === 'undefined') return null
    // Only the address opens a case. The list address always shows the full list.
    return resolveOfficerTrackingRef(window.location.pathname, window.location.search)
  })
  const [directCaseLoading, setDirectCaseLoading] = useState(false)
  const [directCaseError, setDirectCaseError] = useState<string | null>(null)
  const [directLoadedForRef, setDirectLoadedForRef] = useState<string | null>(null)
  const directCaseSeqRef = useRef(0)
  const authEpochRef = useRef(0)
  const authUserIdRef = useRef<string | null>(null)
  const foregroundSeqRef = useRef(0)
  const pollingSeqRef = useRef(0)
  const foregroundInFlightRef = useRef(false)
  const foregroundAbortRef = useRef<AbortController | null>(null)
  const pollingAbortRef = useRef<AbortController | null>(null)
  const [showBulkAssign, setShowBulkAssign] = useState(false)
  const [bulkOfficers, setBulkOfficers] = useState<BulkOfficerOption[]>([])
  const [selectedRowIds, setSelectedRowIds] = useState<string[]>([])
  const [tabCounts, setTabCounts] = useState<{
    department: number | null
    myCases: number | null
    actionRequired: number | null
    unassigned: number | null
    overdue: number | null
  }>({
    department: null,
    myCases: null,
    actionRequired: null,
    unassigned: null,
    overdue: null,
  })

  const abortQueueRequests = useCallback(() => {
    pollingAbortRef.current?.abort()
    pollingAbortRef.current = null
    pollingSeqRef.current += 1
    foregroundAbortRef.current?.abort()
    foregroundAbortRef.current = null
    foregroundSeqRef.current += 1
    foregroundInFlightRef.current = false
  }, [])

  const clearPrivilegedStateOnAuthLoss = useCallback(() => {
    authEpochRef.current += 1
    directCaseSeqRef.current += 1
    abortQueueRequests()
    if (authUserIdRef.current) {
      savePersistedInboxState(authUserIdRef.current, {})
    }
    setIsLoading(false)
    setQueueData(null)
    setQueueMeta(null)
    setSelectedCase(null)
    setTargetTrackingRef(null)
    setDirectCaseLoading(false)
    setDirectLoadedForRef(null)
    setDirectCaseError(null)
  }, [abortQueueRequests])

  useEffect(() => {
    let active = true
    void processAuthCallbackAndRestoreSession().then((res) => {
      if (!active) return
      const nextUserId = res.session?.userId ?? null
      if (authUserIdRef.current !== nextUserId) {
        authEpochRef.current += 1
        authUserIdRef.current = nextUserId
      }
      setAuthSession(res.session)
      if (res.session?.userId) {
        const userPrefs = loadOfficerWorkspacePrefs(res.session.userId)
        setPrefs(userPrefs)
        const saved = loadPersistedInboxState(res.session.userId)
        setFilters((prev) => ({
          ...prev,
          limit: userPrefs.pageSize,
          ...(saved && !prev.search && !prev.status && !prev.department_id
            ? {
                search: saved.search ?? prev.search,
                status: saved.status ?? prev.status,
                department_id: saved.department_id ?? prev.department_id,
                category: saved.category ?? prev.category,
                subcategory: saved.subcategory ?? prev.subcategory,
                jurisdiction_id: saved.jurisdiction_id ?? prev.jurisdiction_id,
                priority: (saved.priority as PriorityLevel | '') ?? prev.priority,
                sort: (saved.sort as QueueSortOption) ?? prev.sort,
              }
            : {}),
        }))
        if (saved?.search) {
          setSearchDraft((cur) => cur || saved.search || '')
        }
      }
      if (res.callbackOutcome === 'error' && res.error) {
        setAuthCallbackError(res.error)
      }
      setAuthChecking(false)
    })

    const unsubscribe = subscribeCitizenAuthState((nextSession) => {
      if (!active) return
      const nextUserId = nextSession?.userId ?? null
      const userChanged = authUserIdRef.current !== null && authUserIdRef.current !== nextUserId
      authUserIdRef.current = nextUserId
      setAuthSession(nextSession)
      if (!nextSession || userChanged) {
        clearPrivilegedStateOnAuthLoss()
        setAccessDenied(false)
        setLoadError(null)
        setLoadErrorStatus(null)
      }
      if (nextSession?.userId) {
        const userPrefs = loadOfficerWorkspacePrefs(nextSession.userId)
        setPrefs(userPrefs)
        setFilters((prev) => ({ ...prev, limit: userPrefs.pageSize }))
      }
    })

    return () => {
      active = false
      unsubscribe()
    }
  }, [clearPrivilegedStateOnAuthLoss])

  useEffect(() => {
    return () => {
      authEpochRef.current += 1
      directCaseSeqRef.current += 1
      abortQueueRequests()
    }
  }, [abortQueueRequests])

  const scopeSource = queueData ?? queueMeta

  const isAdmin = useMemo(() => {
    if (outerStaffScope) return outerStaffScope.isAdmin
    const roles = scopeSource?.staff_roles ?? []
    return roles.some((r) => ['admin', 'platform_admin'].includes(r.toLowerCase()))
  }, [outerStaffScope, scopeSource?.staff_roles])

  const effectiveStaffScope = useMemo(() => {
    if (outerStaffScope) return outerStaffScope
    if (!scopeSource) return null
    return {
      actorUserId: scopeSource.actor_user_id,
      primaryRole: (isAdmin ? 'admin' : 'officer') as 'admin' | 'officer',
      isAdmin,
      assignments: scopeSource.permitted_departments.map((d) => ({
        assignment_id: `${d.department_id}:${d.jurisdiction_id ?? 'all'}`,
        role: (d.role.toLowerCase() === 'admin' ? 'admin' : 'officer') as 'officer' | 'admin',
        department_id: d.department_id,
        department_code: d.department_code,
        department_name: d.department_name,
        jurisdiction_id: d.jurisdiction_id,
        jurisdiction_name: d.jurisdiction_name,
        is_active: true,
      })),
      permittedDepartments: scopeSource.permitted_departments,
    }
  }, [outerStaffScope, scopeSource, isAdmin])

  const updateTabCountsFromResponse = useCallback(
    (response: OfficerWorkQueueResponse, reqFilters: OfficerQueueFilters, reqScopeTab: QueueScopeOption) => {
      const items = response.items
      const isUnfilteredDepartment =
        reqScopeTab === 'all' &&
        !reqFilters.search &&
        !reqFilters.status &&
        !reqFilters.priority &&
        !reqFilters.category &&
        !reqFilters.subcategory &&
        !reqFilters.jurisdiction_id &&
        !reqFilters.date_from &&
        !reqFilters.date_to &&
        (!reqFilters.sla_state || reqFilters.sla_state === 'all') &&
        (!reqFilters.assigned_scope || reqFilters.assigned_scope === 'all')

      setTabCounts((prev) => {
        const next = { ...prev }
        if (isUnfilteredDepartment) {
          next.department = response.total_count
          if (!response.has_more && response.offset === 0) {
            next.myCases = items.filter((i) => i.is_assigned_to_me).length
            next.actionRequired = items.filter((i) => getQueueNextStepKey(i) !== 'resolved').length
            next.unassigned = items.filter((i) => !i.assigned_officer_id).length
            next.overdue = items.filter((i) => isOverdue(i)).length
          }
        } else if (reqScopeTab === 'assigned_to_me') {
          next.myCases = response.total_count
        } else if (reqScopeTab === 'unassigned') {
          next.unassigned = response.total_count
        } else if (reqScopeTab === 'overdue') {
          next.overdue = response.total_count
        } else if (reqScopeTab === 'action_required' && !response.has_more && response.offset === 0) {
          next.actionRequired = items.filter((i) => getQueueNextStepKey(i) !== 'resolved').length
        }
        return next
      })
    },
    [],
  )

  const loadQueue = useCallback(
    async (silent = false) => {
      const authEpoch = authEpochRef.current

      if (silent) {
        // Polling must never invalidate or preempt an in-flight foreground query, nor own isLoading.
        if (foregroundInFlightRef.current) {
          return
        }
        pollingAbortRef.current?.abort()
        const controller = new AbortController()
        pollingAbortRef.current = controller
        const pollSeq = ++pollingSeqRef.current
        const fgSeqAtStart = foregroundSeqRef.current
        try {
          const response = await fetchOfficerWorkQueue(filters, { signal: controller.signal })
          if (
            controller.signal.aborted ||
            authEpoch !== authEpochRef.current ||
            pollSeq !== pollingSeqRef.current ||
            foregroundInFlightRef.current ||
            fgSeqAtStart !== foregroundSeqRef.current
          ) {
            return
          }
          setQueueData(response)
          setQueueMeta(response)
          updateTabCountsFromResponse(response, filters, scopeTab)
        } catch (err) {
          if (
            controller.signal.aborted ||
            (err instanceof Error && err.name === 'AbortError') ||
            authEpoch !== authEpochRef.current
          ) {
            return
          }
          // O05: Auth loss during polling always revokes privileged state and preempts pending foreground work.
          if (err instanceof LokSunoApiError && (err.status === 401 || err.status === 403)) {
            clearPrivilegedStateOnAuthLoss()
            setAccessDenied(true)
            setLoadErrorStatus(err.status)
            setLoadError(
              err.status === 401
                ? 'Your session has expired. Please sign in again.'
                : err.message || t('officerQueue.loadError'),
            )
          }
        } finally {
          if (pollingAbortRef.current === controller) {
            pollingAbortRef.current = null
          }
        }
        return
      }

      // Foreground request takes exclusive ownership: cancel any active poll and any older foreground request.
      pollingAbortRef.current?.abort()
      pollingAbortRef.current = null
      pollingSeqRef.current += 1
      foregroundAbortRef.current?.abort()

      const controller = new AbortController()
      foregroundAbortRef.current = controller
      const fgSeq = ++foregroundSeqRef.current
      foregroundInFlightRef.current = true
      setIsLoading(true)
      setQueueData(null)
      setLoadError(null)
      setLoadErrorStatus(null)
      setAccessDenied(false)

      try {
        const response = await fetchOfficerWorkQueue(filters, { signal: controller.signal })
        if (
          controller.signal.aborted ||
          authEpoch !== authEpochRef.current ||
          fgSeq !== foregroundSeqRef.current
        ) {
          return
        }
        setQueueData(response)
        setQueueMeta(response)
        updateTabCountsFromResponse(response, filters, scopeTab)
      } catch (err) {
        if (
          controller.signal.aborted ||
          (err instanceof Error && err.name === 'AbortError') ||
          authEpoch !== authEpochRef.current ||
          fgSeq !== foregroundSeqRef.current
        ) {
          return
        }
        if (err instanceof LokSunoApiError && (err.status === 401 || err.status === 403)) {
          clearPrivilegedStateOnAuthLoss()
          setAccessDenied(true)
          setLoadErrorStatus(err.status)
          setLoadError(
            err.status === 401
              ? 'Your session has expired. Please sign in again.'
              : err.message || t('officerQueue.loadError'),
          )
        } else {
          // Never leave stale rows visible as matching results after a failed search/filter fetch.
          setQueueData(null)
          if (err instanceof LokSunoApiError) {
            setLoadErrorStatus(err.status)
            setLoadError(err.message || t('officerQueue.loadError'))
          } else {
            setLoadErrorStatus(null)
            setLoadError(t('officerQueue.loadError'))
          }
        }
      } finally {
        if (authEpoch === authEpochRef.current && fgSeq === foregroundSeqRef.current) {
          foregroundInFlightRef.current = false
          foregroundAbortRef.current = null
          setIsLoading(false)
        }
      }
    },
    [clearPrivilegedStateOnAuthLoss, filters, scopeTab, t, updateTabCountsFromResponse],
  )

  useEffect(() => {
    if (!authSession?.isAuthenticated || layoutMode === 'calendar') return
    const timer = window.setTimeout(() => {
      void loadQueue(false)
    }, 0)
    return () => {
      window.clearTimeout(timer)
    }
  }, [authSession?.isAuthenticated, authSession?.userId, layoutMode, loadQueue])

  useAutoRefresh(
    () => loadQueue(true),
    Boolean(authSession?.isAuthenticated && !accessDenied && layoutMode === 'list' && !isLoading),
    4000,
  )

  const uniqueCategories = useMemo(() => {
    const items = scopeSource?.filter_options.categories ?? []
    return Array.from(new Set(items.map((c) => c.category_name)))
  }, [scopeSource])

  const availableSubcategories = useMemo(() => {
    const items = scopeSource?.filter_options.categories ?? []
    const subs = new Set<string>()
    for (const c of items) {
      if (!filters.category || c.category_name === filters.category) {
        subs.add(c.subcategory)
      }
    }
    return Array.from(subs)
  }, [filters.category, scopeSource])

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

  const handleScopeTabChange = (next: QueueScopeOption) => {
    setScopeTab(next)
    setLayoutMode('list')
    setSelectedRowIds([])
    if (next === 'assigned_to_me' || next === 'unassigned') {
      setFilters((prev) => ({
        ...prev,
        assigned_scope: next,
        sla_state: 'all',
        offset: 0,
      }))
    } else if (next === 'overdue') {
      setFilters((prev) => ({
        ...prev,
        assigned_scope: 'all',
        sla_state: 'overdue',
        offset: 0,
      }))
    } else if (next === 'action_required') {
      setFilters((prev) => ({
        ...prev,
        assigned_scope: 'all',
        sla_state: 'all',
        offset: 0,
      }))
    } else if (next === 'priority' || next === 'due_soon') {
      setFilters((prev) => ({
        ...prev,
        assigned_scope: 'all',
        sla_state: 'all',
        sort: next === 'due_soon' ? 'priority_sla_due' : 'priority_oldest',
        offset: 0,
      }))
    } else {
      setFilters((prev) => ({
        ...prev,
        assigned_scope: 'all',
        sla_state: 'all',
        priority: '',
        sort: 'newest',
        offset: 0,
      }))
    }
  }

  const handleResetFilters = () => {
    setSearchDraft('')
    setScopeTab('all')
    setFilters(buildInitialFilters(initialViewMode, prefs))
  }

  const updatePref = <K extends keyof OfficerWorkspacePrefs>(
    key: K,
    value: OfficerWorkspacePrefs[K],
  ) => {
    const nextPrefs = { ...prefs, [key]: value }
    setPrefs(nextPrefs)
    saveOfficerWorkspacePrefs(authSession?.userId, nextPrefs)
    if (key === 'pageSize') {
      setFilters((prev) => ({ ...prev, limit: value as number, offset: 0 }))
    }
  }

  useEffect(() => {
    if (typeof window === 'undefined') return
    const syncRefFromUrl = () => {
      const nextRef = resolveOfficerTrackingRef(window.location.pathname, window.location.search)
      setTargetTrackingRef(nextRef)
      if (!nextRef) {
        directCaseSeqRef.current += 1
        setDirectCaseLoading(false)
        setDirectLoadedForRef(null)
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
      directLoadedForRef === targetTrackingRef &&
      selectedCase !== null
    ) {
      return
    }
    if (
      selectedCase &&
      (selectedCase.tracking_ref === targetTrackingRef || selectedCase.id === targetTrackingRef)
    ) {
      return
    }
    let active = true
    const reqRef = targetTrackingRef
    const seq = ++directCaseSeqRef.current
    const timer = window.setTimeout(() => {
      if (!active || seq !== directCaseSeqRef.current) return
      const existing = queueData?.items.find(
        (item) => item.tracking_ref === reqRef || item.id === reqRef,
      )
      if (existing) {
        setDirectCaseLoading(false)
        setDirectCaseError(null)
        setDirectLoadedForRef(reqRef)
        setSelectedCase(existing)
        return
      }
      setDirectCaseLoading(true)
      setDirectCaseError(null)
      void fetchOfficerGrievanceDetail(reqRef, authSession.userId ?? undefined)
        .then((loadedCase) => {
          if (!active || seq !== directCaseSeqRef.current) return
          setSelectedCase(loadedCase)
          setDirectLoadedForRef(reqRef)
          setDirectCaseLoading(false)
        })
        .catch((err) => {
          if (!active || seq !== directCaseSeqRef.current) return
          setDirectLoadedForRef(reqRef)
          setDirectCaseLoading(false)
          if (err instanceof LokSunoApiError) {
            setDirectCaseError(err.message)
          } else {
            setDirectCaseError('Unable to load the requested grievance case.')
          }
        })
    }, 0)
    return () => {
      active = false
      window.clearTimeout(timer)
    }
  }, [
    authSession?.isAuthenticated,
    authSession?.userId,
    directLoadedForRef,
    queueData?.items,
    selectedCase,
    targetTrackingRef,
  ])

  const handleOpenCase = (item: OfficerQueueCaseCardItem) => {
    if (onOpenCase) {
      onOpenCase(item)
      return
    }
    if (typeof window !== 'undefined') {
      savedScrollYRef.current = listScrollContainerRef.current?.scrollTop || window.scrollY
    }
    setDirectCaseError(null)
    setSelectedCase(item)
    setTargetTrackingRef(item.tracking_ref)
    if (
      typeof window !== 'undefined' &&
      window.history?.pushState &&
      window.location.pathname.startsWith('/officer')
    ) {
      const targetPath = `/officer/grievances/${encodeURIComponent(item.tracking_ref)}`
      const targetUrl = isAgenticMode ? `${targetPath}?mode=agentic` : targetPath
      if (`${window.location.pathname}${window.location.search}` !== targetUrl) {
        window.history.pushState({}, '', targetUrl)
      }
    }
  }

  // Return to the same place in the list. The list scrolls itself on wide screens, the page on phones.
  const caseIsOpen = Boolean(selectedCase)
  useEffect(() => {
    if (caseIsOpen || !savedScrollYRef.current) return
    const frame = window.requestAnimationFrame(() => {
      if (listScrollContainerRef.current) listScrollContainerRef.current.scrollTop = savedScrollYRef.current
      window.scrollTo({ top: savedScrollYRef.current })
    })
    return () => window.cancelAnimationFrame(frame)
  }, [caseIsOpen])

  // Persist filters across refreshes
  useEffect(() => {
    if (!authSession?.userId) return
    savePersistedInboxState(authSession.userId, {
      selectedTrackingRef: selectedCase?.tracking_ref ?? targetTrackingRef,
      scopeTab,
      search: filters.search,
      status: filters.status,
      department_id: filters.department_id,
      category: filters.category,
      subcategory: filters.subcategory,
      jurisdiction_id: filters.jurisdiction_id,
      priority: filters.priority,
      sort: filters.sort,
      scrollTop: listScrollContainerRef.current?.scrollTop ?? savedScrollYRef.current,
    })
  }, [authSession?.userId, filters, scopeTab, selectedCase?.tracking_ref, targetTrackingRef])

  const handleCloseCaseWorkspace = () => {
    directCaseSeqRef.current += 1
    setDirectCaseLoading(false)
    setDirectLoadedForRef(null)
    setSelectedCase(null)
    setTargetTrackingRef(null)
    setDirectCaseError(null)
    if (typeof window !== 'undefined') {
      if (window.history?.pushState) {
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
  }

  const handleToggleBulkAssign = () => {
    const next = !showBulkAssign
    setShowBulkAssign(next)
    const firstDept = scopeSource?.permitted_departments[0]?.department_id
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

  const activeAdvancedFilterCount = useMemo(() => {
    return [
      filters.department_id,
      filters.status,
      filters.category,
      filters.subcategory,
      filters.jurisdiction_id,
      filters.priority,
      filters.sla_state && filters.sla_state !== 'all' ? filters.sla_state : '',
      filters.date_from,
      filters.date_to,
    ].filter(Boolean).length
  }, [filters])

  const displayedItems = useMemo(() => {
    const items = queueData?.items ?? []
    if (scopeTab === 'due_soon') {
      return items.filter((item) => Boolean(item.sla_due_at))
    }
    if (scopeTab === 'action_required') {
      return items.filter((item) => getQueueNextStepKey(item) !== 'resolved')
    }
    return items
  }, [queueData?.items, scopeTab])

  const allVisibleSelected =
    displayedItems.length > 0 && displayedItems.every((item) => selectedRowIds.includes(item.id))

  const toggleSelectAllVisible = () => {
    if (allVisibleSelected) {
      const visibleSet = new Set(displayedItems.map((i) => i.id))
      setSelectedRowIds((prev) => prev.filter((id) => !visibleSet.has(id)))
    } else {
      setSelectedRowIds((prev) => Array.from(new Set([...prev, ...displayedItems.map((i) => i.id)])))
    }
  }

  const toggleSelectRow = (id: string) => {
    setSelectedRowIds((prev) =>
      prev.includes(id) ? prev.filter((item) => item !== id) : [...prev, id],
    )
  }

  const pageSize = filters.limit ?? prefs.pageSize ?? 20
  const currentOffset = queueData?.offset ?? 0
  const startIndex = queueData && queueData.total_count > 0 ? currentOffset + 1 : 0
  const endIndex = queueData ? currentOffset + displayedItems.length : 0
  const totalPages = queueData ? Math.max(1, Math.ceil(queueData.total_count / pageSize)) : 1
  const currentPage = Math.floor(currentOffset / pageSize) + 1
  const visiblePageNumbers = useMemo(() => {
    const pages: number[] = []
    const start = Math.max(1, currentPage - 2)
    const end = Math.min(totalPages, start + 4)
    for (let p = Math.max(1, end - 4); p <= end; p += 1) {
      pages.push(p)
    }
    return pages
  }, [currentPage, totalPages])

  const quickTabs: Array<{ key: QueueScopeOption; label: string; count: number | null }> = [
    { key: 'all', label: 'Department', count: tabCounts.department },
    { key: 'assigned_to_me', label: 'My cases', count: tabCounts.myCases },
    { key: 'action_required', label: 'Action required', count: tabCounts.actionRequired },
    { key: 'unassigned', label: 'Unassigned', count: tabCounts.unassigned },
    { key: 'overdue', label: 'Overdue', count: tabCounts.overdue },
  ]

  useEffect(() => {
    if (typeof window === 'undefined') return
    const syncLayoutFromUrl = () => {
      const p = new URLSearchParams(window.location.search)
      const nextLayout: QueueLayoutMode =
        p.get('layout') === 'calendar' || window.location.pathname.startsWith('/officer/calendar')
          ? 'calendar'
          : 'list'
      setLayoutMode(nextLayout)
      setIsAgenticMode(p.get('mode') === 'agentic')
    }
    window.addEventListener('popstate', syncLayoutFromUrl)
    return () => window.removeEventListener('popstate', syncLayoutFromUrl)
  }, [])

  if (authChecking) {
    return <OfficerShellSkeleton label={t('officerQueue.loading')} activePath="/officer/grievances" />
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

  const pageTitle =
    scopeTab === 'priority' ? 'Priority & SLA Grievances' : 'Grievances'

  const handleLayoutModeChange = (nextMode: QueueLayoutMode) => {
    setLayoutMode(nextMode)
    if (typeof window !== 'undefined' && window.location.pathname.startsWith('/officer')) {
      const url = new URL(window.location.href)
      if (nextMode === 'calendar') {
        url.searchParams.set('layout', 'calendar')
      } else {
        url.searchParams.delete('layout')
        url.searchParams.delete('calView')
        url.searchParams.delete('calDate')
      }
      const nextUrl = `${url.pathname}${url.search}${url.hash}`
      if (nextUrl !== `${window.location.pathname}${window.location.search}${window.location.hash}`) {
        window.history.pushState({}, '', nextUrl)
      }
    }
  }

  const layoutToggle = (
    <div
      role="group"
      aria-label="Workspace layout"
      className="inline-flex items-center rounded-lg border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-0.5 shadow-2xs"
    >
      <button
        type="button"
        aria-pressed={layoutMode === 'list'}
        onClick={() => handleLayoutModeChange('list')}
        className={`inline-flex items-center gap-1.5 rounded-md px-3 py-1.5 text-sm font-medium transition-colors ${
          layoutMode === 'list'
            ? 'bg-[var(--ls-selected)] text-[var(--ls-brand)]'
            : 'text-[var(--ls-ink-secondary)] hover:bg-[var(--ls-hover)]'
        }`}
      >
        <IconList className="h-4 w-4" />
        <span>List</span>
      </button>
      <button
        type="button"
        aria-pressed={layoutMode === 'calendar'}
        onClick={() => handleLayoutModeChange('calendar')}
        className={`inline-flex items-center gap-1.5 rounded-md px-3 py-1.5 text-sm font-medium transition-colors ${
          layoutMode === 'calendar'
            ? 'bg-[var(--ls-selected)] text-[var(--ls-brand)]'
            : 'text-[var(--ls-ink-secondary)] hover:bg-[var(--ls-hover)]'
        }`}
      >
        <IconCalendar className="h-4 w-4" />
        <span>Calendar</span>
      </button>
    </div>
  )

  const listPane = (
    <div className="flex min-h-0 flex-1 flex-col gap-3 lg:overflow-hidden">
      {/* Quick-filter underline tabs */}
      {layoutMode === 'list' && (
        <div className="-mx-1 shrink-0 overflow-x-auto border-b border-[var(--ls-divider)] px-1">
          <div role="tablist" aria-label="Queue scope tabs" className="flex min-w-max items-center gap-6">
            {quickTabs.map((tab) => {
              const active = scopeTab === tab.key
              return (
                <button
                  key={tab.key}
                  type="button"
                  role="tab"
                  aria-selected={active}
                  onClick={() => handleScopeTabChange(tab.key)}
                  className={`relative inline-flex items-center gap-2 whitespace-nowrap pb-3 pt-1 text-sm font-medium transition-colors ${
                    active
                      ? 'text-[var(--ls-brand)]'
                      : 'text-[var(--ls-ink-secondary)] hover:text-[var(--ls-ink)]'
                  }`}
                >
                  <span>{tab.label}</span>
                  {tab.count !== null ? (
                    <span
                      className={`inline-flex min-w-5 items-center justify-center rounded-md px-1.5 py-0.5 text-xs font-semibold ls-tabular ${
                        active
                          ? 'bg-[var(--ls-selected)] text-[var(--ls-brand)]'
                          : 'bg-[var(--ls-surface-subtle)] text-[var(--ls-muted)]'
                      }`}
                    >
                      {tab.count}
                    </span>
                  ) : null}
                  {active ? (
                    <span
                      aria-hidden="true"
                      className="absolute inset-x-0 bottom-0 h-[2.5px] rounded-full bg-[var(--ls-brand)]"
                    />
                  ) : null}
                </button>
              )
            })}
          </div>
        </div>
      )}

      {layoutMode === 'calendar' ? (
        <div className="min-h-0 flex-1 overflow-y-auto">
          <OfficerWorkloadCalendar embedded />
        </div>
      ) : (
        <>
          {/* Single-row toolbar */}
          <div className="flex shrink-0 flex-wrap items-center justify-between gap-2.5">
            <div className="flex min-w-0 flex-1 flex-wrap items-center gap-2.5">
              <form
                onSubmit={(e) => {
                  e.preventDefault()
                  updateFilter('search', searchDraft)
                }}
                className="relative flex min-w-[220px] flex-1 items-center sm:max-w-sm"
              >
                <IconSearch className="pointer-events-none absolute left-3 h-4 w-4 text-[var(--ls-muted)]" />
                <input
                  type="search"
                  aria-label={t('officerQueue.searchLabel')}
                  value={searchDraft}
                  onChange={(e) => setSearchDraft(e.target.value)}
                  placeholder="Search title, reference or locality"
                  className="h-10 w-full rounded-lg border border-[var(--ls-divider)] bg-[var(--ls-surface)] pl-9 pr-11 text-sm text-[var(--ls-ink)] placeholder:text-[var(--ls-muted)] focus:border-[var(--ls-brand)] focus:outline-none focus:ring-2 focus:ring-[var(--ls-brand)]/20"
                />
                <button
                  type="submit"
                  aria-label={t('officerQueue.applySearch')}
                  title={t('officerQueue.applySearch')}
                  className="absolute right-1.5 inline-flex h-7 w-7 items-center justify-center rounded-md text-[var(--ls-muted)] transition-colors hover:bg-[var(--ls-hover)] hover:text-[var(--ls-brand)]"
                >
                  <IconSearch className="h-3.5 w-3.5" />
                </button>
              </form>

              <Popover
                ariaLabel={t('officerQueue.filtersAriaLabel')}
                align="left"
                panelClassName="w-80 sm:w-96 p-4 space-y-3"
                trigger={(triggerProps) => (
                  <button
                    type="button"
                    {...triggerProps}
                    className={`inline-flex h-10 shrink-0 items-center gap-2 rounded-lg border px-3.5 text-sm font-medium transition-colors ${
                      activeAdvancedFilterCount > 0
                        ? 'border-[var(--ls-brand)] bg-[var(--ls-selected)] text-[var(--ls-brand)]'
                        : 'border-[var(--ls-divider)] bg-[var(--ls-surface)] text-[var(--ls-ink)] hover:bg-[var(--ls-hover)]'
                    }`}
                  >
                    <IconSliders className="h-4 w-4" />
                    <span>Filters{activeAdvancedFilterCount > 0 ? ` (${activeAdvancedFilterCount})` : ''}</span>
                  </button>
                )}
              >
                {({ close }) => (
                  <div className="space-y-3 text-xs">
                    <div className="flex items-center justify-between border-b border-[var(--ls-divider)] pb-2">
                      <span className="font-semibold text-[var(--ls-ink)]">Filter &amp; Sort</span>
                      <button
                        type="button"
                        onClick={() => {
                          handleResetFilters()
                          close()
                        }}
                        className="text-xs font-medium text-[var(--ls-brand-700)] hover:underline"
                      >
                        {t('officerQueue.resetFilters')}
                      </button>
                    </div>

                    <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2">
                      <div>
                        <label htmlFor={`${baseId}-dept`} className="block font-medium text-[var(--ls-ink)]">
                          {t('officerQueue.departmentLabel')}
                        </label>
                        <select
                          id={`${baseId}-dept`}
                          value={filters.department_id ?? ''}
                          onChange={(e) => updateFilter('department_id', e.target.value)}
                          className="mt-1 w-full rounded border border-[var(--ls-border)] bg-[var(--ls-surface)] px-2 py-1.5 text-xs text-[var(--ls-ink)]"
                        >
                          <option value="">{t('officerQueue.allDepartments')}</option>
                          {(scopeSource?.filter_options.departments ?? []).map((dept) => (
                            <option key={`${dept.department_id}-${dept.role}`} value={dept.department_id}>
                              {dept.department_name}
                            </option>
                          ))}
                        </select>
                      </div>

                      <div>
                        <label htmlFor={`${baseId}-status`} className="block font-medium text-[var(--ls-ink)]">
                          {t('officerQueue.statusLabel')}
                        </label>
                        <select
                          id={`${baseId}-status`}
                          value={filters.status ?? ''}
                          onChange={(e) => updateFilter('status', e.target.value)}
                          className="mt-1 w-full rounded border border-[var(--ls-border)] bg-[var(--ls-surface)] px-2 py-1.5 text-xs text-[var(--ls-ink)]"
                        >
                          <option value="">{t('officerQueue.allStatuses')}</option>
                          {(scopeSource?.filter_options.statuses ?? []).map((st) => (
                            <option key={st} value={st}>
                              {translateCanonicalStatus(tDynamic, st, st)}
                            </option>
                          ))}
                        </select>
                      </div>

                      <div>
                        <label htmlFor={`${baseId}-category`} className="block font-medium text-[var(--ls-ink)]">
                          {t('officerQueue.categoryLabel')}
                        </label>
                        <select
                          id={`${baseId}-category`}
                          value={filters.category ?? ''}
                          onChange={(e) => updateFilter('category', e.target.value)}
                          className="mt-1 w-full rounded border border-[var(--ls-border)] bg-[var(--ls-surface)] px-2 py-1.5 text-xs text-[var(--ls-ink)]"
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
                        <label htmlFor={`${baseId}-subcategory`} className="block font-medium text-[var(--ls-ink)]">
                          {t('officerQueue.subcategoryLabel')}
                        </label>
                        <select
                          id={`${baseId}-subcategory`}
                          value={filters.subcategory ?? ''}
                          onChange={(e) => updateFilter('subcategory', e.target.value)}
                          className="mt-1 w-full rounded border border-[var(--ls-border)] bg-[var(--ls-surface)] px-2 py-1.5 text-xs text-[var(--ls-ink)]"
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
                        <label htmlFor={`${baseId}-jurisdiction`} className="block font-medium text-[var(--ls-ink)]">
                          {t('officerQueue.jurisdictionLabel')}
                        </label>
                        <select
                          id={`${baseId}-jurisdiction`}
                          value={filters.jurisdiction_id ?? ''}
                          onChange={(e) => updateFilter('jurisdiction_id', e.target.value)}
                          className="mt-1 w-full rounded border border-[var(--ls-border)] bg-[var(--ls-surface)] px-2 py-1.5 text-xs text-[var(--ls-ink)]"
                        >
                          <option value="">All jurisdictions</option>
                          {(queueData?.filter_options.jurisdictions ?? []).map((j) => (
                            <option key={j.id} value={j.id}>
                              {j.name}
                            </option>
                          ))}
                        </select>
                      </div>

                      <div>
                        <label htmlFor={`${baseId}-sla-state`} className="block font-medium text-[var(--ls-ink)]">
                          SLA State
                        </label>
                        <select
                          id={`${baseId}-sla-state`}
                          value={filters.sla_state ?? 'all'}
                          onChange={(e) => updateFilter('sla_state', e.target.value as QueueSlaState)}
                          className="mt-1 w-full rounded border border-[var(--ls-border)] bg-[var(--ls-surface)] px-2 py-1.5 text-xs text-[var(--ls-ink)]"
                        >
                          <option value="all">All SLA States</option>
                          <option value="overdue">Overdue</option>
                          <option value="due_soon">Due Within 24h</option>
                          <option value="on_track">On Track</option>
                          <option value="no_sla">No SLA Set</option>
                        </select>
                      </div>

                      <div>
                        <label htmlFor={`${baseId}-date-from`} className="block font-medium text-[var(--ls-ink)]">
                          {t('officerQueue.dateFromLabel')}
                        </label>
                        <input
                          id={`${baseId}-date-from`}
                          type="date"
                          value={filters.date_from ?? ''}
                          onChange={(e) => updateFilter('date_from', e.target.value)}
                          className="mt-1 w-full rounded border border-[var(--ls-border)] bg-[var(--ls-surface)] px-2 py-1.5 text-xs text-[var(--ls-ink)]"
                        />
                      </div>

                      <div>
                        <label htmlFor={`${baseId}-date-to`} className="block font-medium text-[var(--ls-ink)]">
                          {t('officerQueue.dateToLabel')}
                        </label>
                        <input
                          id={`${baseId}-date-to`}
                          type="date"
                          value={filters.date_to ?? ''}
                          onChange={(e) => updateFilter('date_to', e.target.value)}
                          className="mt-1 w-full rounded border border-[var(--ls-border)] bg-[var(--ls-surface)] px-2 py-1.5 text-xs text-[var(--ls-ink)]"
                        />
                      </div>
                    </div>
                  </div>
                )}
              </Popover>

              <select
                aria-label={t('officerQueue.sortLabel')}
                value={filters.sort ?? 'newest'}
                onChange={(e) => updateFilter('sort', e.target.value as QueueSortOption)}
                className="h-10 shrink-0 rounded-lg border border-[var(--ls-divider)] bg-[var(--ls-surface)] px-3 text-sm font-medium text-[var(--ls-ink)] focus:border-[var(--ls-brand)] focus:outline-none focus:ring-2 focus:ring-[var(--ls-brand)]/20"
              >
                <option value="newest">Newest</option>
                <option value="oldest">{t('officerQueue.sortOldest')}</option>
                <option value="recently_updated">{t('officerQueue.sortRecentlyUpdated')}</option>
                <option value="priority">Priority (Critical First)</option>
                <option value="sla_deadline">SLA Deadline (Earliest)</option>
                <option value="priority_oldest">{t('officerPriority.sortPriorityOldest')}</option>
                <option value="priority_sla_due">{t('officerPriority.sortPrioritySla')}</option>
              </select>

              <Popover
                ariaLabel="Display options"
                align="left"
                panelClassName="w-60 p-3.5 space-y-3"
                trigger={(triggerProps) => (
                  <button
                    type="button"
                    {...triggerProps}
                    className="inline-flex h-10 shrink-0 items-center gap-2 rounded-lg border border-[var(--ls-divider)] bg-[var(--ls-surface)] px-3.5 text-sm font-medium text-[var(--ls-ink)] transition-colors hover:bg-[var(--ls-hover)]"
                  >
                    <IconMonitor className="h-4 w-4 text-[var(--ls-muted)]" />
                    <span>Display</span>
                  </button>
                )}
              >
                {() => (
                  <div className="space-y-3 text-xs">
                    <div>
                      <span className="block font-semibold text-[var(--ls-ink)]">Density</span>
                      <div className="mt-1.5 flex gap-1.5">
                        {(['compact', 'comfortable'] as const).map((mode) => (
                          <Button
                            key={mode}
                            size="sm"
                            variant={prefs.density === mode ? 'primary' : 'secondary'}
                            onClick={() => updatePref('density', mode)}
                          >
                            {mode === 'compact' ? 'Compact' : 'Comfortable'}
                          </Button>
                        ))}
                      </div>
                    </div>
                    <div>
                      <label htmlFor={`${baseId}-pagesize`} className="block font-semibold text-[var(--ls-ink)]">
                        Rows per page
                      </label>
                      <select
                        id={`${baseId}-pagesize`}
                        value={prefs.pageSize}
                        onChange={(e) =>
                          updatePref('pageSize', Number(e.target.value) as 10 | 20 | 50)
                        }
                        className="mt-1 w-full rounded border border-[var(--ls-border)] bg-[var(--ls-surface)] px-2 py-1.5 text-xs text-[var(--ls-ink)]"
                      >
                        <option value={10}>10</option>
                        <option value={20}>20</option>
                        <option value={50}>50</option>
                      </select>
                    </div>
                  </div>
                )}
              </Popover>
            </div>

            <button
              type="button"
              disabled={selectedRowIds.length === 0 && !showBulkAssign}
              onClick={handleToggleBulkAssign}
              className={`inline-flex h-10 shrink-0 items-center gap-2 rounded-lg border px-3.5 text-sm font-medium transition-colors ${
                showBulkAssign
                  ? 'border-[var(--ls-brand)] bg-[var(--ls-selected)] text-[var(--ls-brand)]'
                  : selectedRowIds.length > 0
                    ? 'border-[var(--ls-brand)] bg-[var(--ls-brand)] text-[var(--ls-on-brand)] hover:bg-[var(--ls-brand-hover)]'
                    : 'cursor-not-allowed border-[var(--ls-divider)] bg-[var(--ls-surface)] text-[var(--ls-muted)] opacity-75'
              }`}
            >
              <IconUserPlus className="h-4 w-4" />
              <span>
                {showBulkAssign
                  ? 'Hide assignment'
                  : selectedRowIds.length > 0
                    ? `Assign selected (${selectedRowIds.length})`
                    : 'Assign selected'}
              </span>
            </button>
          </div>

          {scopeTab === 'priority' && queueData && (
            <div className="space-y-2">
              <div className="flex flex-wrap items-center gap-2">
                {(
                  [
                    { key: '' as const, count: queueData.priority_counts?.total ?? queueData.total_count, label: t('officerPriority.summaryAll') },
                    ...PRIORITY_TIERS.map((tier) => ({
                      key: tier,
                      count:
                        queueData.priority_counts?.[tier.toLowerCase() as 'critical' | 'high' | 'medium' | 'low'] ??
                        queueData.items.filter((i) => i.priority === tier).length,
                      label: translatePriorityLevel(tDynamic, tier),
                    })),
                  ] as const
                ).map((summary) => {
                  const active = (filters.priority ?? '') === summary.key
                  return (
                    <button
                      key={summary.key || 'ALL'}
                      type="button"
                      aria-pressed={active}
                      onClick={() => updateFilter('priority', summary.key)}
                      className={`inline-flex items-center gap-2 rounded-md border px-3 py-1.5 text-xs font-medium transition-colors ${
                        active
                          ? 'border-[var(--ls-brand-800)] bg-[var(--ls-brand-100)] text-[var(--ls-ink)]'
                          : 'border-[var(--ls-divider)] bg-[var(--ls-surface)] text-[var(--ls-ink)] hover:bg-[var(--ls-hover)]'
                      }`}
                    >
                      <span>{summary.label}</span>
                      <span className="font-mono font-semibold tabular-nums">{summary.count}</span>
                    </button>
                  )
                })}
                {(queueData.priority_counts?.unspecified ?? 0) > 0 && (
                  <span className="inline-flex items-center gap-2 rounded-md border border-[var(--ls-divider)] bg-[var(--ls-surface-muted)] px-3 py-1.5 text-xs text-[var(--ls-muted)]">
                    <span>{t('officerPriority.unspecifiedTier')}</span>
                    <span className="font-mono font-semibold tabular-nums">
                      {queueData.priority_counts?.unspecified}
                    </span>
                  </span>
                )}
              </div>
              <p className="text-xs text-[var(--ls-muted)]">
                {t('officerPriority.slaSeparationNote')}
              </p>
            </div>
          )}

          {loadError && (
            <InlineNotice
              tone="danger"
              title={
                loadErrorStatus === 0
                  ? 'Server unreachable'
                  : loadErrorStatus !== null && loadErrorStatus >= 500
                    ? `Server error (HTTP ${loadErrorStatus})`
                    : 'Unable to load grievances'
              }
              description={loadError}
              actionLabel={t('common.retry')}
              onAction={() => void loadQueue()}
            />
          )}

          {showBulkAssign && queueData && queueData.items.length > 0 && (
            <BulkAssignmentPanel
              key={selectedRowIds.join(',')}
              candidates={queueData.items.map((c) => ({
                id: c.id,
                trackingRef: c.tracking_ref,
                title: c.title,
              }))}
              officers={bulkOfficers}
              initialSelectedIds={selectedRowIds}
              onCompleted={() => {
                setSelectedRowIds([])
                setShowBulkAssign(false)
                void loadQueue()
              }}
            />
          )}

          {!loadError && (
            isLoading ? (
              <div
                role="status"
                aria-label={t('officerQueue.loading')}
                className="rounded-xl border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-8 text-center text-sm text-[var(--ls-muted)]"
              >
                {t('officerQueue.loading')}
              </div>
            ) : displayedItems.length === 0 ? (
              <div className="rounded-xl border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-10 text-center">
                <p className="text-base font-semibold text-[var(--ls-ink)]">
                  {t('officerQueue.emptyTitle')}
                </p>
                <p className="mt-1.5 text-sm text-[var(--ls-muted)]">{t('officerQueue.emptyBody')}</p>
              </div>
            ) : (
              <div
                ref={listScrollContainerRef}
                onScroll={(e) => {
                  savedScrollYRef.current = e.currentTarget.scrollTop
                }}
                className="min-h-0 flex-initial overflow-auto rounded-xl border border-[var(--ls-divider)] bg-[var(--ls-surface)]"
                style={{ overscrollBehaviorX: 'contain' }}
              >
                <table
                  aria-label={t('officerQueue.heading')}
                  className="w-full border-collapse text-left text-sm"
                >
                  <thead className="sticky top-0 z-10 bg-[var(--ls-surface)]">
                    <tr className="border-b border-[var(--ls-divider)] text-xs font-medium text-[var(--ls-muted)]">
                      <th scope="col" className="w-11 px-4 py-3">
                        <input
                          type="checkbox"
                          aria-label="Select all visible grievances"
                          checked={allVisibleSelected}
                          onChange={toggleSelectAllVisible}
                          className="h-4 w-4 rounded border-[var(--ls-border-strong)] accent-[var(--ls-brand)]"
                        />
                      </th>
                      <th scope="col" className="px-3 py-3">Grievance</th>
                      <th scope="col" className="px-3 py-3">Workflow</th>
                      <th scope="col" className="px-3 py-3">Next step</th>
                      <th scope="col" className="px-3 py-3">Priority</th>
                      <th scope="col" className="px-3 py-3">Owner</th>
                      <th scope="col" className="px-3 py-3">SLA due</th>
                      <th scope="col" className="w-10 pr-3 py-3"><span className="sr-only">Open</span></th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-[var(--ls-divider)]">
                    {displayedItems.map((row) => {
                      const checked = selectedRowIds.includes(row.id)
                      const nextStepKey = getQueueNextStepKey(row)
                      const rowOverdue = isOverdue(row)
                      const dueParts = row.sla_due_at ? splitCaseDateParts(row.sla_due_at, language) : null
                      const ownerText = row.is_assigned_to_me
                        ? t('officerQueue.assignedToYou')
                        : row.assigned_officer_id
                          ? 'Assigned'
                          : 'Unassigned'
                      const padY = prefs.density === 'compact' ? 'py-2.5' : 'py-3.5'
                      return (
                        <tr
                          key={row.id}
                          onClick={() => handleOpenCase(row)}
                          className={`cursor-pointer transition-colors ${
                            checked
                              ? 'bg-[var(--ls-selected)]/45'
                              : 'hover:bg-[var(--ls-hover)]/65'
                          }`}
                        >
                          <td
                            className={`px-4 ${padY}`}
                            onClick={(e) => e.stopPropagation()}
                          >
                            <input
                              type="checkbox"
                              aria-label={`Select ${row.tracking_ref}`}
                              checked={checked}
                              onChange={() => toggleSelectRow(row.id)}
                              className="h-4 w-4 rounded border-[var(--ls-border-strong)] accent-[var(--ls-brand)]"
                            />
                          </td>
                          <td className={`px-3 ${padY} min-w-0 max-w-[380px]`}>
                            <div
                              translate="no"
                              data-private-content="true"
                              className="notranslate line-clamp-1 text-[15px] font-medium text-[var(--ls-ink)]"
                            >
                              {row.title}
                            </div>
                            <div className="mt-0.5 flex min-w-0 items-center gap-2 text-xs text-[var(--ls-muted)]">
                              <span translate="no" className="notranslate shrink-0 tabular-nums">
                                {row.tracking_ref}
                              </span>
                              {(() => {
                                const loc = formatCompactLocation(row.locality, row.taluka_name)
                                return (
                                  <span title={loc.inline} className="flex min-w-0 items-center gap-1">
                                    <IconMapPin className="h-3.5 w-3.5 shrink-0" />
                                    <span className="truncate">{loc.primary}</span>
                                    {loc.secondary ? <span className="-ml-1 shrink-0">, {loc.secondary}</span> : null}
                                  </span>
                                )
                              })()}
                            </div>
                          </td>
                          <td className={`px-3 ${padY} whitespace-nowrap text-sm text-[var(--ls-ink)]`}>
                            <span className="mb-1.5 block">
                              {getWorkflowLabel(
                                row.canonical_status,
                                translateCanonicalStatus(tDynamic, row.canonical_status, row.status_label),
                              )}
                            </span>
                            <StepTrack
                              step={caseStep(row.canonical_status)}
                              color={caseStep(row.canonical_status) === 5 ? VISUAL_COLORS.good : VISUAL_COLORS.brand}
                            />
                          </td>
                          <td className={`px-3 ${padY} whitespace-nowrap`}>
                            <NextStepBadge stepKey={nextStepKey} />
                          </td>
                          <td className={`px-3 ${padY} whitespace-nowrap`}>
                            <span className="inline-flex items-center gap-2 text-sm text-[var(--ls-ink)]">
                              <span
                                aria-hidden="true"
                                className={`h-2 w-2 rounded-full ${getPriorityDotClass(row.priority)}`}
                              />
                              <span>
                                {row.priority
                                  ? translatePriorityLevel(tDynamic, row.priority)
                                  : t('officerQueue.priorityMissing')}
                              </span>
                            </span>
                          </td>
                          <td
                            className={`px-3 ${padY} whitespace-nowrap text-sm ${
                              row.is_assigned_to_me
                                ? 'font-semibold text-[var(--ls-brand)]'
                                : row.assigned_officer_id
                                  ? 'text-[var(--ls-ink)]'
                                  : 'text-[var(--ls-muted)]'
                            }`}
                          >
                            {ownerText}
                          </td>
                          <td className={`px-3 ${padY} whitespace-nowrap tabular-nums`}>
                            {dueParts ? (
                              <>
                                <div className={`text-sm font-medium ${rowOverdue ? 'text-[var(--ls-state-danger-fg)]' : 'text-[var(--ls-ink)]'}`}>
                                  {dueParts.date}
                                </div>
                                <div className={`mb-1.5 mt-0.5 text-xs ${rowOverdue ? 'font-medium text-[var(--ls-state-danger-fg)]' : 'text-[var(--ls-muted)]'}`}>
                                  {rowOverdue ? `Overdue · ${dueParts.time}` : dueParts.time}
                                </div>
                                {row.sla_due_at && caseStep(row.canonical_status) < 5 ? <TimeLeftBar hours={hoursUntil(row.sla_due_at)} /> : null}
                              </>
                            ) : (
                              <span className="text-xs text-[var(--ls-muted)]">{t('officerQueue.slaMissing')}</span>
                            )}
                          </td>
                          <td className={`pr-3 ${padY} text-right`}>
                            <button
                              type="button"
                              aria-label="Open case"
                              onClick={(e) => {
                                e.stopPropagation()
                                handleOpenCase(row)
                              }}
                              className="inline-flex h-8 w-8 items-center justify-center rounded-md text-[var(--ls-muted)] transition-colors hover:bg-[var(--ls-selected)] hover:text-[var(--ls-brand)]"
                            >
                              <IconChevronRight className="h-4 w-4" />
                            </button>
                          </td>
                        </tr>
                      )
                    })}
                  </tbody>
                </table>
              </div>
            )
          )}

          {queueData && queueData.total_count > 0 && (
            <div className="flex shrink-0 flex-wrap items-center justify-between gap-3 pt-1 text-sm text-[var(--ls-muted)]">
              <span>
                {t('officerQueue.paginationRange', {
                  start: startIndex,
                  end: endIndex,
                  total: queueData.total_count,
                })}
              </span>
              <div className="flex items-center gap-1.5">
                <button
                  type="button"
                  disabled={queueData.offset <= 0}
                  onClick={() =>
                    setFilters((prev) => ({
                      ...prev,
                      offset: Math.max(0, (prev.offset ?? 0) - pageSize),
                    }))
                  }
                  className="inline-flex h-9 items-center rounded-lg border border-[var(--ls-divider)] bg-[var(--ls-surface)] px-3 text-sm font-medium text-[var(--ls-ink)] transition-colors hover:bg-[var(--ls-hover)] disabled:cursor-not-allowed disabled:opacity-45"
                >
                  {t('officerQueue.prevPage')}
                </button>
                {visiblePageNumbers.map((pageNum) => {
                  const active = pageNum === currentPage
                  return (
                    <button
                      key={pageNum}
                      type="button"
                      aria-current={active ? 'page' : undefined}
                      onClick={() =>
                        setFilters((prev) => ({
                          ...prev,
                          offset: (pageNum - 1) * pageSize,
                        }))
                      }
                      className={`inline-flex h-9 min-w-9 items-center justify-center rounded-lg border px-2.5 text-sm font-medium ls-tabular transition-colors ${
                        active
                          ? 'border-[var(--ls-brand)] bg-[var(--ls-selected)] text-[var(--ls-brand)]'
                          : 'border-[var(--ls-divider)] bg-[var(--ls-surface)] text-[var(--ls-ink)] hover:bg-[var(--ls-hover)]'
                      }`}
                    >
                      {pageNum}
                    </button>
                  )
                })}
                <button
                  type="button"
                  disabled={!queueData.has_more}
                  onClick={() =>
                    setFilters((prev) => ({
                      ...prev,
                      offset: (prev.offset ?? 0) + pageSize,
                    }))
                  }
                  className="inline-flex h-9 items-center rounded-lg border border-[var(--ls-divider)] bg-[var(--ls-surface)] px-3 text-sm font-medium text-[var(--ls-ink)] transition-colors hover:bg-[var(--ls-hover)] disabled:cursor-not-allowed disabled:opacity-45"
                >
                  {t('officerQueue.nextPage')}
                </button>
              </div>
            </div>
          )}
        </>
      )}
    </div>
  )

  return (
    <StaffScopeContext.Provider value={effectiveStaffScope}>
      <WorkspaceShell
        workspaceLabel={isAgenticMode ? 'AGENTIC OPERATIONS' : 'OFFICER WORKSPACE'}
        title={selectedCase ? undefined : pageTitle}
        headerAction={selectedCase ? undefined : layoutToggle}
        navItems={
          isAgenticMode
            ? getAgenticNavItems('/officer/grievances', { isAdmin })
            : getOfficerNavItems('/officer/grievances', { isAdmin })
        }
        userMenuItems={getOfficerUserMenuItems(tDynamic)}
        userLabel={authSession.email}
        onSignOut={() => void signOutAndRedirectToLogin()}
        helpHref="/help"
        lockedViewport
      >
        <div className="flex min-h-0 flex-1 flex-col gap-3">
          {directCaseLoading &&
            directLoadedForRef !== targetTrackingRef &&
            !(
              selectedCase &&
              (selectedCase.tracking_ref === targetTrackingRef || selectedCase.id === targetTrackingRef)
            ) && (
            <InlineNotice
              tone="info"
              title="Loading requested grievance case"
              description={`Fetching authorized case record for ${targetTrackingRef ?? ''}...`}
            />
          )}

          {directCaseError && (
            <InlineNotice
              tone="danger"
              title="Unable to open grievance case"
              description={directCaseError}
              onDismiss={handleCloseCaseWorkspace}
            />
          )}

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
          ) : selectedCase ? (
            <div className="min-h-0 flex-1 lg:overflow-y-auto">
              <OfficerCaseWorkspace
                key={selectedCase.id}
                item={selectedCase}
                backLabel="Back to grievances"
                onClose={handleCloseCaseWorkspace}
                onCaseUpdated={() => {
                  const activeRef = selectedCase.tracking_ref
                  void loadQueue()
                  void fetchOfficerGrievanceDetail(
                    activeRef,
                    authSession?.userId ?? undefined,
                  )
                    .then((fresh) => {
                      setSelectedCase((cur) =>
                        cur && cur.tracking_ref === activeRef ? fresh : cur,
                      )
                    })
                    .catch(() => undefined)
                }}
              />
            </div>
          ) : (
            listPane
          )}
        </div>
      </WorkspaceShell>
    </StaffScopeContext.Provider>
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
