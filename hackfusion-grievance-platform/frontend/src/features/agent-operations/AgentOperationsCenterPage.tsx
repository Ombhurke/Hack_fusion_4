import React, { useCallback, useEffect, useState } from 'react'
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
import { TracePublicationPanel } from './components/TracePublicationPanel'
import { DepartmentReadinessPanel } from './components/DepartmentReadinessPanel'
import { DistrictIntelligencePanel } from './components/DistrictIntelligencePanel'
import { MultiAgentGraphView } from './components/MultiAgentGraphView'
import { SafePlaygroundPanel } from './components/SafePlaygroundPanel'
import type {
  AgentAnalyticsResponse,
  InterventionInboxResponse,
  PredictiveIntelligenceResponse,
  SanitizedTraceProjectionResponse,
} from './types'

type OpsTab =
  | 'graph'
  | 'inbox'
  | 'timeline'
  | 'analytics'
  | 'readiness'
  | 'intelligence'
  | 'playground'
  | 'sanitized'

const TABS: Array<{ id: OpsTab; label: string }> = [
  { id: 'graph', label: 'Coordination Graph' },
  { id: 'inbox', label: 'Intervention Inbox' },
  { id: 'timeline', label: 'Timeline & Replay' },
  { id: 'analytics', label: 'Analytics' },
  { id: 'readiness', label: 'Readiness' },
  { id: 'intelligence', label: 'District Intelligence' },
  { id: 'playground', label: 'Sandbox Playground' },
  { id: 'sanitized', label: 'Sanitized Trace' },
]

function formatWaitingDuration(createdAt: string | null): string | null {
  if (!createdAt) return null
  const ts = Date.parse(createdAt)
  if (!Number.isFinite(ts)) return null
  const diffMin = Math.max(0, Math.floor((Date.now() - ts) / 60000))
  if (diffMin < 1) return 'Just now'
  if (diffMin < 60) return `Waiting ${diffMin}m`
  const hours = Math.floor(diffMin / 60)
  if (hours < 24) return `Waiting ${hours}h ${diffMin % 60}m`
  const days = Math.floor(hours / 24)
  return `Waiting ${days}d ${hours % 24}h`
}

