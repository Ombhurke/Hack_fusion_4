import React, { useCallback, useEffect, useMemo, useState } from 'react'
import { AccessibilityProvider } from '../../accessibility/AccessibilityContext'
import { WorkspaceShell } from '../../components/WorkspaceShell'
import { LocaleProvider } from '../../i18n/LocaleContext'
import { navigateSpa } from '../ai-support/tourEngine'
import {
  decideAiApproval,
  executeDepartmentWorkItem,
  fetchStaffAiOverview,
} from '../department-ai/api'
import type {
  StaffSupervisorOverviewResponse,
  TriageExecutionEventSummary,
} from '../department-ai/types'
import { getOfficerNavItems } from '../officer-portal/officerNav'
import {
  fetchAgentAnalytics,
  fetchInterventionInbox,
  fetchPredictiveIntelligence,
  fetchSanitizedTraces,
} from './api'
import { AgentTimelineAndReplay } from './components/AgentTimelineAndReplay'
import { DepartmentReadinessPanel } from './components/DepartmentReadinessPanel'
import { DistrictIntelligencePanel } from './components/DistrictIntelligencePanel'
import { MemoryAndFeedbackPanel } from './components/MemoryAndFeedbackPanel'
import { MultiAgentGraphView } from './components/MultiAgentGraphView'
import { SafePlaygroundPanel } from './components/SafePlaygroundPanel'
import { TracePublicationPanel } from './components/TracePublicationPanel'
import {
  buildExecutionRunOptions,
  filterEventsForExecution,
  formatWaitingDuration,
} from './executionState'
import type {
  AgentAnalyticsResponse,
  InterventionInboxItem,
  InterventionInboxResponse,
  PredictiveIntelligenceResponse,
  SanitizedTraceProjectionResponse,
} from './types'

type OpsTab =
  | 'workspace'
  | 'inbox'
  | 'memory'
  | 'analytics'
  | 'readiness'
  | 'intelligence'
  | 'playground'
  | 'sanitized'

const TABS: Array<{ id: OpsTab; label: string }> = [
  { id: 'workspace', label: 'Investigation Workspace' },
  { id: 'inbox', label: 'Intervention Inbox' },
  { id: 'memory', label: 'Memory & Feedback' },
  { id: 'analytics', label: 'Analytics' },
  { id: 'readiness', label: 'Readiness' },
  { id: 'intelligence', label: 'District Intelligence' },
  { id: 'playground', label: 'Sandbox Playground' },
  { id: 'sanitized', label: 'Sanitized Trace' },
]

