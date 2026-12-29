import React, { Suspense, lazy, useCallback, useContext, useEffect, useMemo, useRef, useState } from 'react'
import gsap from 'gsap'
import { AccessibilityProvider } from '../../accessibility/AccessibilityContext'
import { WorkspaceShell } from '../../components/WorkspaceShell'
import { LocaleProvider } from '../../i18n/LocaleContext'
import { useLocale } from '../../i18n/localeContextState'
import {
  processAuthCallbackAndRestoreSession,
  signOutAndRedirectToLogin,
  subscribeCitizenAuthState,
  type CitizenAuthSession,
} from '../../services/authService'
import { StaffScopeContext } from '../../services/staffScopeContext'
import { fetchAgentRegistry, type AgentRegistryResponse } from '../agent-operations/api'
import { navigateSpa } from '../ai-support/tourEngine'
import { CitizenLoginPage } from '../public/AuthPages'
import {
  contractorMilestones,
  deduplicateAndSortEvents,
  fetchIntegrationStatus,
  fetchUnifiedTimeline,
  type IntegrationReadinessResponse,
  type SharedDomainEvent,
  type SourceGroup,
} from './agenticApi'
import {
  STATE_VISUALS,
  WORKFLOW_STATIONS,
  workflowStage,
  deriveStationStates,
  hasRejectionOrReassignment,
  type StationId,
} from './agenticEventMapper'
import { fetchContractorWorkspace } from '../contractor-portal/contractorApi'
import { fetchOfficerCommandCenter, type OfficerCommandCenterResponse } from './group2Api'
import { getOfficerNavItems, getOfficerUserMenuItems } from './officerNav'
import { getCachedOfficerIsAdmin } from './officerScopeCache'
import { OfficerShellSkeleton } from './OfficerSkeleton'

const AgenticDigitalTwin3D = lazy(() => import('./AgenticDigitalTwin3D'))

const SYNC_INTERVAL_MS = 12000

const SOURCE_LABELS: Record<SourceGroup, string> = {
  group2_approval: 'Group 2 Approval',
  group3_agent: 'Group 3 Agent',
  group4_work_order: 'Group 4 Work Order',
}