const AgentOperationsCenterContent: React.FC = () => {
  const [activeTab, setActiveTab] = useState<OpsTab>('graph')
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
  const [activeReplayEvent, setActiveReplayEvent] = useState<TriageExecutionEventSummary | null>(
    null,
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

  const refreshAll = useCallback(async (signal?: AbortSignal) => {
    try {
      const [ov, ib, an, st, intel] = await Promise.all([
        fetchStaffAiOverview(),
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
  }, [kindFilter])

  useEffect(() => {
    const controller = new AbortController()
    const initial = window.setTimeout(() => {
      void refreshAll(controller.signal)
    }, 0)
    const timer = window.setInterval(() => {
      void refreshAll(controller.signal)
    }, 15000)
    return () => {
      controller.abort()
      window.clearTimeout(initial)
      window.clearInterval(timer)
    }
  }, [refreshAll])

  const openGrievance = (ref: string) => {
    navigateSpa(`/officer/grievances/${encodeURIComponent(ref)}`)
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
      workspaceLabel="AGENT OPERATIONS CENTER"
      breadcrumb="LOKSUNO / OFFICER / AI OPERATIONS"
      title="Agent Operations Center"
      subtitle="Monitor live departmental AI investigations, intervention approvals, execution replays, and real operational metrics."
      navItems={getOfficerNavItems('/officer/ai/operations', { isSupervisor: true })}
      showEmergencyCall={false}
    >
      <div className="space-y-5">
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
              </button>
            ))}
          </div>
          <div className="mb-1.5 flex items-center gap-2">
            <select
              aria-label="Filter by investigation"
              value={selectedGrievanceRef}
              onChange={(e) => {
                setSelectedGrievanceRef(e.target.value)
                setActiveReplayEvent(null)
              }}
              className="rounded-md border border-[var(--ls-border-strong)] bg-white px-2.5 py-1.5 text-xs text-[var(--ls-ink)]"
            >
              <option value="all">All investigations</option>
              {Array.from(
                new Set(
                  [
                    ...(overview?.assignments ?? []).map((a) => a.tracking_ref),
                    ...(overview?.work_items ?? []).map((w) => w.tracking_ref),
                  ].filter((v): v is string => Boolean(v)),
                ),
              ).map((ref) => (
                <option key={ref} value={ref}>
                  {ref}
                </option>
              ))}
            </select>
            <button
              type="button"
              onClick={() => void refreshAll()}
              className="rounded-md border border-[var(--ls-border-strong)] bg-white px-3 py-1.5 text-xs font-medium text-[var(--ls-ink)] hover:bg-[var(--ls-hover)]"
            >
              Refresh
            </button>
          </div>
        </div>

        {loading ? (
          <div
            role="status"
            className="rounded-lg border border-[var(--ls-border)] bg-white p-6 text-xs text-[var(--ls-muted)]"
          >
            Loading operational records...
          </div>
        ) : null}

        {!loading && activeTab === 'graph' ? (
          <MultiAgentGraphView
            assignments={
              selectedGrievanceRef === 'all'
                ? overview?.assignments ?? []
                : (overview?.assignments ?? []).filter(
                    (a) => a.tracking_ref === selectedGrievanceRef,
                  )
            }
            workItems={
              selectedGrievanceRef === 'all'
                ? overview?.work_items ?? []
                : (overview?.work_items ?? []).filter(
                    (w) => w.tracking_ref === selectedGrievanceRef,
                  )
            }
            onOpenGrievance={openGrievance}
            highlightedDepartmentCode={highlightedDepartmentCode}
            highlightedAssignmentId={highlightedAssignmentId}
          />
        ) : null}

        {!loading && activeTab === 'inbox' ? (
          <section className="space-y-4">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div className="flex flex-wrap gap-2 text-xs tabular-nums">
                <span className="rounded border border-[var(--ls-border)] bg-white px-2.5 py-1 text-[var(--ls-ink)]">
                  Total: {inbox?.total_count ?? 0}
                </span>
                <span className="rounded border border-amber-200 bg-amber-50 px-2.5 py-1 text-amber-900">
                  Approvals: {inbox?.pending_approvals_count ?? 0}
                </span>
                <span className="rounded border border-rose-200 bg-rose-50 px-2.5 py-1 text-rose-900">
                  Failed: {inbox?.failed_count ?? 0}
                </span>
                <span className="rounded border border-[var(--ls-border)] bg-white px-2.5 py-1 text-[var(--ls-muted)]">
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
              <div className="rounded-lg border border-[var(--ls-border)] bg-white p-6 text-xs text-[var(--ls-muted)]">
                No interventions match the current filter.
              </div>
            ) : (
              <div className="divide-y divide-[var(--ls-border)] rounded-lg border border-[var(--ls-border)] bg-white">
                {inbox.items.map((item) => {
                  const isBusy = busyItemId === item.item_id
                  const isRejecting = rejectingId === item.item_id
                  return (
                    <article key={item.item_id} className="p-4 space-y-2">
                      <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
                        <span className="font-semibold text-[var(--ls-ink)]">
                          {item.grievance_ref || 'Scoped case'} · {item.kind.replace(/_/g, ' ')}
                        </span>
                        <span className="rounded border border-[var(--ls-border-strong)] bg-[var(--ls-canvas)] px-2 py-0.5 text-[11px] font-medium tabular-nums">
                          {item.urgency} · {item.status}
                        </span>
                      </div>
                      <p className="text-xs text-[var(--ls-ink)]">{item.reason}</p>
                      <div className="flex flex-wrap items-center justify-between gap-2 text-[11px] text-[var(--ls-muted)]">
                        <span className="tabular-nums">
                          Agent: {item.responsible_agent} · Required: {item.required_decision}
                          {(() => {
                            const wait = formatWaitingDuration(item.created_at)
                            return wait ? ` · ${wait}` : ''
                          })()}
                        </span>
                        <div className="flex flex-wrap items-center gap-2">
                          {item.approval_id ? (
                            <>
                              <button
                                type="button"
                                disabled={isBusy}
                                onClick={() => void handleApprove(item.item_id, item.approval_id!)}
                                className="rounded border border-emerald-300 bg-emerald-50 px-2.5 py-1 font-medium text-emerald-900 disabled:opacity-60"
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
                                className="rounded border border-rose-300 bg-rose-50 px-2.5 py-1 font-medium text-rose-900 disabled:opacity-60"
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
                              className="rounded border border-[var(--ls-border-strong)] bg-white px-2.5 py-1 font-medium text-[var(--ls-ink)] disabled:opacity-60"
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
                            className="min-w-[220px] flex-1 rounded border border-[var(--ls-border-strong)] bg-white px-2.5 py-1 text-xs text-[var(--ls-ink)]"
                          />
                          <button
                            type="button"
                            disabled={isBusy}
                            onClick={() => void handleReject(item.item_id, item.approval_id!)}
                            className="rounded border border-rose-600 bg-rose-600 px-2.5 py-1 text-xs font-medium text-white disabled:opacity-60"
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

        {!loading && activeTab === 'timeline' ? (
          <AgentTimelineAndReplay
            onActiveEventChange={setActiveReplayEvent}
            events={(() => {
              const allEvents = overview?.execution_events ?? []
              if (selectedGrievanceRef === 'all') return allEvents
              const matchingGrievanceIds = new Set<string>(
                [
                  ...(overview?.assignments ?? [])
                    .filter((a) => a.tracking_ref === selectedGrievanceRef)
                    .map((a) => a.grievance_id),
                  ...(overview?.work_items ?? [])
                    .filter((w) => w.tracking_ref === selectedGrievanceRef)
                    .map((w) => w.work_item.grievance_id),
                ].filter((v): v is string => typeof v === 'string' && v.length > 0),
              )
              const matchingWorkItemIds = new Set<string>(
                (overview?.work_items ?? [])
                  .filter((w) => w.tracking_ref === selectedGrievanceRef)
                  .map((w) => w.work_item.id)
                  .filter((v): v is string => typeof v === 'string' && v.length > 0),
              )
              return allEvents.filter((ev) => {
                const payload = ev.safe_payload ?? {}
                const evRef =
                  typeof payload.tracking_ref === 'string' ? payload.tracking_ref : null
                const evGid =
                  typeof payload.grievance_id === 'string' ? payload.grievance_id : null
                const evWid =
                  typeof payload.work_item_id === 'string' ? payload.work_item_id : null
                return (
                  evRef === selectedGrievanceRef ||
                  (evGid !== null && matchingGrievanceIds.has(evGid)) ||
                  (evWid !== null && matchingWorkItemIds.has(evWid))
                )
              })
            })()}
          />
        ) : null}

        {!loading && activeTab === 'analytics' ? (
          <section className="space-y-4">
            {!analytics || !analytics.data_available ? (
              <div className="rounded-lg border border-[var(--ls-border)] bg-white p-6 text-xs text-[var(--ls-muted)]">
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
                      className="rounded-lg border border-[var(--ls-border)] bg-white p-3.5"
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
            <div className="rounded-lg border border-[var(--ls-border)] bg-white px-4 py-3 text-xs text-[var(--ls-muted)]">
              Staff-authenticated preview of strict allowlist execution trace projection.
              Restricted events omitted:{' '}
              <span className="font-semibold text-[var(--ls-ink)] tabular-nums">
                {sanitized?.omitted_restricted_count ?? 0}
              </span>
              .
            </div>
            {!sanitized || sanitized.events.length === 0 ? (
              <div className="rounded-lg border border-[var(--ls-border)] bg-white p-6 text-xs text-[var(--ls-muted)]">
                No public-allowlisted trace events available.
              </div>
            ) : (
              <div className="divide-y divide-[var(--ls-border)] rounded-lg border border-[var(--ls-border)] bg-white">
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

        {!loading && activeTab === 'intelligence' ? (
          <DistrictIntelligencePanel intelligence={intelligence} />
        ) : null}

        {!loading && activeTab === 'playground' ? <SafePlaygroundPanel /> : null}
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
