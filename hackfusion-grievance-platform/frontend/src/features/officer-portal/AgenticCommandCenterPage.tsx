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
  deriveStationStates,
  type StationId,
} from './agenticEventMapper'
import { inferFieldCategory } from './digitalTwinStations'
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
  const [expandedEventId, setExpandedEventId] = useState<string | null>(null)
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

  const loadSnapshot = useCallback(async (grievanceRefOverride?: string) => {
    setSyncing(true)
    setLoadError(null)
    try {
      const [ccRes, regRes, intRes] = await Promise.allSettled([
        fetchOfficerCommandCenter(),
        fetchAgentRegistry(),
        fetchIntegrationStatus(),
      ])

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
        setLoadError('Unable to load Officer Command Center snapshot.')
      }

      if (regRes.status === 'fulfilled') setRegistry(regRes.value)
      if (intRes.status === 'fulfilled') setReadiness(intRes.value)

      if (nextRef) {
        setSelectedRef((prev) => prev || nextRef)
        try {
          const tl = await fetchUnifiedTimeline(nextRef)
          setEvents(deduplicateAndSortEvents(tl.events))
          setTimelineError(tl.data_available ? null : tl.unavailable_reason)
        } catch (err) {
          setTimelineError(err instanceof Error ? err.message : 'Unable to load unified timeline.')
        }
      } else {
        setEvents([])
      }
      setLastSyncedAt(new Date().toISOString())
    } finally {
      setSyncing(false)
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

  const activeGrievance = availableGrievances.find((g) => g.ref === selectedRef) || availableGrievances[0] || null
  const activeFieldCategory = useMemo(
    () => inferFieldCategory(activeGrievance?.title, activeGrievance?.dept),
    [activeGrievance?.title, activeGrievance?.dept],
  )
  const selectedStationIdx = WORKFLOW_STATIONS.findIndex((s) => s.id === selectedStation)
  const stepStation = (delta: number) => {
    const nextIdx = (selectedStationIdx + delta + WORKFLOW_STATIONS.length) % WORKFLOW_STATIONS.length
    setSelectedStation(WORKFLOW_STATIONS[nextIdx].id)
  }

  const stationStates = useMemo(
    () => deriveStationStates(events, activeGrievance?.status ?? null),
    [events, activeGrievance?.status],
  )

  const selectedStationData = stationStates[selectedStation]
  const selectedSpec = STATE_VISUALS[selectedStationData.state]

  const filteredEvents = useMemo(
    () => (sourceFilter === 'all' ? events : events.filter((ev) => ev.source_group === sourceFilter)),
    [events, sourceFilter],
  )

  const completedStages = useMemo(
    () => Object.values(stationStates).filter((s) => s.state === 'completed').length,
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
      <div ref={rootRef} className="space-y-5">
        {/* A. TOP OPERATIONS HEADER */}
        <section className="ls-agentic-panel flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-4 shadow-xs">
          <div className="flex flex-wrap items-center gap-3">
            <span className="inline-flex items-center gap-1.5 rounded-full border border-cyan-300/70 bg-cyan-50 px-3 py-1 text-[11px] font-semibold text-cyan-900">
              <span className={`h-2 w-2 rounded-full bg-cyan-600 ${autoSync ? 'animate-pulse' : ''}`} />
              <span>{autoSync ? 'Live Sync Active' : 'Sync Paused'}</span>
            </span>

            <div className="flex flex-wrap items-center gap-4 text-xs">
              <span>
                <span className="text-[var(--ls-muted)]">Agents: </span>
                <strong className="font-mono text-[var(--ls-ink)]">
                  {registry ? `${registry.active_count}/${registry.total_registered}` : '—'}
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
                fieldCategory={activeFieldCategory}
                reducedMotion={reducedMotion}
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
                  {completedStages}/9 stages active
                </span>
              </div>

              {availableGrievances.length === 0 ? (
                <p className="rounded-lg border border-dashed border-[var(--ls-divider)] p-3 text-xs text-[var(--ls-muted)]">
                  No active grievances returned in your current officer scope.
                </p>
              ) : (
                <>
                  <select
                    aria-label="Select grievance for digital twin inspection"
                    value={selectedRef}
                    onChange={(e) => setSelectedRef(e.target.value)}
                    className="w-full rounded-lg border border-[var(--ls-divider)] bg-[var(--ls-canvas)] px-3 py-2 text-xs font-medium text-[var(--ls-ink)]"
                  >
                    {availableGrievances.map((g) => (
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
                  {registry?.total_registered ?? 0} total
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
