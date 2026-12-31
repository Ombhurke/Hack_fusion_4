import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { WorkspaceShell } from '../../../components/WorkspaceShell'
import { Button, StatusBadge } from '../../../components/ui'
import { AdminAuthStateView } from '../../admin/AdminAuthGate'
import { getAdminNavItems } from '../../admin/adminNav'
import { useAdminSessionGate } from '../../admin/useAdminSessionGate'
import { navigateSpa } from '../../ai-support/tourEngine'
import { CaseDigitalTwinTimeline } from './CaseDigitalTwinTimeline'
import { PixelOfficeCanvas, type ReplayToolbarSlot } from './PixelOfficeCanvas'
import { WorkstationInspector, type InspectorTab } from './WorkstationInspector'
import {
  fetchLiveOfficeCaseTimeline,
  fetchLiveOfficeDepartments,
  fetchLiveOfficeSnapshot,
  fetchLiveOfficeStationDetail,
  type CaseTimelineResponse,
  type DigitalTwinEvent,
  type LiveOfficeDepartmentOption,
  type LiveOfficeSnapshotResponse,
  type StationDetailResponse,
  type StationId,
} from './liveOfficeApi'
import { OFFICE_STATION_LAYOUT, formatRelativeAge, formatStatusTone } from './officeLayout'
import { AdminVoiceEventsPanel } from '../../voice/VoicePortalWidgets'

export interface AdminLiveOfficePageProps {
  initialDepartmentId?: string | null
}

const POLL_BASE_MS = 8000
const POLL_MAX_BACKOFF_MS = 60000
const INSPECTOR_MIN_WIDTH = 280
const INSPECTOR_MAX_WIDTH = 440
const INSPECTOR_DEFAULT_WIDTH = 340

function readInitialDepartmentFromUrl(fallback?: string | null): string | null {
  if (fallback && fallback.trim()) return fallback.trim()
  if (typeof window === 'undefined') return null
  const qp = new URLSearchParams(window.location.search).get('dept')
  return qp && qp.trim() ? qp.trim() : null
}

function writeDepartmentToUrl(departmentId: string): void {
  if (typeof window === 'undefined') return
  const url = new URL(window.location.href)
  if (url.searchParams.get('dept') === departmentId) return
  url.searchParams.set('dept', departmentId)
  window.history.replaceState({}, '', `${url.pathname}${url.search}${url.hash}`)
}

function pickDefaultDepartment(
  items: LiveOfficeDepartmentOption[],
  preferredId: string | null,
): string | null {
  if (items.length === 0) return null
  if (preferredId) {
    const match = items.find(
      (d) =>
        d.department_id === preferredId ||
        d.department_code.toLowerCase() === preferredId.toLowerCase(),
    )
    if (match) return match.department_id
  }
  const withActivity = items.find(
    (d) => d.active_task_count > 0 || d.waiting_count > 0 || d.grievance_count > 0,
  )
  return (withActivity ?? items[0]).department_id
}