const AgentOperationsCenterContent: React.FC = () => {
  const [activeTab, setActiveTab] = useState<OpsTab>('workspace')
  const [overview, setOverview] = useState<StaffSupervisorOverviewResponse | null>(null)
  const [inbox, setInbox] = useState<InterventionInboxResponse | null>(null)
  const [analytics, setAnalytics] = useState<AgentAnalyticsResponse | null>(null)
  const [sanitized, setSanitized] = useState<SanitizedTraceProjectionResponse | null>(null)
  const [intelligence, setIntelligence] = useState<PredictiveIntelligenceResponse | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [kindFilter, setKindFilter] = useState<string>('all')
  const [busyItemId, setBusyItemId] = useState<string | null>(null)
  const [actionMessage, setActionMessage] = useState<string | null>(null)
  const [rejectingId, setRejectingId] = useState<string | null>(null)
  const [rejectReason, setRejectReason] = useState<string>('')
  const [selectedGrievanceRef, setSelectedGrievanceRef] = useState<string>('all')
  const [selectedRunId, setSelectedRunId] = useState<string>('all')
  const [mode, setMode] = useState<'live' | 'replay'>('live')
  const [activeReplayEvent, setActiveReplayEvent] = useState<TriageExecutionEventSummary | null>(
    null,
  )

  const refreshAll = useCallback(
    async (signal?: AbortSignal) => {
      try {
        const [ov, ib, an, st, intel] = await Promise.all([
          fetchStaffAiOverview(
            selectedGrievanceRef !== 'all' ? selectedGrievanceRef : undefined,
          ),
          fetchInterventionInbox({ kind: kindFilter }, signal),
          fetchAgentAnalytics(undefined, signal),
          fetchSanitizedTraces(signal),
          fetchPredictiveIntelligence(undefined, signal),
        ])
        if (signal?.aborted) return
        setOverview(ov)
        setInbox(ib)
        setAnalytics(an)
        setSanitized(st)
        setIntelligence(intel)
        setError(null)
      } catch (err) {
        if (signal?.aborted) return
        setError(err instanceof Error ? err.message : 'Unable to load Agent Operations Center.')
      } finally {
        if (!signal?.aborted) setLoading(false)
      }
    },
    [kindFilter, selectedGrievanceRef],
  )

  useEffect(() => {
    const controller = new AbortController()
    const initial = window.setTimeout(() => {
      void refreshAll(controller.signal)
    }, 0)
    // Do not auto-overwrite active workspace while stepping through historical replay.
    if (mode === 'replay') {
      return () => {
        controller.abort()
        window.clearTimeout(initial)
      }
    }
    const timer = window.setInterval(() => {
      void refreshAll(controller.signal)
    }, 15000)
    return () => {
      controller.abort()
      window.clearTimeout(initial)
      window.clearInterval(timer)
    }
  }, [refreshAll, mode])

  const grievanceOptions = useMemo(
    () =>
      Array.from(
        new Set(
          [
            ...(overview?.assignments ?? []).map((a) => a.tracking_ref),
            ...(overview?.work_items ?? []).map((w) => w.tracking_ref),
          ].filter((v): v is string => Boolean(v)),
        ),
      ),
    [overview],
  )

  const departmentOptions = useMemo(() => {
    const map = new Map<string, string>()
    for (const w of overview?.work_items ?? []) {
      const code = (w.department_code ?? '').trim().toUpperCase()
      if (code && !map.has(code)) map.set(code, w.department_name || code)
    }
    for (const a of overview?.assignments ?? []) {
      const code = (a.target_department_code ?? '').trim().toUpperCase()
      if (code && !map.has(code)) map.set(code, a.target_department_name || code)
    }
    return Array.from(map.entries())
      .map(([code, name]) => ({ code, name }))
      .sort((a, b) => a.code.localeCompare(b.code))
  }, [overview])

  const runOptions = useMemo(
    () =>
      buildExecutionRunOptions(overview?.assignments ?? [], overview?.work_items ?? []).filter(
        (opt) => selectedGrievanceRef === 'all' || opt.trackingRef === selectedGrievanceRef,
      ),
    [overview, selectedGrievanceRef],
  )

  const effectiveRunId = useMemo(() => {
    if (selectedRunId === 'all') return 'all'
    return runOptions.some((o) => o.runId === selectedRunId) ? selectedRunId : 'all'
  }, [selectedRunId, runOptions])

  const selectedRunMeta = useMemo(
    () => runOptions.find((o) => o.runId === effectiveRunId) ?? null,
    [runOptions, effectiveRunId],
  )

  const scopedAssignments = useMemo(() => {
    const all = overview?.assignments ?? []
    if (effectiveRunId !== 'all') {
      const rootIds = new Set(
        all.filter((a) => a.workflow_run_id === effectiveRunId).map((a) => a.root_id),
      )
      return all.filter(
        (a) => a.workflow_run_id === effectiveRunId || rootIds.has(a.root_id),
      )
    }
    if (selectedGrievanceRef !== 'all') {
      return all.filter((a) => a.tracking_ref === selectedGrievanceRef)
    }
    return all
  }, [overview, effectiveRunId, selectedGrievanceRef])

  const scopedWorkItems = useMemo(() => {
    const all = overview?.work_items ?? []
    if (effectiveRunId !== 'all') {
      return all.filter((w) => w.work_item.workflow_run_id === effectiveRunId)
    }
    if (selectedGrievanceRef !== 'all') {
      return all.filter((w) => w.tracking_ref === selectedGrievanceRef)
    }
    return all
  }, [overview, effectiveRunId, selectedGrievanceRef])

  const scopedEvents = useMemo(
    () =>
      filterEventsForExecution(
        overview?.execution_events ?? [],
        effectiveRunId,
        overview?.assignments ?? [],
        overview?.work_items ?? [],
      ),
    [overview, effectiveRunId],
  )

  const highlightedDepartmentCode =
    activeReplayEvent?.safe_payload &&
    typeof activeReplayEvent.safe_payload.department_code === 'string'
      ? activeReplayEvent.safe_payload.department_code
      : null
  const highlightedAssignmentId =
    activeReplayEvent?.safe_payload &&
    typeof activeReplayEvent.safe_payload.assignment_id === 'string'
      ? activeReplayEvent.safe_payload.assignment_id
      : null

  const openGrievance = (ref: string) => {
    navigateSpa(`/officer/grievances/${encodeURIComponent(ref)}`)
  }

  const jumpToWorkspace = (item: InterventionInboxItem) => {
    if (item.grievance_ref) {
      setSelectedGrievanceRef(item.grievance_ref)
    } else {
      setSelectedGrievanceRef('all')
    }
    if (item.work_item_id) {
      const wi = (overview?.work_items ?? []).find((w) => w.work_item.id === item.work_item_id)
      setSelectedRunId(wi?.work_item.workflow_run_id ?? 'all')
    } else {
      setSelectedRunId('all')
    }
    setActiveReplayEvent(null)
    setMode('live')
    setActiveTab('workspace')
  }

  const handleApprove = async (itemId: string, approvalId: string) => {
    if (busyItemId) return
    setBusyItemId(itemId)
    setActionMessage(null)
    try {
      await decideAiApproval(approvalId, {
        decision: 'approve',
        decision_note: 'Approved from Agent Operations Center Intervention Inbox.',
      })
      setActionMessage('Approval recorded. Refreshing operational state...')
      await refreshAll()
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to approve action.')
    } finally {
      setBusyItemId(null)
    }
  }

  const handleReject = async (itemId: string, approvalId: string) => {
    if (busyItemId) return
    const note = rejectReason.trim()
    if (!note) {
      setError('Enter a reason before rejecting this recommendation.')
      return
    }
    setBusyItemId(itemId)
    setActionMessage(null)
    try {
      await decideAiApproval(approvalId, { decision: 'reject', decision_note: note })
      setRejectingId(null)
      setRejectReason('')
      setActionMessage('Rejection recorded. Refreshing operational state...')
      await refreshAll()
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to reject action.')
    } finally {
      setBusyItemId(null)
    }
  }

  const handleRetry = async (itemId: string, workItemId: string) => {
    if (busyItemId) return
    setBusyItemId(itemId)
    setActionMessage(null)
    try {
      await executeDepartmentWorkItem(workItemId, true)
      setActionMessage('Retry dispatched. Refreshing operational state...')
      await refreshAll()
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to retry execution.')
    } finally {
      setBusyItemId(null)
    }
  }

  return (
    <WorkspaceShell
      workspaceLabel="Agent Operations Center"
      breadcrumb="LokSuno / Officer / AI Operations"
      title="Agent Operations Center"
      subtitle="Monitor live departmental AI investigations, intervention approvals, and synchronized execution replay."
      navItems={getOfficerNavItems('/officer/ai/operations', { isSupervisor: true })}
      showEmergencyCall={false}
    >
      <div className="space-y-4">
        {error ? (
          <div
            role="alert"
            className="rounded-lg border border-rose-300 bg-rose-50 px-4 py-3 text-xs text-rose-900"
          >
            {error}
          </div>
        ) : null}

        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-[var(--ls-border)]">
          <div role="tablist" aria-label="Agent Operations views" className="flex flex-wrap gap-1">
            {TABS.map((tab) => (
              <button
                key={tab.id}
                type="button"
                role="tab"
                aria-selected={activeTab === tab.id}
                onClick={() => setActiveTab(tab.id)}
                className={`border-b-2 px-3.5 py-2.5 text-xs font-medium transition-colors ${
                  activeTab === tab.id
                    ? 'border-[var(--ls-brand)] text-[var(--ls-ink)]'
                    : 'border-transparent text-[var(--ls-muted)] hover:text-[var(--ls-ink)]'
                }`}
              >
                {tab.label}
                {tab.id === 'inbox' && inbox && inbox.total_count > 0 ? (
                  <span className="ml-1.5 rounded bg-amber-100 px-1.5 py-0.5 text-[10px] font-semibold text-amber-900 tabular-nums">
                    {inbox.total_count}
                  </span>
                ) : null}
              </button>
            ))}
          </div>
          <button
            type="button"
            onClick={() => void refreshAll()}
            className="mb-1.5 rounded-md border border-[var(--ls-border-strong)] bg-white px-3 py-1.5 text-xs font-medium text-[var(--ls-ink)] hover:bg-[var(--ls-hover)]"
          >
            Refresh
          </button>
        </div>

        {loading ? (
          <div
            role="status"
            className="rounded-xl border border-[var(--ls-border)] bg-white p-6 text-xs text-[var(--ls-muted)]"
          >
            Loading operational records...
          </div>
        ) : null}

        {!loading && activeTab === 'workspace' ? (
          <section className="space-y-4">
            {/* Unified workspace header bar */}
            <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-[var(--ls-border)] bg-white px-4 py-3">
              <div className="flex flex-wrap items-center gap-3">
                <label className="flex items-center gap-1.5 text-xs text-[var(--ls-muted)]">
                  <span>Grievance</span>
                  <select
                    aria-label="Filter by investigation"
                    value={selectedGrievanceRef}
                    onChange={(e) => {
                      setSelectedGrievanceRef(e.target.value)
                      setSelectedRunId('all')
                      setActiveReplayEvent(null)
                    }}
                    className="rounded-md border border-[var(--ls-border-strong)] bg-white px-2.5 py-1.5 text-xs text-[var(--ls-ink)]"
                  >
                    <option value="all">All grievances</option>
                    {grievanceOptions.map((ref) => (
                      <option key={ref} value={ref}>
                        {ref}
                      </option>
                    ))}
                  </select>
                </label>
                <label className="flex items-center gap-1.5 text-xs text-[var(--ls-muted)]">
                  <span>Execution</span>
                  <select
                    aria-label="Select execution run"
                    value={effectiveRunId}
                    onChange={(e) => {
                      setSelectedRunId(e.target.value)
                      setActiveReplayEvent(null)
                    }}
                    className="rounded-md border border-[var(--ls-border-strong)] bg-white px-2.5 py-1.5 text-xs text-[var(--ls-ink)]"
                  >
                    <option value="all">All runs ({runOptions.length})</option>
                    {runOptions.map((opt) => (
                      <option key={opt.runId} value={opt.runId}>
                        {opt.label}
                      </option>
                    ))}
                  </select>
                </label>
                {selectedRunMeta ? (
                  <span className="text-xs text-[var(--ls-muted)] tabular-nums">
                    {selectedRunMeta.departmentName || selectedRunMeta.departmentCode || 'Scoped'} ·{' '}
                    <span className="font-medium text-[var(--ls-ink)]">
                      {selectedRunMeta.status}
                    </span>
                  </span>
                ) : null}
              </div>

              <div
                role="group"
                aria-label="Workspace mode"
                className="inline-flex rounded-md border border-[var(--ls-border-strong)] bg-[var(--ls-canvas)] p-0.5 text-xs"
              >
                <button
                  type="button"
                  onClick={() => setMode('live')}
                  className={`rounded px-2.5 py-1 font-medium transition-colors ${
                    mode === 'live'
                      ? 'bg-white text-[var(--ls-ink)] shadow-xs'
                      : 'text-[var(--ls-muted)]'
                  }`}
                >
                  Live
                </button>
                <button
                  type="button"
                  onClick={() => setMode('replay')}
                  className={`rounded px-2.5 py-1 font-medium transition-colors ${
                    mode === 'replay'
                      ? 'bg-white text-[var(--ls-ink)] shadow-xs'
                      : 'text-[var(--ls-muted)]'
                  }`}
                >
                  Replay
                </button>
              </div>
            </div>

            {mode === 'replay' ? (
              <div className="rounded-lg border border-amber-200 bg-amber-50 px-3.5 py-2 text-xs text-amber-900">
                Replay mode active. Auto-refresh is paused so playback is not interrupted.
              </div>
            ) : null}

            {/* Primary Canvas + Contextual Inspector (simultaneous) */}
            <MultiAgentGraphView
              assignments={scopedAssignments}
              workItems={scopedWorkItems}
              events={scopedEvents}
              approvals={overview?.approvals ?? []}
              onOpenGrievance={openGrievance}
              highlightedDepartmentCode={highlightedDepartmentCode}
              highlightedAssignmentId={highlightedAssignmentId}
              activeReplayEvent={activeReplayEvent}
              isReplayMode={mode === 'replay'}
            />

            {/* Persistent Bottom Timeline (simultaneous on desktop) */}
            <AgentTimelineAndReplay
              key={`${selectedGrievanceRef}:${effectiveRunId}`}
              events={scopedEvents}
              onActiveEventChange={setActiveReplayEvent}
              onInteractReplay={() => setMode('replay')}
              compact
            />
          </section>
        ) : null}

        {!loading && activeTab === 'inbox' ? (
          <section className="space-y-4">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div className="flex flex-wrap gap-2 text-xs tabular-nums">
                <span className="rounded-md border border-[var(--ls-border)] bg-white px-2.5 py-1 text-[var(--ls-ink)]">
                  Total: {inbox?.total_count ?? 0}
                </span>
                <span className="rounded-md border border-amber-200 bg-amber-50 px-2.5 py-1 text-amber-900">
                  Approvals: {inbox?.pending_approvals_count ?? 0}
                </span>
                <span className="rounded-md border border-rose-200 bg-rose-50 px-2.5 py-1 text-rose-900">
                  Failed: {inbox?.failed_count ?? 0}
                </span>
                <span className="rounded-md border border-[var(--ls-border)] bg-white px-2.5 py-1 text-[var(--ls-muted)]">
                  Blocked: {inbox?.blocked_count ?? 0}
                </span>
              </div>
              <select
                aria-label="Filter interventions by type"
                value={kindFilter}
                onChange={(e) => setKindFilter(e.target.value)}
                className="rounded-md border border-[var(--ls-border-strong)] bg-white px-2.5 py-1.5 text-xs text-[var(--ls-ink)]"
              >
                <option value="all">All types</option>
                <option value="pending_approval">Pending approvals</option>
                <option value="failed_investigation">Failed investigations</option>
                <option value="employee_unavailable">Employee unavailable</option>
                <option value="responsibility_conflict">Responsibility conflicts</option>
                <option value="review_required">Review required</option>
              </select>
            </div>

            {actionMessage ? (
              <div
                role="status"
                className="rounded-md border border-emerald-200 bg-emerald-50 px-3 py-2 text-xs text-emerald-900"
              >
                {actionMessage}
              </div>
            ) : null}

            {!inbox || inbox.items.length === 0 ? (
              <div className="rounded-xl border border-[var(--ls-border)] bg-white p-6 text-xs text-[var(--ls-muted)]">
                No interventions match the current filter.
              </div>
            ) : (
              <div className="divide-y divide-[var(--ls-border)] rounded-xl border border-[var(--ls-border)] bg-white">
                {inbox.items.map((item) => {
                  const isBusy = busyItemId === item.item_id
                  const isRejecting = rejectingId === item.item_id
                  const wait = formatWaitingDuration(item.created_at)
                  return (
                    <article key={item.item_id} className="p-4 space-y-2.5">
                      <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
                        <span className="font-semibold text-[var(--ls-ink)]">
                          {item.grievance_ref || 'Scoped case'} · {item.kind.replace(/_/g, ' ')}
                        </span>
                        <span className="rounded border border-[var(--ls-border-strong)] bg-[var(--ls-canvas)] px-2 py-0.5 text-[11px] font-medium tabular-nums">
                          {item.urgency} · {item.status}
                          {wait ? ` · ${wait}` : ''}
                        </span>
                      </div>
                      <p className="text-xs text-[var(--ls-ink)] leading-relaxed">{item.reason}</p>
                      <div className="flex flex-wrap items-center justify-between gap-2 text-[11px] text-[var(--ls-muted)]">
                        <span>
                          {item.department_name || item.department_code || 'Department'} · Agent:{' '}
                          {item.responsible_agent} · Decision required:{' '}
                          <span className="font-medium text-[var(--ls-ink)]">
                            {item.required_decision}
                          </span>
                        </span>
                        <div className="flex flex-wrap items-center gap-2">
                          <button
                            type="button"
                            onClick={() => jumpToWorkspace(item)}
                            className="rounded-md border border-[var(--ls-border-strong)] bg-white px-2.5 py-1 font-medium text-[var(--ls-ink)] hover:bg-[var(--ls-hover)]"
                          >
                            View in workspace
                          </button>
                          {item.approval_id ? (
                            <>
                              <button
                                type="button"
                                disabled={isBusy}
                                onClick={() => void handleApprove(item.item_id, item.approval_id!)}
                                className="rounded-md border border-emerald-300 bg-emerald-50 px-2.5 py-1 font-medium text-emerald-900 disabled:opacity-60"
                              >
                                Approve
                              </button>
                              <button
                                type="button"
                                disabled={isBusy}
                                onClick={() => {
                                  setRejectingId(isRejecting ? null : item.item_id)
                                  setRejectReason('')
                                }}
                                className="rounded-md border border-rose-300 bg-rose-50 px-2.5 py-1 font-medium text-rose-900 disabled:opacity-60"
                              >
                                Reject
                              </button>
                            </>
                          ) : null}
                          {item.kind === 'failed_investigation' && item.work_item_id ? (
                            <button
                              type="button"
                              disabled={isBusy}
                              onClick={() => void handleRetry(item.item_id, item.work_item_id!)}
                              className="rounded-md border border-[var(--ls-border-strong)] bg-white px-2.5 py-1 font-medium text-[var(--ls-ink)] disabled:opacity-60"
                            >
                              Retry
                            </button>
                          ) : null}
                          {item.grievance_ref ? (
                            <button
                              type="button"
                              onClick={() => openGrievance(item.grievance_ref!)}
                              className="font-medium text-[var(--ls-brand)] hover:underline"
                            >
                              Open case
                            </button>
                          ) : null}
                        </div>
                      </div>
                      {isRejecting && item.approval_id ? (
                        <div className="flex flex-wrap items-center gap-2 border-t border-[var(--ls-border)] pt-2">
                          <input
                            type="text"
                            value={rejectReason}
                            onChange={(e) => setRejectReason(e.target.value)}
                            placeholder="Reason for rejecting this recommendation"
                            className="min-w-[220px] flex-1 rounded-md border border-[var(--ls-border-strong)] bg-white px-2.5 py-1 text-xs text-[var(--ls-ink)]"
                          />
                          <button
                            type="button"
                            disabled={isBusy}
                            onClick={() => void handleReject(item.item_id, item.approval_id!)}
                            className="rounded-md border border-rose-600 bg-rose-600 px-2.5 py-1 text-xs font-medium text-white disabled:opacity-60"
                          >
                            Confirm reject
                          </button>
                        </div>
                      ) : null}
                    </article>
                  )
                })}
              </div>
            )}
          </section>
        ) : null}

        {!loading && activeTab === 'analytics' ? (
          <section className="space-y-4">
            {!analytics || !analytics.data_available ? (
              <div className="rounded-xl border border-[var(--ls-border)] bg-white p-6 text-xs text-[var(--ls-muted)]">
                Insufficient execution data recorded yet. Metrics display only verified backend
                records.
              </div>
            ) : (
              <>
                <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
                  {[
                    { label: 'Active investigations', value: analytics.active_investigations },
                    { label: 'Completed', value: analytics.completed_investigations },
                    { label: 'Failed', value: analytics.failed_investigations },
                    { label: 'Pending approvals', value: analytics.pending_approvals },
                    { label: 'Tool calls', value: analytics.total_tool_calls },
                    {
                      label: 'Tool failure rate',
                      value:
                        analytics.tool_failure_rate === null
                          ? 'Unavailable'
                          : `${(analytics.tool_failure_rate * 100).toFixed(1)}%`,
                    },
                    {
                      label: 'Avg duration',
                      value:
                        analytics.avg_duration_ms === null
                          ? 'Unavailable'
                          : `${(analytics.avg_duration_ms / 1000).toFixed(1)}s`,
                    },
                    { label: 'Pending jobs', value: analytics.workflow_jobs_pending },
                  ].map((m) => (
                    <div
                      key={m.label}
                      className="rounded-xl border border-[var(--ls-border)] bg-white p-3.5"
                    >
                      <p className="text-[11px] text-[var(--ls-muted)]">{m.label}</p>
                      <p className="mt-1 text-lg font-semibold text-[var(--ls-ink)] tabular-nums">
                        {m.value}
                      </p>
                    </div>
                  ))}
                </div>
                {analytics.unavailable_metrics.length > 0 ? (
                  <p className="text-[11px] text-[var(--ls-muted)]">
                    Not yet collected from persisted store:{' '}
                    {analytics.unavailable_metrics.join(', ')}.
                  </p>
                ) : null}
              </>
            )}
          </section>
        ) : null}

        {!loading && activeTab === 'sanitized' ? (
          <section className="space-y-4">
            <TracePublicationPanel workItems={overview?.work_items ?? []} />
            <div className="rounded-xl border border-[var(--ls-border)] bg-white px-4 py-3 text-xs text-[var(--ls-muted)]">
              Staff-authenticated preview of strict allowlist execution trace projection.
              Restricted events omitted:{' '}
              <span className="font-semibold text-[var(--ls-ink)] tabular-nums">
                {sanitized?.omitted_restricted_count ?? 0}
              </span>
              .
            </div>
            {!sanitized || sanitized.events.length === 0 ? (
              <div className="rounded-xl border border-[var(--ls-border)] bg-white p-6 text-xs text-[var(--ls-muted)]">
                No public-allowlisted trace events available.
              </div>
            ) : (
              <div className="divide-y divide-[var(--ls-border)] rounded-xl border border-[var(--ls-border)] bg-white">
                {sanitized.events.map((ev, i) => (
                  <div
                    key={`${ev.run_id}:${ev.call_id ?? i}`}
                    className="flex flex-wrap items-center justify-between gap-2 px-4 py-2.5 text-xs"
                  >
                    <div>
                      <span className="font-mono font-medium text-[var(--ls-ink)]">
                        {ev.tool_name}
                      </span>
                      <span className="ml-2 text-[var(--ls-muted)]">{ev.summary}</span>
                    </div>
                    <span className="tabular-nums text-[11px] text-[var(--ls-muted)]">
                      {ev.policy_outcome}
                      {typeof ev.duration_ms === 'number' ? ` · ${ev.duration_ms}ms` : ''}
                    </span>
                  </div>
                ))}
              </div>
            )}
          </section>
        ) : null}

        {!loading && activeTab === 'readiness' ? <DepartmentReadinessPanel /> : null}

        {!loading && activeTab === 'memory' ? (
          <MemoryAndFeedbackPanel
            departments={departmentOptions}
            defaultDepartmentCode={departmentOptions[0]?.code ?? ''}
          />
        ) : null}

        {!loading && activeTab === 'intelligence' ? (
          <DistrictIntelligencePanel intelligence={intelligence} />
        ) : null}

        {!loading && activeTab === 'playground' ? (
          <SafePlaygroundPanel
            departments={departmentOptions}
            initialDepartmentCode={departmentOptions[0]?.code ?? ''}
          />
        ) : null}
      </div>
    </WorkspaceShell>
  )
}

export const AgentOperationsCenterPage: React.FC = () => (
  <AccessibilityProvider>
    <LocaleProvider>
      <AgentOperationsCenterContent />
    </LocaleProvider>
  </AccessibilityProvider>
)