export const AgenticCommandCenterContent: React.FC = () => {
  const { formatDateTime } = useLocale()
  const staffScope = useContext(StaffScopeContext)
  const isAdmin = Boolean(staffScope?.isAdmin) || getCachedOfficerIsAdmin()
  const rootRef = useRef<HTMLDivElement | null>(null)

  const [authSession, setAuthSession] = useState<CitizenAuthSession | null>(null)
  const [authChecking, setAuthChecking] = useState(true)

  const [ccData, setCcData] = useState<OfficerCommandCenterResponse | null>(null)
  const [registry, setRegistry] = useState<AgentRegistryResponse | null>(null)
  const [readiness, setReadiness] = useState<IntegrationReadinessResponse | null>(null)
  const [selectedRef, setSelectedRef] = useState<string>('')
  const [events, setEvents] = useState<SharedDomainEvent[]>([])
  const [timelineError, setTimelineError] = useState<string | null>(null)

  const [selectedStation, setSelectedStation] = useState<StationId>('ai_understanding')
  const [sourceFilter, setSourceFilter] = useState<'all' | SourceGroup>('all')
  const [deptFilter, setDeptFilter] = useState<string>('')
  const [priorityFilter, setPriorityFilter] = useState<string>('')
  const [expandedEventId, setExpandedEventId] = useState<string | null>(null)
  const [isFullscreen, setIsFullscreen] = useState(false)
  const [replayIndex, setReplayIndex] = useState<number | null>(null)
  const [replayPlaying, setReplayPlaying] = useState(false)
  const [replaySpeed, setReplaySpeed] = useState<1 | 2>(1)
  const [autoSync, setAutoSync] = useState(true)
  const [reducedMotion, setReducedMotion] = useState(() =>
    typeof window !== 'undefined' && typeof window.matchMedia === 'function'
      ? window.matchMedia('(prefers-reduced-motion: reduce)').matches
      : false,
  )
  const [syncing, setSyncing] = useState(false)
  const [lastSyncedAt, setLastSyncedAt] = useState<string | null>(null)
  const [loadError, setLoadError] = useState<string | null>(null)

  useEffect(() => {
    let active = true
    void processAuthCallbackAndRestoreSession().then((res) => {
      if (!active) return
      setAuthSession(res.session)
      setAuthChecking(false)
    })
    const unsub = subscribeCitizenAuthState((next) => {
      if (!active) return
      setAuthSession(next)
    })
    return () => {
      active = false
      unsub()
    }
  }, [])

  const requestId = useRef(0)
  const loadSnapshot = useCallback(async (grievanceRefOverride?: string) => {
    const current = ++requestId.current
    setSyncing(true)
    const failures: string[] = []
    try {
      const [ccRes, regRes, intRes] = await Promise.allSettled([
        fetchOfficerCommandCenter(),
        fetchAgentRegistry(),
        fetchIntegrationStatus(),
      ])

      if (current !== requestId.current) return
      let nextRef = grievanceRefOverride ?? ''
      if (ccRes.status === 'fulfilled') {
        setCcData(ccRes.value)
        if (!nextRef) {
          nextRef =
            ccRes.value.pending_actions[0]?.tracking_ref ||
            ccRes.value.recent_activity[0]?.tracking_ref ||
            ''
        }
      } else {
        failures.push('Unable to load Officer Command Center snapshot.')
      }

      setRegistry(regRes.status === 'fulfilled' ? regRes.value : null)
      setReadiness(intRes.status === 'fulfilled' ? intRes.value : null)
      if (regRes.status === 'rejected' || !regRes.value.data_available) failures.push('Agent registry unavailable.')
      if (intRes.status === 'rejected') failures.push('Integration status unavailable.')

      if (nextRef) {
        setSelectedRef((prev) => prev || nextRef)
        try {
          const [tl, workspace] = await Promise.all([
            fetchUnifiedTimeline(nextRef),
            fetchContractorWorkspace({ grievanceRefOrId: nextRef }).catch(() => null),
          ])
          if (current !== requestId.current) return
          const records = tl.events.filter((event) => event.grievance_id === tl.grievance_id)
          const milestones = workspace ? contractorMilestones(workspace, tl.grievance_id, records) : []
          setEvents(deduplicateAndSortEvents([...records, ...milestones]))
          if (!workspace) failures.push('Contractor communications and evidence unavailable.')
          if (!tl.data_available) failures.push(tl.unavailable_reason ?? 'Timeline partially unavailable.')
          setTimelineError(null)
        } catch (err) {
          if (current !== requestId.current) return
          setEvents([])
          failures.push('Unable to synchronize workflow events.')
          setTimelineError(err instanceof Error ? err.message : 'Unable to load unified timeline.')
        }
      } else {
        setEvents([])
      }
      setLoadError(failures.join(' ') || null)
      if (!failures.length) setLastSyncedAt(new Date().toISOString())
    } finally {
      if (current === requestId.current) setSyncing(false)
    }
  }, [])

  // Initial load + adaptive polling sync (pauses on hidden tab or manual pause)
  useEffect(() => {
    if (!authSession?.isAuthenticated) return
    queueMicrotask(() => {
      void loadSnapshot(selectedRef || undefined)
    })
    if (!autoSync) return

    const tick = () => {
      if (document.visibilityState === 'visible') {
        void loadSnapshot(selectedRef || undefined)
      }
    }
    const timer = window.setInterval(tick, SYNC_INTERVAL_MS)
    return () => window.clearInterval(timer)
  }, [authSession?.isAuthenticated, autoSync, selectedRef, loadSnapshot])

  // GSAP subtle entrance choreography
  useEffect(() => {
    if (!rootRef.current || reducedMotion) return
    const ctx = gsap.context(() => {
      gsap.from('.ls-agentic-panel', {
        y: 16,
        opacity: 0,
        duration: 0.55,
        ease: 'power3.out',
        stagger: 0.06,
      })
    }, rootRef)
    return () => ctx.revert()
  }, [reducedMotion])

  // Build selectable grievances list from real Command Center records
  const availableGrievances = useMemo(() => {
    const map = new Map<string, { ref: string; title: string; status: string; priority?: string | null; dept?: string | null }>()
    for (const pa of ccData?.pending_actions ?? []) {
      map.set(pa.tracking_ref, {
        ref: pa.tracking_ref,
        title: pa.title,
        status: pa.canonical_status,
        priority: pa.priority,
        dept: pa.department_name,
      })
    }
    for (const act of ccData?.recent_activity ?? []) {
      if (!map.has(act.tracking_ref)) {
        map.set(act.tracking_ref, {
          ref: act.tracking_ref,
          title: act.title,
          status: 'ACTIVE',
        })
      }
    }
    return Array.from(map.values())
  }, [ccData])

  const filteredGrievances = useMemo(() => {
    return availableGrievances.filter((g) => {
      if (deptFilter && (g.dept ?? '') !== deptFilter) return false
      if (priorityFilter && (g.priority ?? '').toUpperCase() !== priorityFilter) return false
      return true
    })
  }, [availableGrievances, deptFilter, priorityFilter])

  const uniqueDepts = useMemo(() => {
    const s = new Set<string>()
    for (const g of availableGrievances) if (g.dept) s.add(g.dept)
    return Array.from(s).sort()
  }, [availableGrievances])

  const activeGrievance =
    filteredGrievances.find((g) => g.ref === selectedRef) ||
    availableGrievances.find((g) => g.ref === selectedRef) ||
    (!selectedRef && filteredGrievances[0]) ||
    null
  // Real historical replay slice — NEVER triggers any backend mutations
  const visibleEvents = useMemo(() => {
    if (replayIndex === null) return events
    return events.slice(0, Math.max(0, Math.min(replayIndex + 1, events.length)))
  }, [events, replayIndex])

  useEffect(() => {
    if (!replayPlaying || replayIndex === null || events.length === 0) return
    const timer = window.setInterval(() => {
      setReplayIndex((prev) => {
        if (prev === null || prev >= events.length - 1) {
          setReplayPlaying(false)
          return events.length - 1
        }
        const next = prev + 1
        const stage = workflowStage(events[next])
        if (stage) setSelectedStation(stage)
        return next
      })
    }, 1600 / replaySpeed)
    return () => window.clearInterval(timer)
  }, [replayPlaying, replayIndex, events, replaySpeed])

  const toggleFullscreen = useCallback(() => {
    const el = rootRef.current
    if (!el || typeof document === 'undefined') return
    if (document.fullscreenElement) {
      void document.exitFullscreen?.()
      setIsFullscreen(false)
    } else if (el.requestFullscreen) {
      void el.requestFullscreen().then(() => setIsFullscreen(true)).catch(() => setIsFullscreen((v) => !v))
    } else {
      setIsFullscreen((v) => !v)
    }
  }, [])

  useEffect(() => {
    const onFs = () => setIsFullscreen(Boolean(document.fullscreenElement))
    document.addEventListener('fullscreenchange', onFs)
    return () => document.removeEventListener('fullscreenchange', onFs)
  }, [])

  const selectedStationIdx = WORKFLOW_STATIONS.findIndex((s) => s.id === selectedStation)
  const stepStation = (delta: number) => {
    const nextIdx = (selectedStationIdx + delta + WORKFLOW_STATIONS.length) % WORKFLOW_STATIONS.length
    setSelectedStation(WORKFLOW_STATIONS[nextIdx].id)
  }

  const stationStates = useMemo(
    () => deriveStationStates(visibleEvents, replayIndex === null ? activeGrievance?.status : null),
    [visibleEvents, activeGrievance?.status, replayIndex],
  )
  const hasRejection = useMemo(() => hasRejectionOrReassignment(visibleEvents), [visibleEvents])

  const selectedStationData = stationStates[selectedStation]
  const selectedSpec = STATE_VISUALS[selectedStationData.state]

  const filteredEvents = useMemo(
    () => (sourceFilter === 'all' ? visibleEvents : visibleEvents.filter((ev) => ev.source_group === sourceFilter)),
    [visibleEvents, sourceFilter],
  )

  const activeStages = useMemo(
    () => WORKFLOW_STATIONS.filter(({ id }) => stationStates[id].state !== 'idle').length,
    [stationStates],
  )

  if (authChecking) {
    return <OfficerShellSkeleton label="Loading Agentic Operations Command Center..." activePath="/officer/agentic" />
  }

  if (!authSession?.isAuthenticated) {
    return (
      <div className="min-h-screen bg-[var(--ls-surface-paper)]">
        <CitizenLoginPage initialMode="officer" />
      </div>
    )
  }

  return (
    <WorkspaceShell
      workspaceLabel="AGENTIC OPERATIONS"
      breadcrumb="LOKSUNO / OFFICER / AGENTIC MODE"
      title="Agentic Operations Command Center"
      subtitle="Live 3D digital twin driven by real backend grievance, agent execution, approval, and work-order events. Intelligence is not Authority."
      navItems={getOfficerNavItems('/officer/agentic', { isAdmin })}
      userMenuItems={getOfficerUserMenuItems()}
      userLabel={authSession.email}
      onSignOut={() => void signOutAndRedirectToLogin('/officer/agentic')}
      showEmergencyCall={false}
    >
      <div
        ref={rootRef}
        className={`space-y-5 ${
          isFullscreen
            ? 'fixed inset-0 z-50 overflow-y-auto bg-[var(--ls-canvas)] p-4 sm:p-6'
            : ''
        }`}
      >
        {/* A. TOP OPERATIONS HEADER */}
        <section className="ls-agentic-panel flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-4 shadow-xs">
          <div className="flex flex-wrap items-center gap-3">
            <span className="inline-flex items-center gap-1.5 rounded-full border border-cyan-300/70 bg-cyan-50 px-3 py-1 text-[11px] font-semibold text-cyan-900">
              <span className={`h-2 w-2 rounded-full bg-cyan-600 ${autoSync && !loadError && lastSyncedAt ? 'animate-pulse' : ''}`} />
              <span>{!autoSync ? 'Sync Paused' : loadError ? 'Sync degraded' : lastSyncedAt ? 'Live Sync Active' : 'Connecting'}</span>
            </span>

            <div className="flex flex-wrap items-center gap-4 text-xs">
              <span>
                <span className="text-[var(--ls-muted)]">Agents: </span>
                <strong className="font-mono text-[var(--ls-ink)]">
                  {registry?.data_available ? `${registry.active_count}/${registry.total_registered}` : '—'}
                </strong>
              </span>
              <span>
                <span className="text-[var(--ls-muted)]">In Scope: </span>
                <strong className="font-mono text-[var(--ls-ink)]">{ccData?.metrics.total_in_scope ?? '—'}</strong>
              </span>
              <span>
                <span className="text-[var(--ls-muted)]">Active: </span>
                <strong className="font-mono text-[#0e7490]">{ccData?.metrics.in_progress ?? '—'}</strong>
              </span>
              <span>
                <span className="text-[var(--ls-muted)]">Pending Review: </span>
                <strong className="font-mono text-[var(--ls-state-warning-fg)]">
                  {ccData?.metrics.pending_review ?? '—'}
                </strong>
              </span>
              <span>
                <span className="text-[var(--ls-muted)]">Completed: </span>
                <strong className="font-mono text-[var(--ls-state-success-fg)]">
                  {ccData?.metrics.resolved ?? '—'}
                </strong>
              </span>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            {lastSyncedAt ? (
              <span className="font-mono text-[10px] text-[var(--ls-muted)]">
                Synced {formatDateTime(lastSyncedAt)}
              </span>
            ) : null}
            <button
              type="button"
              onClick={() => setAutoSync((v) => !v)}
              className="rounded-lg border border-[var(--ls-divider)] bg-[var(--ls-canvas)] px-2.5 py-1.5 text-xs font-medium text-[var(--ls-ink)] hover:bg-[var(--ls-hover)]"
            >
              {autoSync ? 'Pause Sync' : 'Resume Sync'}
            </button>
            <button
              type="button"
              onClick={() => setReducedMotion((v) => !v)}
              className="rounded-lg border border-[var(--ls-divider)] bg-[var(--ls-canvas)] px-2.5 py-1.5 text-xs font-medium text-[var(--ls-ink)] hover:bg-[var(--ls-hover)]"
            >
              {reducedMotion ? 'Motion Off' : 'Motion On'}
            </button>
            <button
              type="button"
              onClick={() => void loadSnapshot(selectedRef || undefined)}
              disabled={syncing}
              className="rounded-lg bg-[var(--ls-brand)] px-3 py-1.5 text-xs font-semibold text-[var(--ls-on-brand)] hover:bg-[var(--ls-brand-hover)] disabled:opacity-60"
            >
              {syncing ? 'Refreshing…' : 'Refresh'}
            </button>
            <button
              type="button"
              onClick={() => navigateSpa('/officer')}
              className="rounded-lg border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-3 py-1.5 text-xs font-semibold text-[var(--ls-ink)] hover:bg-[var(--ls-hover)]"
            >
              Return to Manual
            </button>
          </div>
        </section>

        {loadError ? (
          <div role="alert" className="rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-xs text-red-900">
            {loadError}
          </div>
        ) : null}

        {/* Main 12-Col Grid: Central 3D Twin + Live Agent Activity Panel */}
        <div className="grid grid-cols-1 gap-5 xl:grid-cols-12">
          {/* B. CENTRAL 3D DIGITAL TWIN + Selected Station Inspector */}
          <div className="ls-agentic-panel space-y-4 xl:col-span-8">
            <Suspense
              fallback={
                <div className="flex h-[380px] items-center justify-center rounded-2xl border border-[var(--ls-divider)] bg-[var(--ls-surface-subtle)] text-xs font-semibold text-[var(--ls-brand)]">
                  Loading 3D Digital Twin…
                </div>
              }
            >
              <AgenticDigitalTwin3D
                stationStates={stationStates}
                selectedStationId={selectedStation}
                onSelectStation={setSelectedStation}
                hasRejection={hasRejection}
                reducedMotion={reducedMotion}
                onToggleFullscreen={toggleFullscreen}
                isFullscreen={isFullscreen}
              />
            </Suspense>

            {/* Selected 3D Station Contextual Inspection Drawer */}
            <section className="rounded-2xl border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-4 shadow-xs">
              <div className="flex flex-wrap items-start justify-between gap-3 border-b border-[var(--ls-divider)] pb-3">
                <div>
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="font-mono text-[10px] font-bold uppercase tracking-wider text-[var(--ls-brand)]">
                      Station 0{selectedStationData.meta.order}
                    </span>
                    <span className={`rounded-full border px-2.5 py-0.5 text-[10px] font-semibold ${selectedSpec.badgeClass}`}>
                      {selectedSpec.icon} {selectedSpec.label}
                    </span>
                  </div>
                  <h2 className="mt-1 text-base font-semibold text-[var(--ls-ink)]">
                    {selectedStationData.meta.label}
                  </h2>
                  <p className="text-xs text-[var(--ls-muted)]">{selectedStationData.meta.role}</p>
                </div>
                <div className="flex flex-wrap items-center gap-2">
                  <button
                    type="button"
                    onClick={() => stepStation(-1)}
                    className="rounded-lg border border-[var(--ls-divider)] bg-[var(--ls-canvas)] px-2.5 py-1.5 text-xs font-medium text-[var(--ls-ink)] hover:bg-[var(--ls-hover)]"
                  >
                    ← Prev Stage
                  </button>
                  <button
                    type="button"
                    onClick={() => stepStation(1)}
                    className="rounded-lg border border-[var(--ls-divider)] bg-[var(--ls-canvas)] px-2.5 py-1.5 text-xs font-medium text-[var(--ls-ink)] hover:bg-[var(--ls-hover)]"
                  >
                    Next Stage →
                  </button>
                  {activeGrievance ? (
                    <button
                      type="button"
                      onClick={() => navigateSpa(`/officer/grievances/${encodeURIComponent(activeGrievance.ref)}`)}
                      className="rounded-lg border border-[var(--ls-brand)] px-3 py-1.5 text-xs font-semibold text-[var(--ls-brand)] hover:bg-[var(--ls-selected)]"
                    >
                      Open in Manual Workspace →
                    </button>
                  ) : null}
                </div>
              </div>

              <div className="mt-3 grid grid-cols-1 gap-3 text-xs sm:grid-cols-3">
                <div className="rounded-lg border border-[var(--ls-divider)] bg-[var(--ls-canvas)] p-2.5">
                  <span className="block text-[10px] font-semibold uppercase text-[var(--ls-muted)]">
                    Events Recorded
                  </span>
                  <span className="font-mono text-sm font-semibold text-[var(--ls-ink)]">
                    {selectedStationData.eventCount}
                  </span>
                </div>
                <div className="rounded-lg border border-[var(--ls-divider)] bg-[var(--ls-canvas)] p-2.5">
                  <span className="block text-[10px] font-semibold uppercase text-[var(--ls-muted)]">
                    Delivery Status
                  </span>
                  <span className="font-mono text-xs font-semibold text-[var(--ls-ink)]">
                    {selectedStationData.deliveryStatus ?? 'Not recorded'}
                  </span>
                </div>
                <div className="rounded-lg border border-[var(--ls-divider)] bg-[var(--ls-canvas)] p-2.5">
                  <span className="block text-[10px] font-semibold uppercase text-[var(--ls-muted)]">
                    Contractor Response
                  </span>
                  <span className="font-mono text-xs font-semibold text-[var(--ls-ink)]">
                    {selectedStationData.contractorResponse ?? 'No response yet'}
                  </span>
                </div>
              </div>
              <p className="mt-3 text-xs text-[var(--ls-ink-secondary)]">
                {selectedStationData.lastSummary}
              </p>
            </section>
          </div>

          {/* C. LIVE AGENT ACTIVITY PANEL + D. GRIEVANCE EXECUTION SELECTOR */}
          <div className="ls-agentic-panel space-y-4 xl:col-span-4">
            {/* Grievance Execution Panel */}
            <section className="rounded-2xl border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-4 shadow-xs space-y-3">
              <div className="flex items-center justify-between">
                <h2 className="text-sm font-semibold text-[var(--ls-ink)]">Active Grievance</h2>
                <span className="font-mono text-[10px] font-semibold text-[var(--ls-brand)]">
                  {activeStages}/9 stages active
                </span>
              </div>

              {availableGrievances.length === 0 ? (
                <p className="rounded-lg border border-dashed border-[var(--ls-divider)] p-3 text-xs text-[var(--ls-muted)]">
                  No active grievances returned in your current officer scope.
                </p>
              ) : (
                <>
                  <div className="grid grid-cols-2 gap-2">
                    <select
                      aria-label="Filter grievances by department"
                      value={deptFilter}
                      onChange={(e) => setDeptFilter(e.target.value)}
                      className="rounded-lg border border-[var(--ls-divider)] bg-[var(--ls-canvas)] px-2 py-1.5 text-[11px] text-[var(--ls-ink)]"
                    >
                      <option value="">All Departments</option>
                      {uniqueDepts.map((d) => (
                        <option key={d} value={d}>{d}</option>
                      ))}
                    </select>
                    <select
                      aria-label="Filter grievances by priority"
                      value={priorityFilter}
                      onChange={(e) => setPriorityFilter(e.target.value)}
                      className="rounded-lg border border-[var(--ls-divider)] bg-[var(--ls-canvas)] px-2 py-1.5 text-[11px] text-[var(--ls-ink)]"
                    >
                      <option value="">All Priorities</option>
                      {['CRITICAL', 'HIGH', 'MEDIUM', 'LOW'].map((p) => (
                        <option key={p} value={p}>{p}</option>
                      ))}
                    </select>
                  </div>
                  <select
                    aria-label="Select grievance for digital twin inspection"
                    value={selectedRef}
                    onChange={(e) => {
                      requestId.current++
                      setEvents([])
                      setLastSyncedAt(null)
                      setTimelineError(null)
                      setSelectedStation('ai_understanding')
                      setSelectedRef(e.target.value)
                      setReplayIndex(null)
                      setReplayPlaying(false)
                    }}
                    className="w-full rounded-lg border border-[var(--ls-divider)] bg-[var(--ls-canvas)] px-3 py-2 text-xs font-medium text-[var(--ls-ink)]"
                  >
                    {filteredGrievances.map((g) => (
                      <option key={g.ref} value={g.ref}>
                        {g.ref} — {g.title.slice(0, 42)}
                      </option>
                    ))}
                  </select>
                  {activeGrievance ? (
                    <div className="space-y-1.5 rounded-xl border border-[var(--ls-divider)] bg-[var(--ls-canvas)] p-3 text-xs">
                      <div className="flex items-center justify-between gap-2">
                        <span className="font-mono font-semibold text-[var(--ls-brand)]">
                          {activeGrievance.ref}
                        </span>
                        <span className="rounded bg-[var(--ls-surface-subtle)] px-1.5 py-0.5 font-mono text-[10px] font-semibold text-[var(--ls-ink-secondary)]">
                          {activeGrievance.status}
                        </span>
                      </div>
                      <p className="font-medium text-[var(--ls-ink)]">{activeGrievance.title}</p>
                      <div className="flex flex-wrap gap-3 text-[11px] text-[var(--ls-muted)]">
                        {activeGrievance.dept ? <span>Dept: {activeGrievance.dept}</span> : null}
                        {activeGrievance.priority ? <span>Priority: {activeGrievance.priority}</span> : null}
                      </div>
                    </div>
                  ) : null}
                </>
              )}
            </section>

            {/* Live Agent Activity Panel */}
            <section className="rounded-2xl border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-4 shadow-xs space-y-3">
              <div className="flex items-center justify-between">
                <h2 className="text-sm font-semibold text-[var(--ls-ink)]">Registered AI Agents</h2>
                <span className="font-mono text-[10px] text-[var(--ls-muted)]">
                  {registry?.data_available ? `${registry.total_registered} total` : 'Unavailable'}
                </span>
              </div>

              {!registry || registry.agents.length === 0 ? (
                <p className="rounded-lg border border-dashed border-[var(--ls-divider)] p-3 text-xs text-[var(--ls-muted)]">
                  {registry?.unavailable_reason ||
                    'No registered agents returned from /officer/ai/registry.'}
                </p>
              ) : (
                <ul className="max-h-[290px] space-y-2 overflow-y-auto pr-1">
                  {registry.agents.map((ag) => (
                    <li
                      key={ag.agent_id}
                      className="rounded-xl border border-[var(--ls-divider)] bg-[var(--ls-canvas)] p-3 text-xs"
                    >
                      <div className="flex items-center justify-between gap-2">
                        <span className="truncate font-semibold text-[var(--ls-ink)]">
                          {ag.agent_name}
                        </span>
                        <span
                          className={`shrink-0 rounded-full px-2 py-0.5 font-mono text-[10px] font-semibold ${
                            ag.health === 'healthy'
                              ? 'bg-emerald-50 text-emerald-800'
                              : ag.health === 'degraded'
                                ? 'bg-red-50 text-red-800'
                                : 'bg-[var(--ls-surface-subtle)] text-[var(--ls-muted)]'
                          }`}
                        >
                          {ag.health}
                        </span>
                      </div>
                      <p className="mt-0.5 line-clamp-2 text-[11px] text-[var(--ls-muted)]">
                        {ag.description}
                      </p>
                      <div className="mt-2 flex flex-wrap gap-3 font-mono text-[10px] text-[var(--ls-ink-secondary)]">
                        <span>Runs: {ag.total_executions}</span>
                        <span>OK: {ag.completed_executions}</span>
                        <span>Fail: {ag.failed_executions}</span>
                        <span>Wait: {ag.waiting_approval_executions}</span>
                      </div>
                    </li>
                  ))}
                </ul>
              )}
            </section>

            {/* Integration Readiness Status */}
            <section className="rounded-2xl border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-4 shadow-xs space-y-2">
              <h2 className="text-xs font-semibold uppercase tracking-wider text-[var(--ls-muted)]">
                Subsystem Readiness
              </h2>
              <ul className="space-y-1.5 text-xs">
                {(readiness?.subsystems ?? []).map((sub) => (
                  <li
                    key={sub.subsystem}
                    className="flex items-center justify-between gap-2 rounded-lg bg-[var(--ls-canvas)] px-2.5 py-1.5"
                  >
                    <span className="truncate font-mono text-[11px] text-[var(--ls-ink)]">
                      {sub.subsystem}
                    </span>
                    <span
                      className={`shrink-0 rounded-full px-2 py-0.5 text-[10px] font-semibold ${
                        sub.status === 'operational'
                          ? 'bg-emerald-50 text-emerald-800'
                          : sub.status === 'configured_unverified'
                            ? 'bg-amber-50 text-amber-800'
                            : 'bg-slate-100 text-slate-600'
                      }`}
                    >
                      {sub.status.replace(/_/g, ' ')}
                    </span>
                  </li>
                ))}
              </ul>
            </section>
          </div>
        </div>

        {/* E. LIVE UNIFIED EVENT & AUDIT TIMELINE */}
        <section className="ls-agentic-panel rounded-2xl border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-5 shadow-xs space-y-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <h2 className="text-sm font-semibold text-[var(--ls-ink)]">
                Unified Event &amp; Audit Timeline
              </h2>
              <p className="text-xs text-[var(--ls-muted)]">
                Normalized from Group 2 approvals, Group 3 agent runs, and Group 4 work-order domain events.
              </p>
            </div>
            <div className="flex flex-wrap items-center gap-1.5">
              {events.length > 0 ? (
                <div className="mr-2 inline-flex items-center gap-1 rounded-full border border-[var(--ls-divider)] bg-[var(--ls-surface-subtle)] px-2 py-0.5 text-[11px]">
                  <button
                    type="button"
                    onClick={() => {
                      if (replayIndex === null) {
                        setReplayIndex(0)
                        const stage = workflowStage(events[0])
                        if (stage) setSelectedStation(stage)
                        setReplayPlaying(true)
                      } else {
                        setReplayPlaying((v) => !v)
                      }
                    }}
                    className="rounded-full bg-[var(--ls-brand)] px-2.5 py-0.5 font-semibold text-[var(--ls-on-brand)]"
                  >
                    {replayPlaying ? 'Pause Replay' : replayIndex === null ? 'Replay History' : 'Resume'}
                  </button>
                  {replayIndex !== null ? (
                    <>
                      <button
                        type="button"
                        onClick={() => setReplaySpeed((s) => (s === 1 ? 2 : 1))}
                        className="px-1.5 font-mono font-semibold text-[var(--ls-ink)]"
                      >
                        {replaySpeed}x
                      </button>
                      <button
                        type="button"
                        onClick={() => {
                          setReplayPlaying(false)
                          setReplayIndex(null)
                        }}
                        className="px-1.5 font-semibold text-[var(--ls-brand)] hover:underline"
                      >
                        Live
                      </button>
                      <span className="font-mono text-[10px] text-[var(--ls-muted)]">
                        {replayIndex + 1}/{events.length}
                      </span>
                    </>
                  ) : null}
                </div>
              ) : null}
              {(
                [
                  { id: 'all', label: 'All' },
                  { id: 'group2_approval', label: 'Approvals' },
                  { id: 'group3_agent', label: 'Agents' },
                  { id: 'group4_work_order', label: 'Work Orders' },
                ] as const
              ).map((tab) => (
                <button
                  key={tab.id}
                  type="button"
                  onClick={() => setSourceFilter(tab.id)}
                  className={`rounded-full px-3 py-1 text-[11px] font-semibold transition ${
                    sourceFilter === tab.id
                      ? 'bg-[var(--ls-brand)] text-[var(--ls-on-brand)]'
                      : 'border border-[var(--ls-divider)] bg-[var(--ls-canvas)] text-[var(--ls-ink-secondary)] hover:bg-[var(--ls-hover)]'
                  }`}
                >
                  {tab.label}
                </button>
              ))}
            </div>
          </div>

          {timelineError ? (
            <p className="rounded-lg border border-amber-200 bg-amber-50 p-3 text-xs text-amber-900">
              {timelineError}
            </p>
          ) : filteredEvents.length === 0 ? (
            <p className="rounded-lg border border-dashed border-[var(--ls-divider)] p-4 text-center text-xs text-[var(--ls-muted)]">
              No backend events recorded for the selected grievance and filter yet.
            </p>
          ) : (
            <ul className="max-h-[340px] divide-y divide-[var(--ls-divider)] overflow-y-auto rounded-xl border border-[var(--ls-divider)] bg-[var(--ls-canvas)]">
              {filteredEvents.map((ev) => {
                const isOpen = expandedEventId === `${ev.event_id}:${ev.event_type}`
                return (
                  <li key={`${ev.event_id}:${ev.event_type}`} className="p-3 text-xs">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="rounded bg-[var(--ls-surface-subtle)] px-1.5 py-0.5 font-mono text-[10px] font-semibold text-[var(--ls-brand)]">
                          {SOURCE_LABELS[ev.source_group]}
                        </span>
                        <span className="font-mono font-semibold text-[var(--ls-ink)]">
                          {ev.event_type}
                        </span>
                        {ev.delivery_status ? (
                          <span className="rounded bg-sky-50 px-1.5 py-0.5 font-mono text-[10px] text-sky-800">
                            delivery: {ev.delivery_status}
                          </span>
                        ) : null}
                        {ev.contractor_response ? (
                          <span className="rounded bg-emerald-50 px-1.5 py-0.5 font-mono text-[10px] text-emerald-800">
                            response: {ev.contractor_response}
                          </span>
                        ) : null}
                      </div>
                      <div className="flex items-center gap-2">
                        <span className="font-mono text-[10px] text-[var(--ls-muted)]">
                          {formatDateTime(ev.occurred_at)}
                        </span>
                        <button
                          type="button"
                          onClick={() =>
                            setExpandedEventId(isOpen ? null : `${ev.event_id}:${ev.event_type}`)
                          }
                          className="text-[11px] font-semibold text-[var(--ls-brand)] hover:underline"
                        >
                          {isOpen ? 'Hide' : 'Details'}
                        </button>
                      </div>
                    </div>
                    {isOpen ? (
                      <pre className="mt-2 overflow-x-auto rounded-lg border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-2.5 font-mono text-[10px] text-[var(--ls-ink-secondary)]">
                        {JSON.stringify(
                          {
                            event_id: ev.event_id,
                            correlation_id: ev.correlation_id,
                            work_order_id: ev.work_order_id,
                            contractor_id: ev.contractor_id,
                            status: ev.status,
                            payload: ev.payload,
                          },
                          null,
                          2,
                        )}
                      </pre>
                    ) : null}
                  </li>
                )
              })}
            </ul>
          )}
        </section>
      </div>
    </WorkspaceShell>
  )
}

export const AgenticCommandCenterPage: React.FC = () => (
  <AccessibilityProvider>
    <LocaleProvider>
      <AgenticCommandCenterContent />
    </LocaleProvider>
  </AccessibilityProvider>
)