export const AdminLiveOfficePage: React.FC<AdminLiveOfficePageProps> = ({
  initialDepartmentId = null,
}) => {
  const auth = useAdminSessionGate()
  const authAccountKey = auth.status === 'authorized' ? `${auth.email ?? ''}` : ''

  const [departments, setDepartments] = useState<LiveOfficeDepartmentOption[]>([])
  const [departmentsLoading, setDepartmentsLoading] = useState(false)
  const [departmentsError, setDepartmentsError] = useState<string | null>(null)
  const [selectedDepartmentId, setSelectedDepartmentId] = useState<string | null>(null)

  const [searchInput, setSearchInput] = useState('')
  const [appliedSearch, setAppliedSearch] = useState('')
  const [statusFilter, setStatusFilter] = useState('all')

  const [snapshot, setSnapshot] = useState<LiveOfficeSnapshotResponse | null>(null)
  const [snapshotLoading, setSnapshotLoading] = useState(false)
  const [snapshotError, setSnapshotError] = useState<string | null>(null)
  const [isStale, setIsStale] = useState(false)
  const [lastSyncedAt, setLastSyncedAt] = useState<string | null>(null)

  const [selectedStationId, setSelectedStationId] = useState<StationId>('avatar')
  const [inspectorTab, setInspectorTab] = useState<InspectorTab>('live')
  const [stationDetail, setStationDetail] = useState<StationDetailResponse | null>(null)
  const [stationLoading, setStationLoading] = useState(false)
  const [stationError, setStationError] = useState<string | null>(null)
  const [historyLimit, setHistoryLimit] = useState(20)

  const [selectedCaseId, setSelectedCaseId] = useState<string | null>(null)
  const [timeline, setTimeline] = useState<CaseTimelineResponse | null>(null)
  const [timelineLoading, setTimelineLoading] = useState(false)
  const [timelineError, setTimelineError] = useState<string | null>(null)

  // Lifted replay state so controls dock directly under the Pixel Office floor plan.
  const [selectedEpoch, setSelectedEpoch] = useState<string>('all')
  const [isReplayMode, setIsReplayMode] = useState(false)
  const [isPlaying, setIsPlaying] = useState(false)
  const [replaySpeed, setReplaySpeed] = useState(1)
  const [replayIndex, setReplayIndex] = useState(0)

  // Queued real transitions received incrementally via cursor-based polling.
  const [catchupQueue, setCatchupQueue] = useState<DigitalTwinEvent[]>([])
  const [activeCatchupEvent, setActiveCatchupEvent] = useState<DigitalTwinEvent | null>(null)

  const [inspectorWidth, setInspectorWidth] = useState(INSPECTOR_DEFAULT_WIDTH)
  const dragStartRef = useRef<{ x: number; startWidth: number } | null>(null)

  const deptEpochRef = useRef(0)
  const snapshotAbortRef = useRef<AbortController | null>(null)
  const stationAbortRef = useRef<AbortController | null>(null)
  const timelineAbortRef = useRef<AbortController | null>(null)
  const timelineCursorRef = useRef<string | null>(null)
  const pollTimerRef = useRef<number | null>(null)
  const errorStreakRef = useRef(0)
  const prevAccountRef = useRef<string>('')

  const clearScopedState = useCallback(() => {
    deptEpochRef.current += 1
    snapshotAbortRef.current?.abort()
    stationAbortRef.current?.abort()
    timelineAbortRef.current?.abort()
    timelineCursorRef.current = null
    setSnapshot(null)
    setSnapshotError(null)
    setIsStale(false)
    setStationDetail(null)
    setStationError(null)
    setSelectedCaseId(null)
    setTimeline(null)
    setTimelineError(null)
    setHistoryLimit(20)
    setSelectedEpoch('all')
    setIsReplayMode(false)
    setIsPlaying(false)
    setReplayIndex(0)
    setCatchupQueue([])
    setActiveCatchupEvent(null)
  }, [])

  useEffect(() => {
    if (prevAccountRef.current && prevAccountRef.current !== authAccountKey) {
      clearScopedState()
      setDepartments([])
      setSelectedDepartmentId(null)
    }
    prevAccountRef.current = authAccountKey
  }, [authAccountKey, clearScopedState])

  useEffect(() => {
    const t = window.setTimeout(() => {
      setAppliedSearch(searchInput.trim())
    }, 250)
    return () => window.clearTimeout(t)
  }, [searchInput])

  const refreshDepartmentsList = useCallback(async (signal?: AbortSignal) => {
    try {
      const res = await fetchLiveOfficeDepartments(signal)
      if (signal?.aborted) return res
      setDepartments(res.items)
      return res
    } catch {
      return null
    }
  }, [])

  useEffect(() => {
    if (auth.status !== 'authorized') return
    const controller = new AbortController()
    setDepartmentsLoading(true)
    setDepartmentsError(null)
    const preferred = readInitialDepartmentFromUrl(initialDepartmentId)
    fetchLiveOfficeDepartments(controller.signal)
      .then((res) => {
        if (controller.signal.aborted) return
        setDepartments(res.items)
        const chosen = pickDefaultDepartment(res.items, preferred)
        setSelectedDepartmentId(chosen)
        if (chosen) writeDepartmentToUrl(chosen)
      })
      .catch((err: unknown) => {
        if (controller.signal.aborted) return
        setDepartmentsError(
          err instanceof Error ? err.message : 'Unable to load departments for Live Office.',
        )
      })
      .finally(() => {
        if (!controller.signal.aborted) setDepartmentsLoading(false)
      })
    return () => controller.abort()
  }, [auth.status, initialDepartmentId])

  const loadSnapshot = useCallback(
    async (departmentId: string, opts?: { silent?: boolean }) => {
      const epoch = deptEpochRef.current
      snapshotAbortRef.current?.abort()
      const controller = new AbortController()
      snapshotAbortRef.current = controller
      if (!opts?.silent) setSnapshotLoading(true)
      try {
        const res = await fetchLiveOfficeSnapshot(
          departmentId,
          { search: appliedSearch, status: statusFilter, limit: 30 },
          controller.signal,
        )
        if (controller.signal.aborted || deptEpochRef.current !== epoch) return
        setSnapshot(res)
        setSnapshotError(null)
        setIsStale(false)
        setLastSyncedAt(new Date().toISOString())
        errorStreakRef.current = 0
        // Keep the selected department dropdown option counts synchronized immediately.
        setDepartments((prev) =>
          prev.map((d) =>
            d.department_id === res.department_id
              ? {
                  ...d,
                  grievance_count: res.counts.total_grievances,
                  active_task_count: res.counts.active_tasks,
                  waiting_count: res.counts.waiting_cases,
                  officer_review_count: res.counts.officer_review_cases,
                }
              : d,
          ),
        )
      } catch (err: unknown) {
        if (controller.signal.aborted || deptEpochRef.current !== epoch) return
        errorStreakRef.current += 1
        setSnapshotError(
          err instanceof Error ? err.message : 'Failed to refresh department Live Office snapshot.',
        )
        setIsStale(true)
      } finally {
        if (!controller.signal.aborted && deptEpochRef.current === epoch && !opts?.silent) {
          setSnapshotLoading(false)
        }
      }
    },
    [appliedSearch, statusFilter],
  )

  const loadStationDetail = useCallback(
    async (
      departmentId: string,
      stationId: StationId,
      caseId: string | null,
      limit: number,
      opts?: { silent?: boolean },
    ) => {
      const epoch = deptEpochRef.current
      stationAbortRef.current?.abort()
      const controller = new AbortController()
      stationAbortRef.current = controller
      if (!opts?.silent) {
        setStationLoading(true)
        setStationError(null)
        setStationDetail((prev) =>
          prev && prev.department_id === departmentId && prev.station_id === stationId
            ? prev
            : null,
        )
      }
      try {
        const res = await fetchLiveOfficeStationDetail(
          departmentId,
          stationId,
          { caseId, limit, offset: 0 },
          controller.signal,
        )
        if (controller.signal.aborted || deptEpochRef.current !== epoch) return
        setStationDetail(res)
      } catch (err: unknown) {
        if (controller.signal.aborted || deptEpochRef.current !== epoch) return
        if (!opts?.silent) {
          setStationError(
            err instanceof Error ? err.message : 'Failed to load workstation records.',
          )
        }
      } finally {
        if (!controller.signal.aborted && deptEpochRef.current === epoch && !opts?.silent) {
          setStationLoading(false)
        }
      }
    },
    [],
  )

  const loadCaseTimeline = useCallback(
    async (departmentId: string, caseId: string, opts?: { incremental?: boolean }) => {
      const epoch = deptEpochRef.current
      timelineAbortRef.current?.abort()
      const controller = new AbortController()
      timelineAbortRef.current = controller

      const useCursor = Boolean(opts?.incremental && timelineCursorRef.current)
      if (!useCursor) {
        setTimelineLoading(true)
        setTimelineError(null)
      }

      try {
        const res = await fetchLiveOfficeCaseTimeline(departmentId, caseId, {
          afterCursor: useCursor ? timelineCursorRef.current : null,
          signal: controller.signal,
        })
        if (controller.signal.aborted || deptEpochRef.current !== epoch) return

        if (useCursor) {
          if (res.events.length > 0) {
            setTimeline((prev) => {
              if (!prev || prev.case_id !== res.case_id) return res
              const seen = new Set(prev.events.map((e) => e.event_id))
              const added = res.events.filter((e) => !seen.has(e.event_id))
              if (added.length === 0) return { ...prev, ...res, events: prev.events }
              // Enqueue newly arrived real transitions for animated playback (never fabricate).
              setCatchupQueue((q) => [...q, ...added])
              return {
                ...res,
                events: [...prev.events, ...added],
              }
            })
          } else {
            setTimeline((prev) =>
              prev && prev.case_id === res.case_id ? { ...res, events: prev.events } : res,
            )
          }
        } else {
          setTimeline(res)
        }
        timelineCursorRef.current = res.latest_cursor ?? timelineCursorRef.current
      } catch (err: unknown) {
        if (controller.signal.aborted || deptEpochRef.current !== epoch) return
        if (!useCursor) {
          setTimeline(null)
          setTimelineError(err instanceof Error ? err.message : 'Failed to load case timeline.')
        }
      } finally {
        if (!controller.signal.aborted && deptEpochRef.current === epoch && !useCursor) {
          setTimelineLoading(false)
        }
      }
    },
    [],
  )

  useEffect(() => {
    if (auth.status !== 'authorized' || !selectedDepartmentId) return
    void loadSnapshot(selectedDepartmentId)
  }, [auth.status, selectedDepartmentId, loadSnapshot])

  useEffect(() => {
    if (auth.status !== 'authorized' || !selectedDepartmentId) return
    void loadStationDetail(selectedDepartmentId, selectedStationId, selectedCaseId, historyLimit)
  }, [
    auth.status,
    selectedDepartmentId,
    selectedStationId,
    selectedCaseId,
    historyLimit,
    loadStationDetail,
  ])

  useEffect(() => {
    if (auth.status !== 'authorized' || !selectedDepartmentId || !selectedCaseId) return
    timelineCursorRef.current = null
    setCatchupQueue([])
    setActiveCatchupEvent(null)
    void loadCaseTimeline(selectedDepartmentId, selectedCaseId, { incremental: false })
  }, [auth.status, selectedDepartmentId, selectedCaseId, loadCaseTimeline])

  // Single bounded polling loop: refreshes snapshot, dropdown counts, selected case timeline
  // incrementally via cursor, and active station detail — pauses when document.hidden.
  useEffect(() => {
    if (auth.status !== 'authorized' || !selectedDepartmentId) return
    let cancelled = false

    const scheduleNext = () => {
      if (cancelled) return
      const delay = Math.min(
        POLL_MAX_BACKOFF_MS,
        POLL_BASE_MS * Math.pow(2, Math.min(errorStreakRef.current, 3)),
      )
      pollTimerRef.current = window.setTimeout(async () => {
        if (cancelled) return
        if (typeof document !== 'undefined' && document.hidden) {
          scheduleNext()
          return
        }
        await Promise.all([
          loadSnapshot(selectedDepartmentId, { silent: true }),
          refreshDepartmentsList(),
          selectedCaseId && !isReplayMode
            ? loadCaseTimeline(selectedDepartmentId, selectedCaseId, { incremental: true })
            : Promise.resolve(),
          !isReplayMode
            ? loadStationDetail(
                selectedDepartmentId,
                selectedStationId,
                selectedCaseId,
                historyLimit,
                { silent: true },
              )
            : Promise.resolve(),
        ])
        scheduleNext()
      }, delay)
    }

    const handleVisibilityChange = () => {
      if (typeof document !== 'undefined' && !document.hidden && !cancelled) {
        void loadSnapshot(selectedDepartmentId, { silent: true })
        void refreshDepartmentsList()
        if (selectedCaseId && !isReplayMode) {
          void loadCaseTimeline(selectedDepartmentId, selectedCaseId, { incremental: true })
        }
      }
    }

    scheduleNext()
    document.addEventListener('visibilitychange', handleVisibilityChange)
    return () => {
      cancelled = true
      if (pollTimerRef.current !== null) window.clearTimeout(pollTimerRef.current)
      document.removeEventListener('visibilitychange', handleVisibilityChange)
    }
  }, [
    auth.status,
    selectedDepartmentId,
    selectedCaseId,
    selectedStationId,
    historyLimit,
    isReplayMode,
    loadSnapshot,
    loadStationDetail,
    loadCaseTimeline,
    refreshDepartmentsList,
  ])

  // Play queued incremental live transitions smoothly without dropping short-lived steps.
  useEffect(() => {
    if (isReplayMode || activeCatchupEvent || catchupQueue.length === 0) return
    const [next, ...rest] = catchupQueue
    setActiveCatchupEvent(next)
    setCatchupQueue(rest)
    const timer = window.setTimeout(() => {
      setActiveCatchupEvent(null)
    }, 1150)
    return () => window.clearTimeout(timer)
  }, [isReplayMode, activeCatchupEvent, catchupQueue])

  // Filtered replay events synchronized with timeline epoch selector.
  const filteredReplayEvents = useMemo(() => {
    if (!timeline) return []
    if (selectedEpoch === 'all') return timeline.events
    if (selectedEpoch === 'none') return timeline.events.filter((ev) => ev.epoch === null)
    const targetEpoch = Number(selectedEpoch)
    return timeline.events.filter((ev) => ev.epoch === targetEpoch)
  }, [timeline, selectedEpoch])

  const clampedReplayIndex =
    filteredReplayEvents.length === 0
      ? 0
      : Math.min(replayIndex, filteredReplayEvents.length - 1)
  const activeReplayEvent =
    isReplayMode && filteredReplayEvents.length > 0
      ? filteredReplayEvents[clampedReplayIndex]
      : null

  // Replay timer (strictly read-only local state, zero network calls or mutations).
  useEffect(() => {
    if (!isReplayMode || !isPlaying || filteredReplayEvents.length === 0) return
    const intervalMs = Math.max(500, Math.round(1450 / replaySpeed))
    const timer = window.setInterval(() => {
      setReplayIndex((prev) => {
        if (prev >= filteredReplayEvents.length - 1) {
          setIsPlaying(false)
          return prev
        }
        return prev + 1
      })
    }, intervalMs)
    return () => window.clearInterval(timer)
  }, [isReplayMode, isPlaying, replaySpeed, filteredReplayEvents.length])

  useEffect(() => {
    return () => {
      snapshotAbortRef.current?.abort()
      stationAbortRef.current?.abort()
      timelineAbortRef.current?.abort()
    }
  }, [])

  useEffect(() => {
    const onPointerMove = (e: PointerEvent) => {
      if (!dragStartRef.current) return
      const delta = dragStartRef.current.x - e.clientX
      const next = Math.max(
        INSPECTOR_MIN_WIDTH,
        Math.min(INSPECTOR_MAX_WIDTH, dragStartRef.current.startWidth + delta),
      )
      setInspectorWidth(next)
    }
    const onPointerUp = () => {
      dragStartRef.current = null
    }
    window.addEventListener('pointermove', onPointerMove)
    window.addEventListener('pointerup', onPointerUp)
    return () => {
      window.removeEventListener('pointermove', onPointerMove)
      window.removeEventListener('pointerup', onPointerUp)
    }
  }, [])

  const handleDepartmentChange = (nextDeptId: string) => {
    if (!nextDeptId || nextDeptId === selectedDepartmentId) return
    clearScopedState()
    errorStreakRef.current = 0
    setSelectedDepartmentId(nextDeptId)
    setSelectedStationId('avatar')
    setInspectorTab('live')
    setSearchInput('')
    setAppliedSearch('')
    setStatusFilter('all')
    writeDepartmentToUrl(nextDeptId)
  }

  const handleSelectCase = (caseId: string) => {
    if (selectedCaseId === caseId) return
    setSelectedEpoch('all')
    setIsReplayMode(false)
    setIsPlaying(false)
    setReplayIndex(0)
    setSelectedCaseId(caseId)
  }

  const handleCloseTimeline = () => {
    timelineAbortRef.current?.abort()
    timelineCursorRef.current = null
    setSelectedCaseId(null)
    setTimeline(null)
    setTimelineError(null)
    setIsReplayMode(false)
    setIsPlaying(false)
    setReplayIndex(0)
  }

  const handleToggleReplay = () => {
    if (isReplayMode) {
      setIsPlaying(false)
      setIsReplayMode(false)
    } else {
      setReplayIndex(0)
      setIsReplayMode(true)
    }
  }

  if (auth.status !== 'authorized') {
    return <AdminAuthStateView auth={auth} />
  }

  const selectedDeptOption = departments.find((d) => d.department_id === selectedDepartmentId)
  const employee = snapshot?.employee
  const counts = snapshot?.counts

  const replayToolbar: ReplayToolbarSlot | null =
    timeline && filteredReplayEvents.length > 0
      ? {
          isReplayMode,
          isPlaying,
          stepIndex: clampedReplayIndex,
          totalSteps: filteredReplayEvents.length,
          speed: replaySpeed,
          trackingRef: timeline.tracking_ref,
          activeTitle: activeReplayEvent?.title ?? '',
          activeSummary: activeReplayEvent?.summary ?? '',
          activeWaitSummary: timeline.active_wait_summary,
          onToggleReplay: handleToggleReplay,
          onPrev: () => {
            setIsPlaying(false)
            setReplayIndex((i) => Math.max(0, i - 1))
          },
          onNext: () => {
            setIsPlaying(false)
            setReplayIndex((i) => Math.min(filteredReplayEvents.length - 1, i + 1))
          },
          onPlayPause: () => {
            if (clampedReplayIndex >= filteredReplayEvents.length - 1) setReplayIndex(0)
            setIsPlaying((p) => !p)
          },
          onSpeedChange: (sp) => setReplaySpeed(sp),
          onScrub: (idx) => {
            setIsPlaying(false)
            setReplayIndex(idx)
          },
        }
      : null

  // Determine genuine animated target (never fabricated): Replay > Catchup live queue > Live LEASED task.
  const animatedStationId: StationId | null = isReplayMode
    ? activeReplayEvent?.station_id ?? null
    : activeCatchupEvent?.station_id ?? null
  const animatedActivityLabel: string | null = isReplayMode
    ? activeReplayEvent?.activity_label ?? null
    : activeCatchupEvent?.activity_label ?? null
  const animatedCaseRef: string | null = isReplayMode
    ? timeline?.tracking_ref ?? null
    : activeCatchupEvent
      ? timeline?.tracking_ref ?? null
      : null
  const animatedIsWorking = Boolean(
    isReplayMode
      ? activeReplayEvent && !activeReplayEvent.activity_label.toLowerCase().includes('idle')
      : activeCatchupEvent,
  )

  return (
    <WorkspaceShell
      workspaceLabel="LokSuno Administration"
      navAriaLabel="Administration navigation"
      navItems={getAdminNavItems('/admin/live-office')}
      title="Live Office"
      subtitle="Read-only department floor plan and grievance digital twin driven by persisted workflow, field dispatch, communications, and evidence records"
      fluid
      headerAction={
        <div className="flex flex-wrap items-center gap-2">
          <label className="sr-only" htmlFor="live-office-dept-select">
            Department
          </label>
          <select
            id="live-office-dept-select"
            aria-label="Select department"
            value={selectedDepartmentId ?? ''}
            onChange={(e) => handleDepartmentChange(e.target.value)}
            disabled={departmentsLoading || departments.length === 0}
            className="h-9 rounded-[var(--ls-radius-control)] border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-3 text-xs font-medium text-[var(--ls-ink)] focus:outline-none focus:ring-2 focus:ring-[var(--ls-brand)]"
          >
            {departments.length === 0 ? (
              <option value="">
                {departmentsLoading ? 'Loading departments…' : 'No departments'}
              </option>
            ) : null}
            {departments.map((dept) => (
              <option key={dept.department_id} value={dept.department_id}>
                {dept.department_code} — {dept.department_name} ({dept.grievance_count})
              </option>
            ))}
          </select>
          <Button
            variant="secondary"
            size="sm"
            onClick={() => {
              if (!selectedDepartmentId) return
              void refreshDepartmentsList()
              void loadSnapshot(selectedDepartmentId)
              void loadStationDetail(
                selectedDepartmentId,
                selectedStationId,
                selectedCaseId,
                historyLimit,
              )
              if (selectedCaseId) {
                void loadCaseTimeline(selectedDepartmentId, selectedCaseId, { incremental: false })
              }
            }}
            disabled={!selectedDepartmentId || snapshotLoading}
          >
            Refresh
          </Button>
          {selectedDeptOption ? (
            <Button
              variant="secondary"
              size="sm"
              onClick={() =>
                navigateSpa(
                  `/admin/departments/${encodeURIComponent(selectedDeptOption.department_code)}`,
                )
              }
            >
              Department workspace
            </Button>
          ) : null}
        </div>
      }
      userLabel={auth.email}
      onSignOut={() => void auth.signOutToLogin()}
      showEmergencyCall={false}
    >
      <div className="space-y-4">
        {departmentsError ? (
          <div
            role="alert"
            className="rounded-lg border border-[var(--ls-state-danger-border)] bg-[var(--ls-state-danger-bg)] px-4 py-3 text-xs text-[var(--ls-state-danger-fg)]"
          >
            {departmentsError}
          </div>
        ) : null}

        {snapshotError ? (
          <div
            role="alert"
            className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-[var(--ls-state-warning-border)] bg-[var(--ls-state-warning-bg)] px-4 py-2.5 text-xs text-[var(--ls-state-warning-fg)]"
          >
            <span>
              {isStale && snapshot
                ? `Showing last synced snapshot (refresh failed): ${snapshotError}`
                : snapshotError}
            </span>
            {selectedDepartmentId ? (
              <Button
                variant="secondary"
                size="sm"
                onClick={() => void loadSnapshot(selectedDepartmentId)}
              >
                Retry
              </Button>
            ) : null}
          </div>
        ) : null}

        {/* Compact KPI strip (always department-wide live totals, never altered by replay/search) */}
        <div className="grid grid-cols-2 gap-3 sm:grid-cols-4 lg:grid-cols-7">
          <div className="rounded-[var(--ls-radius-panel)] border border-[var(--ls-divider)] bg-[var(--ls-surface)] px-3 py-2.5">
            <div className="text-[10px] font-medium text-[var(--ls-muted)]">AI Employee</div>
            <div className="mt-0.5 truncate text-xs font-semibold text-[var(--ls-ink)]">
              {employee ? employee.employee_name : '—'}
            </div>
            <div className="font-mono text-[10px] text-[var(--ls-muted)]">
              {employee?.active_revision_number
                ? `rev ${employee.active_revision_number} · ${employee.status}`
                : employee?.status ?? 'unavailable'}
            </div>
          </div>

          <div className="rounded-[var(--ls-radius-panel)] border border-[var(--ls-divider)] bg-[var(--ls-surface)] px-3 py-2.5">
            <div className="text-[10px] font-medium text-[var(--ls-muted)]">Worker health</div>
            <div className="mt-1">
              <StatusBadge
                label={employee?.worker_freshness ?? 'unknown'}
                tone={formatStatusTone(employee?.worker_freshness ?? 'neutral')}
              />
            </div>
            <div
              className="mt-1 font-mono text-[10px] text-[var(--ls-muted)] tabular-nums"
              title={employee?.instrumentation_note ?? undefined}
            >
              {employee?.daemon_heartbeat_available
                ? formatRelativeAge(employee.heartbeat_age_seconds)
                : `Last job: ${formatRelativeAge(employee?.job_activity_age_seconds)}`}
            </div>
          </div>

          <div className="rounded-[var(--ls-radius-panel)] border border-[var(--ls-divider)] bg-[var(--ls-surface)] px-3 py-2.5">
            <div className="text-[10px] font-medium text-[var(--ls-muted)]">Active tasks</div>
            <div className="mt-0.5 text-lg font-semibold text-[var(--ls-ink)] tabular-nums">
              {counts ? counts.active_tasks : '—'}
            </div>
            <div className="text-[10px] text-[var(--ls-muted)]">Leased right now</div>
          </div>

          <div className="rounded-[var(--ls-radius-panel)] border border-[var(--ls-divider)] bg-[var(--ls-surface)] px-3 py-2.5">
            <div className="text-[10px] font-medium text-[var(--ls-muted)]">Queue / failed</div>
            <div className="mt-0.5 text-lg font-semibold text-[var(--ls-ink)] tabular-nums">
              {counts
                ? counts.queued_jobs + counts.deferred_retry_jobs + counts.failed_or_dlq_jobs
                : '—'}
            </div>
            <div className="font-mono text-[10px] text-[var(--ls-muted)] tabular-nums">
              {counts
                ? `${counts.failed_or_dlq_jobs} open DLQ · ${counts.closed_case_failed_jobs} closed`
                : '—'}
            </div>
          </div>

          <div className="rounded-[var(--ls-radius-panel)] border border-[var(--ls-divider)] bg-[var(--ls-surface)] px-3 py-2.5">
            <div className="text-[10px] font-medium text-[var(--ls-muted)]">Waiting threads</div>
            <div className="mt-0.5 text-lg font-semibold text-[var(--ls-ink)] tabular-nums">
              {counts ? counts.waiting_cases : '—'}
            </div>
            <div className="font-mono text-[10px] text-[var(--ls-muted)] tabular-nums">
              {counts ? `${counts.armed_waits} armed waits` : '—'}
            </div>
          </div>

          <div className="rounded-[var(--ls-radius-panel)] border border-[var(--ls-divider)] bg-[var(--ls-surface)] px-3 py-2.5">
            <div className="text-[10px] font-medium text-[var(--ls-muted)]">Officer review</div>
            <div className="mt-0.5 text-lg font-semibold text-[var(--ls-ink)] tabular-nums">
              {counts ? counts.officer_review_cases : '—'}
            </div>
            <div className="font-mono text-[10px] text-[var(--ls-muted)] tabular-nums">
              {counts ? `${counts.pending_approvals} approvals` : '—'}
            </div>
          </div>

          <div className="rounded-[var(--ls-radius-panel)] border border-[var(--ls-divider)] bg-[var(--ls-surface)] px-3 py-2.5">
            <div className="text-[10px] font-medium text-[var(--ls-muted)]">Memory / SOPs</div>
            <div className="mt-0.5 text-lg font-semibold text-[var(--ls-ink)] tabular-nums">
              {counts ? counts.trusted_memories : '—'}
            </div>
            <div className="font-mono text-[10px] text-[var(--ls-muted)] tabular-nums">
              {counts
                ? `${counts.pending_memories} pending · ${counts.active_knowledge_docs} SOP`
                : '—'}
            </div>
          </div>
        </div>

        {/* Main responsive workspace: stacked (<lg), two-pane (lg..xl), three-pane (xl+) */}
        <div
          className="flex flex-col gap-3 xl:flex-row xl:items-stretch"
          style={{ ['--inspector-w' as string]: `${inspectorWidth}px` }}
        >
          {/* Compact searchable grievance list — strict overflow-x-hidden & break-words */}
          <aside
            aria-label="Department grievances"
            className="flex max-h-[260px] w-full min-w-0 flex-col overflow-hidden rounded-[var(--ls-radius-panel)] border border-[var(--ls-divider)] bg-[var(--ls-surface)] xl:h-[620px] xl:max-h-none xl:w-[236px] xl:shrink-0"
          >
            <div className="space-y-2 border-b border-[var(--ls-divider)] p-3">
              <div className="flex items-center justify-between gap-2">
                <h2 className="text-xs font-semibold text-[var(--ls-ink)]">
                  Cases ({snapshot?.grievances_total ?? 0}
                  {snapshot && snapshot.grievances_total !== snapshot.counts.total_grievances
                    ? `/${snapshot.counts.total_grievances}`
                    : ''}
                  )
                </h2>
                {lastSyncedAt ? (
                  <span className="font-mono text-[10px] text-[var(--ls-muted)] tabular-nums">
                    {new Date(lastSyncedAt).toLocaleTimeString()}
                  </span>
                ) : null}
              </div>
              <input
                type="search"
                aria-label="Search department grievances"
                placeholder="Search ref or title…"
                value={searchInput}
                onChange={(e) => setSearchInput(e.target.value)}
                className="w-full rounded-[var(--ls-radius-control)] border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-2.5 py-1.5 text-xs text-[var(--ls-ink)] placeholder:text-[var(--ls-muted)] focus:outline-none focus:ring-2 focus:ring-[var(--ls-brand)]"
              />
              <select
                aria-label="Filter grievances by status"
                value={statusFilter}
                onChange={(e) => setStatusFilter(e.target.value)}
                className="w-full rounded-[var(--ls-radius-control)] border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-2 py-1 text-[11px] text-[var(--ls-ink)] focus:outline-none focus:ring-2 focus:ring-[var(--ls-brand)]"
              >
                <option value="all">All statuses</option>
                <option value="SUBMITTED">Submitted</option>
                <option value="TRIAGE_PENDING">Triage pending</option>
                <option value="ASSIGNED">Assigned</option>
                <option value="IN_PROGRESS">In progress</option>
                <option value="RESOLUTION_PENDING_REVIEW">Resolution pending review</option>
                <option value="CLOSED">Closed</option>
              </select>
            </div>

            <div className="min-h-0 min-w-0 flex-1 overflow-x-hidden overflow-y-auto">
              {snapshotLoading && !snapshot ? (
                <p className="p-3 text-xs text-[var(--ls-muted)]">Loading cases…</p>
              ) : !snapshot || snapshot.grievances.length === 0 ? (
                <p className="p-3 text-xs text-[var(--ls-muted)]">
                  No grievances match the current filter in this department.
                </p>
              ) : (
                <ul className="divide-y divide-[var(--ls-divider)]">
                  {snapshot.grievances.map((g) => {
                    const selected = selectedCaseId === g.case_id
                    return (
                      <li key={g.case_id} className="min-w-0 overflow-hidden">
                        <button
                          type="button"
                          onClick={() => handleSelectCase(g.case_id)}
                          className={`w-full min-w-0 space-y-1 overflow-hidden px-3 py-2.5 text-left transition-colors ${
                            selected
                              ? 'border-l-2 border-[var(--ls-heading)] bg-[var(--ls-selected)]'
                              : 'border-l-[3px] border-transparent hover:bg-[var(--ls-hover)]'
                          }`}
                        >
                          <div className="flex min-w-0 items-center justify-between gap-1.5">
                            <span className="truncate font-mono text-[10px] font-semibold text-[var(--ls-brand)]">
                              {g.tracking_ref}
                            </span>
                            <span className="shrink-0 rounded bg-[var(--ls-surface-subtle)] px-1.5 py-0.5 font-mono text-[9px] font-medium text-[var(--ls-ink-secondary)]">
                              {g.priority}
                            </span>
                          </div>
                          <p className="line-clamp-2 break-words text-xs font-medium leading-snug text-[var(--ls-ink)]">
                            {g.title}
                          </p>
                          <div className="flex min-w-0 flex-wrap gap-1">
                            <StatusBadge
                              label={g.canonical_status}
                              tone={formatStatusTone(g.canonical_status)}
                              className="max-w-full truncate"
                            />
                          </div>
                          <div className="flex min-w-0 flex-wrap items-center gap-x-2 gap-y-0.5 break-words font-mono text-[10px] text-[var(--ls-muted)]">
                            <span>{g.activity_label}</span>
                            {g.epoch !== null ? <span>e{g.epoch}</span> : null}
                            {g.sla_due_at ? (
                              <span>due {new Date(g.sla_due_at).toLocaleDateString()}</span>
                            ) : null}
                          </div>
                        </button>
                      </li>
                    )
                  })}
                </ul>
              )}
            </div>
          </aside>

          {/* Center floor plan (with docked Replay toolbar!) + Recent Activity feed */}
          <div className="flex min-w-0 flex-1 flex-col gap-3 lg:flex-row xl:contents">
            <div className="min-w-0 flex-1 space-y-3 xl:min-w-[440px]">
              {/* Accessible quick-switch strip for every counter/stop (desktop + mobile) */}
              {snapshot ? (
                <nav
                  aria-label="Workstation counters"
                  className="flex flex-wrap items-center gap-1.5 rounded-[var(--ls-radius-panel)] border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-2"
                >
                  {OFFICE_STATION_LAYOUT.map((st) => {
                    const sum = snapshot.stations.find((s) => s.station_id === st.stationId)
                    const active = selectedStationId === st.stationId
                    const avail = sum?.availability ?? 'ready'
                    const badgeCount =
                      st.stationId === 'queue'
                        ? (sum?.queue_count ?? 0) + (sum?.waiting_count ?? 0)
                        : st.stationId === 'officer_review'
                          ? (sum?.queue_count ?? 0) + (sum?.waiting_count ?? 0)
                          : st.stationId === 'field_ops'
                            ? (sum?.active_count ?? 0) +
                              (sum?.queue_count ?? 0) +
                              (sum?.waiting_count ?? 0)
                            : sum?.history_count ?? 0
                    const dotColor =
                      avail === 'ready' ? 'var(--ls-state-success-icon)' : 'var(--ls-muted)'
                    return (
                      <button
                        key={st.stationId}
                        type="button"
                        aria-pressed={active}
                        onClick={() => {
                          setSelectedStationId(st.stationId)
                          setHistoryLimit(20)
                        }}
                        className={`inline-flex items-center gap-1.5 rounded-[var(--ls-radius-control)] border px-2 py-1 text-[11px] font-medium transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--ls-brand)] ${
                          active
                            ? 'border-[var(--ls-brand)] bg-[var(--ls-brand)] text-[var(--ls-on-brand)]'
                            : 'border-[var(--ls-divider)] bg-[var(--ls-canvas)] text-[var(--ls-ink-secondary)] hover:bg-[var(--ls-hover)]'
                        }`}
                      >
                        <span
                          className="h-1.5 w-1.5 shrink-0 rounded-full"
                          style={{ backgroundColor: active ? 'var(--ls-on-brand)' : dotColor }}
                        />
                        <span>{st.shortLabel}</span>
                        <span
                          className={`font-mono text-[10px] tabular-nums ${
                            active ? 'text-[var(--ls-on-brand)]/85' : 'text-[var(--ls-muted)]'
                          }`}
                        >
                          {badgeCount}
                        </span>
                      </button>
                    )
                  })}
                </nav>
              ) : null}

              {snapshot ? (
                <PixelOfficeCanvas
                  departmentCode={snapshot.department_code}
                  employee={snapshot.employee}
                  stations={snapshot.stations}
                  selectedStationId={selectedStationId}
                  onSelectStation={(stId) => {
                    setSelectedStationId(stId)
                    setHistoryLimit(20)
                  }}
                  animatedStationId={animatedStationId}
                  animatedActivityLabel={animatedActivityLabel}
                  animatedCaseRef={animatedCaseRef}
                  animatedIsWorking={animatedIsWorking}
                  isReplayMode={isReplayMode}
                  catchupQueueCount={catchupQueue.length}
                  activeWaitSummary={timeline?.active_wait_summary ?? null}
                  replayToolbar={replayToolbar}
                />
              ) : (
                <div className="flex h-[320px] items-center justify-center rounded-[var(--ls-radius-panel)] border border-[var(--ls-divider)] bg-[var(--ls-surface)] text-xs text-[var(--ls-muted)]">
                  {snapshotLoading
                    ? 'Loading department floor plan…'
                    : 'Select a department to inspect its Live Office.'}
                </div>
              )}

              {/* Recent department event feed */}
              {snapshot ? (
                <section
                  aria-label="Recent department activity"
                  className="rounded-[var(--ls-radius-panel)] border border-[var(--ls-divider)] bg-[var(--ls-surface)]"
                >
                  <div className="flex items-center justify-between border-b border-[var(--ls-divider)] px-4 py-2">
                    <h2 className="text-xs font-semibold text-[var(--ls-ink)]">Event feed</h2>
                    <span className="font-mono text-[10px] text-[var(--ls-muted)]">
                      Read-only snapshot · watermark {snapshot.snapshot_watermark.slice(11, 19)} UTC
                    </span>
                  </div>
                  {snapshot.recent_activity.length === 0 ? (
                    <p className="px-4 py-3 text-xs text-[var(--ls-muted)]">
                      No recent persisted events for {snapshot.department_code}.
                    </p>
                  ) : (
                    <ul className="max-h-[176px] divide-y divide-[var(--ls-divider)] overflow-y-auto">
                      {snapshot.recent_activity.map((ev) => (
                        <li
                          key={ev.event_id}
                          className="flex flex-wrap items-center justify-between gap-2 px-4 py-2 text-xs"
                        >
                          <div className="min-w-0 flex-1 space-y-0.5">
                            <div className="flex flex-wrap items-center gap-1.5">
                              <span className="font-medium text-[var(--ls-ink)]">
                                {ev.activity_label}
                              </span>
                              {ev.tracking_ref ? (
                                <button
                                  type="button"
                                  onClick={() => ev.case_id && handleSelectCase(ev.case_id)}
                                  className="font-mono text-[10px] text-[var(--ls-brand)] hover:underline"
                                >
                                  {ev.tracking_ref}
                                </button>
                              ) : null}
                              <button
                                type="button"
                                onClick={() => {
                                  setSelectedStationId(ev.station_id)
                                  setInspectorTab('history')
                                }}
                                className="rounded bg-[var(--ls-surface-subtle)] px-1.5 py-0.5 font-mono text-[9px] text-[var(--ls-ink-secondary)] hover:bg-[var(--ls-surface-muted)]"
                              >
                                {ev.station_id}
                              </button>
                            </div>
                            <p className="truncate text-[11px] text-[var(--ls-muted)]">
                              {ev.summary}
                            </p>
                          </div>
                          <span className="shrink-0 font-mono text-[10px] text-[var(--ls-muted)] tabular-nums">
                            {new Date(ev.timestamp).toLocaleTimeString()}
                          </span>
                        </li>
                      ))}
                    </ul>
                  )}
                </section>
              ) : null}
            </div>

            {/* Keyboard-accessible drag divider (desktop xl+) */}
            <div
              role="separator"
              aria-orientation="vertical"
              aria-label="Resize workstation inspector"
              aria-valuemin={INSPECTOR_MIN_WIDTH}
              aria-valuemax={INSPECTOR_MAX_WIDTH}
              aria-valuenow={inspectorWidth}
              tabIndex={0}
              onPointerDown={(e) => {
                dragStartRef.current = { x: e.clientX, startWidth: inspectorWidth }
              }}
              onKeyDown={(e) => {
                if (e.key === 'ArrowLeft') {
                  e.preventDefault()
                  setInspectorWidth((w) => Math.min(INSPECTOR_MAX_WIDTH, w + 16))
                } else if (e.key === 'ArrowRight') {
                  e.preventDefault()
                  setInspectorWidth((w) => Math.max(INSPECTOR_MIN_WIDTH, w - 16))
                }
              }}
              className="hidden w-2 shrink-0 cursor-col-resize rounded bg-transparent hover:bg-[var(--ls-brand)]/30 focus-visible:bg-[var(--ls-brand)]/40 focus-visible:outline-none xl:block"
            />

            {/* Right resizable, independently scrolling Workstation Inspector */}
            <div className="h-[540px] w-full shrink-0 lg:h-[580px] lg:w-[var(--inspector-w)] xl:h-[620px]">
              <WorkstationInspector
                selectedStationLabel={
                  OFFICE_STATION_LAYOUT.find((s) => s.stationId === selectedStationId)?.shortLabel
                }
                detail={
                  stationDetail &&
                  stationDetail.department_id === selectedDepartmentId &&
                  stationDetail.station_id === selectedStationId
                    ? stationDetail
                    : null
                }
                loading={stationLoading}
                error={stationError}
                activeTab={inspectorTab}
                onTabChange={setInspectorTab}
                onSelectCase={handleSelectCase}
                onLoadMoreHistory={() => setHistoryLimit((n) => Math.min(50, n + 20))}
                onRetry={() => {
                  if (!selectedDepartmentId) return
                  void loadStationDetail(
                    selectedDepartmentId,
                    selectedStationId,
                    selectedCaseId,
                    historyLimit,
                  )
                }}
              />
            </div>
          </div>
        </div>

        {/* Selected Case Digital Twin Timeline (synchronized with docked Replay controls above) */}
        {selectedCaseId ? (
          <CaseDigitalTwinTimeline
            timeline={timeline}
            loading={timelineLoading}
            error={timelineError}
            selectedEpoch={selectedEpoch}
            onEpochChange={(ep) => {
              setSelectedEpoch(ep)
              setIsPlaying(false)
              setReplayIndex(0)
            }}
            isReplayMode={isReplayMode}
            replayIndex={clampedReplayIndex}
            onToggleReplay={handleToggleReplay}
            onJumpToEvent={(idx) => {
              setIsPlaying(false)
              setIsReplayMode(true)
              setReplayIndex(idx)
            }}
            onClose={handleCloseTimeline}
            onRetry={() => {
              if (!selectedDepartmentId || !selectedCaseId) return
              void loadCaseTimeline(selectedDepartmentId, selectedCaseId, { incremental: false })
            }}
          />
        ) : null}

        <AdminVoiceEventsPanel departmentId={selectedDepartmentId} />
      </div>
    </WorkspaceShell>
  )
}
