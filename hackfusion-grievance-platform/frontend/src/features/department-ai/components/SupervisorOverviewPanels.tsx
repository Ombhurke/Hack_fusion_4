import React, { useCallback, useContext, useEffect, useRef, useState } from 'react'
import { StatusBadge } from '../../../components/ui'
import { StaffScopeContext } from '../../../services/staffScopeContext'
import { deriveOfficerAiStatusMeta } from '../aiStatus'
import {
  coordinateSupervisorTask,
  executeDepartmentWorkItem,
  fetchApprovalsPaged,
  fetchStaffAiOverview,
  fetchWorkItemsPaged,
  type WorkItemFilterBucket,
} from '../api'
import type {
  AiActionApprovalRecord,
  DepartmentWorkExecutionRecord,
  StaffSupervisorOverviewResponse,
  WorkItemBucketCounts,
} from '../types'
import { AiApprovalCard } from './AiApprovalCard'
import { DelegationTreePanel } from './DelegationTreePanel'

const PAGE_SIZE = 25

function useOptionalStaffOverview(
  externalOverview?: StaffSupervisorOverviewResponse | null,
  externalLoading?: boolean,
  onExternalRefresh?: () => Promise<void> | void,
) {
  const [internalOverview, setInternalOverview] = useState<StaffSupervisorOverviewResponse | null>(
    null,
  )
  const [internalLoading, setInternalLoading] = useState(externalOverview === undefined)
  const [internalError, setInternalError] = useState<string | null>(null)

  const refresh = useCallback(async () => {
    if (onExternalRefresh) {
      await onExternalRefresh()
      return
    }
    setInternalLoading(true)
    try {
      const data = await fetchStaffAiOverview()
      setInternalOverview(data)
      setInternalError(null)
    } catch (err) {
      setInternalError(err instanceof Error ? err.message : 'Unable to load AI supervisor data.')
    } finally {
      setInternalLoading(false)
    }
  }, [onExternalRefresh])

  useEffect(() => {
    if (externalOverview !== undefined) return
    let active = true
    fetchStaffAiOverview()
      .then((data) => {
        if (!active) return
        setInternalOverview(data)
        setInternalError(null)
      })
      .catch((err) => {
        if (!active) return
        setInternalError(err instanceof Error ? err.message : 'Unable to load AI supervisor data.')
      })
      .finally(() => {
        if (active) setInternalLoading(false)
      })
    return () => {
      active = false
    }
  }, [externalOverview])

  return {
    overview: externalOverview !== undefined ? externalOverview : internalOverview,
    loading: externalLoading !== undefined ? externalLoading : internalLoading,
    error: internalError,
    refresh,
  }
}

export interface SupervisorApprovalsSectionProps {
  overview?: StaffSupervisorOverviewResponse | null
  loading?: boolean
  onRefresh?: () => Promise<void> | void
  onOpenGrievance: (ref: string) => void
}

export const SupervisorApprovalsSection: React.FC<SupervisorApprovalsSectionProps> = ({
  overview: externalOverview,
  loading: externalLoading,
  onRefresh,
  onOpenGrievance,
}) => {
  const { overview, loading, error, refresh } = useOptionalStaffOverview(
    externalOverview,
    externalLoading,
    onRefresh,
  )
  const [approvalFilter, setApprovalFilter] = useState<'PENDING' | 'all'>('PENDING')
  const [pagedItems, setPagedItems] = useState<AiActionApprovalRecord[]>([])
  const [pagedTotal, setPagedTotal] = useState<number>(0)
  const [pagedPending, setPagedPending] = useState<number>(0)
  const [pagedOffset, setPagedOffset] = useState<number>(0)
  const [pagedLoading, setPagedLoading] = useState<boolean>(false)
  const [pagedError, setPagedError] = useState<string | null>(null)
  const useServerPaging = externalOverview === undefined
  const reqSeqRef = useRef(0)

  const loadPagedApprovals = useCallback(
    async (filter: 'PENDING' | 'all', offset: number) => {
      if (!useServerPaging) return
      const seq = ++reqSeqRef.current
      setPagedLoading(true)
      try {
        const res = await fetchApprovalsPaged({
          statusFilter: filter,
          limit: PAGE_SIZE,
          offset,
        })
        if (reqSeqRef.current !== seq) return
        setPagedItems(res.items)
        setPagedTotal(res.total)
        setPagedPending(res.pending_count)
        setPagedError(null)
      } catch (err) {
        if (reqSeqRef.current !== seq) return
        setPagedError(err instanceof Error ? err.message : 'Unable to load approvals.')
      } finally {
        if (reqSeqRef.current === seq) setPagedLoading(false)
      }
    },
    [useServerPaging],
  )

  useEffect(() => {
    if (!useServerPaging) return
    const timer = window.setTimeout(() => {
      void loadPagedApprovals(approvalFilter, pagedOffset)
    }, 0)
    return () => window.clearTimeout(timer)
  }, [approvalFilter, loadPagedApprovals, pagedOffset, useServerPaging])

  const approvals = overview?.approvals ?? []
  const filteredApprovals = useServerPaging
    ? pagedItems
    : approvalFilter === 'PENDING'
      ? approvals.filter((a) => a.status === 'PENDING')
      : approvals
  const displayPending = useServerPaging
    ? pagedPending
    : approvals.filter((a) => a.status === 'PENDING').length
  const displayTotal = useServerPaging ? pagedTotal : filteredApprovals.length
  const effectiveLoading = useServerPaging ? pagedLoading : loading
  const effectiveError = useServerPaging ? pagedError : error

  const handleRefreshAll = async () => {
    if (useServerPaging) {
      await loadPagedApprovals(approvalFilter, pagedOffset)
    } else {
      await refresh()
    }
  }

  return (
    <section className="rounded-lg border border-[var(--ls-border)] bg-white p-5 space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--ls-border)] pb-3">
        <div>
          <p className="text-xs font-medium text-[var(--ls-muted)]">Supervisor approval gate</p>
          <h2 className="text-base font-semibold text-[var(--ls-ink)] tabular-nums">
            AI Action Approvals ({displayTotal})
          </h2>
        </div>
        <div className="flex gap-2">
          <button
            type="button"
            onClick={() => {
              setPagedOffset(0)
              setApprovalFilter('PENDING')
            }}
            className={`rounded-md px-3 py-1.5 text-xs font-medium tabular-nums transition-colors ${
              approvalFilter === 'PENDING'
                ? 'bg-[#14213d] text-white'
                : 'border border-[var(--ls-border)] bg-white text-[var(--ls-ink)] hover:bg-slate-50'
            }`}
          >
            Pending ({displayPending})
          </button>
          <button
            type="button"
            onClick={() => {
              setPagedOffset(0)
              setApprovalFilter('all')
            }}
            className={`rounded-md px-3 py-1.5 text-xs font-medium tabular-nums transition-colors ${
              approvalFilter === 'all'
                ? 'bg-[#14213d] text-white'
                : 'border border-[var(--ls-border)] bg-white text-[var(--ls-ink)] hover:bg-slate-50'
            }`}
          >
            All ({useServerPaging ? Math.max(displayTotal, displayPending) : approvals.length})
          </button>
        </div>
      </div>

      {effectiveError ? (
        <div role="alert" className="rounded-md border border-rose-300 bg-rose-50 px-3 py-2 text-xs text-rose-900">
          {effectiveError}
        </div>
      ) : null}

      {effectiveLoading ? (
        <p className="text-xs text-[var(--ls-muted)]">Loading approval items...</p>
      ) : filteredApprovals.length === 0 ? (
        <p className="text-xs text-[var(--ls-muted)]">No matching approval items.</p>
      ) : (
        <div className="space-y-3">
          {filteredApprovals.map((approval) => (
            <AiApprovalCard
              key={approval.id}
              approval={approval}
              onOpenGrievance={onOpenGrievance}
              onDecided={() => void handleRefreshAll()}
            />
          ))}
        </div>
      )}

      {useServerPaging && pagedTotal > PAGE_SIZE ? (
        <div className="flex items-center justify-between border-t border-[var(--ls-border)] pt-3 text-xs text-[var(--ls-muted)] tabular-nums">
          <span>
            Showing {pagedOffset + 1}–{Math.min(pagedOffset + pagedItems.length, pagedTotal)} of{' '}
            {pagedTotal}
          </span>
          <div className="flex gap-2">
            <button
              type="button"
              disabled={pagedOffset === 0 || pagedLoading}
              onClick={() => setPagedOffset((o) => Math.max(0, o - PAGE_SIZE))}
              className="rounded border border-[var(--ls-border)] px-2.5 py-1 disabled:opacity-50"
            >
              Previous
            </button>
            <button
              type="button"
              disabled={pagedOffset + PAGE_SIZE >= pagedTotal || pagedLoading}
              onClick={() => setPagedOffset((o) => o + PAGE_SIZE)}
              className="rounded border border-[var(--ls-border)] px-2.5 py-1 disabled:opacity-50"
            >
              Next
            </button>
          </div>
        </div>
      ) : null}
    </section>
  )
}

export interface SupervisorWorkAndDelegationSectionProps {
  overview?: StaffSupervisorOverviewResponse | null
  loading?: boolean
  onRefresh?: () => Promise<void> | void
  onOpenGrievance: (ref: string) => void
  onFeedback?: (msg: { kind: 'notice' | 'error'; text: string }) => void
}

export const SupervisorWorkAndDelegationSection: React.FC<
  SupervisorWorkAndDelegationSectionProps
> = ({
  overview: externalOverview,
  loading: externalLoading,
  onRefresh,
  onOpenGrievance,
  onFeedback,
}) => {
  const { overview, loading, error, refresh } = useOptionalStaffOverview(
    externalOverview,
    externalLoading,
    onRefresh,
  )

  const staffScope = useContext(StaffScopeContext)
  const authorizedDepts = staffScope?.permittedDepartments ?? []
  const isSupervisor = Boolean(staffScope?.isSupervisor)

  const useServerPaging = externalOverview === undefined
  const [bucket, setBucket] = useState<WorkItemFilterBucket>('all')
  const [pagedItems, setPagedItems] = useState<DepartmentWorkExecutionRecord[]>([])
  const [pagedCounts, setPagedCounts] = useState<WorkItemBucketCounts | null>(null)
  const [pagedTotal, setPagedTotal] = useState<number>(0)
  const [pagedOffset, setPagedOffset] = useState<number>(0)
  const [pagedLoading, setPagedLoading] = useState<boolean>(false)
  const [pagedError, setPagedError] = useState<string | null>(null)
  const workSeqRef = useRef(0)

  const loadPagedWorkItems = useCallback(
    async (nextBucket: WorkItemFilterBucket, nextOffset: number) => {
      if (!useServerPaging) return
      const seq = ++workSeqRef.current
      setPagedLoading(true)
      try {
        const res = await fetchWorkItemsPaged({
          bucket: nextBucket,
          limit: PAGE_SIZE,
          offset: nextOffset,
        })
        if (workSeqRef.current !== seq) return
        setPagedItems(res.items)
        setPagedCounts(res.counts)
        setPagedTotal(res.total)
        setPagedError(null)
      } catch (err) {
        if (workSeqRef.current !== seq) return
        setPagedError(err instanceof Error ? err.message : 'Unable to load AI work items.')
      } finally {
        if (workSeqRef.current === seq) setPagedLoading(false)
      }
    },
    [useServerPaging],
  )

  useEffect(() => {
    if (!useServerPaging) return
    const timer = window.setTimeout(() => {
      void loadPagedWorkItems(bucket, pagedOffset)
    }, 0)
    return () => window.clearTimeout(timer)
  }, [bucket, loadPagedWorkItems, pagedOffset, useServerPaging])

  const displayedWorkItems = useServerPaging ? pagedItems : overview?.work_items ?? []
  const effectiveCounts: WorkItemBucketCounts = pagedCounts ?? {
    active_ai: (overview?.work_items ?? []).filter(
      (i) => i.work_item.status === 'QUEUED_FOR_EMPLOYEE' || i.work_item.status === 'RUNNING',
    ).length,
    needs_my_action: (overview?.work_items ?? []).filter((i) =>
      [
        'WAITING_FOR_REVIEW',
        'ACKNOWLEDGED_BY_STAFF',
        'BLOCKED_EMPLOYEE_UNAVAILABLE',
        'FAILED',
      ].includes(i.work_item.status),
    ).length,
    pending_approvals: (overview?.approvals ?? []).filter((a) => a.status === 'PENDING').length,
    blocked_or_failed: (overview?.work_items ?? []).filter((i) =>
      ['BLOCKED_EMPLOYEE_UNAVAILABLE', 'FAILED'].includes(i.work_item.status),
    ).length,
    completed_ai: (overview?.work_items ?? []).filter((i) =>
      ['COMPLETED', 'HANDLED'].includes(i.work_item.status),
    ).length,
    total: (overview?.work_items ?? []).length,
  }
  const visibleWorkItems = useServerPaging
    ? displayedWorkItems
    : displayedWorkItems.filter((item) => {
        const s = item.work_item.status
        if (bucket === 'active_ai') return s === 'QUEUED_FOR_EMPLOYEE' || s === 'RUNNING'
        if (bucket === 'needs_my_action')
          return [
            'WAITING_FOR_REVIEW',
            'ACKNOWLEDGED_BY_STAFF',
            'BLOCKED_EMPLOYEE_UNAVAILABLE',
            'FAILED',
          ].includes(s)
        if (bucket === 'blocked_or_failed')
          return s === 'BLOCKED_EMPLOYEE_UNAVAILABLE' || s === 'FAILED'
        if (bucket === 'completed_ai') return s === 'COMPLETED' || s === 'HANDLED'
        return true
      })

  const [grievanceRef, setGrievanceRef] = useState('')
  const [objective, setObjective] = useState('')
  const [targetDeptCode, setTargetDeptCode] = useState('')
  const [coordinating, setCoordinating] = useState(false)
  const [runningWorkId, setRunningWorkId] = useState<string | null>(null)
  const [localError, setLocalError] = useState<string | null>(null)
  const [localNotice, setLocalNotice] = useState<string | null>(null)

  const emitError = (text: string) => {
    setLocalError(text)
    setLocalNotice(null)
    onFeedback?.({ kind: 'error', text })
  }

  const emitNotice = (text: string) => {
    setLocalNotice(text)
    setLocalError(null)
    onFeedback?.({ kind: 'notice', text })
  }

  const handleCoordinate = async (e: React.FormEvent) => {
    e.preventDefault()
    if (grievanceRef.trim().length < 2 || objective.trim().length < 5) {
      emitError('Enter a grievance reference and a coordination objective (5+ characters).')
      return
    }
    setCoordinating(true)
    setLocalError(null)
    setLocalNotice(null)
    try {
      const res = await coordinateSupervisorTask({
        grievance_ref_or_id: grievanceRef.trim(),
        objective: objective.trim(),
        target_department_code: targetDeptCode.trim() || null,
      })
      emitNotice(
        `Supervisor coordination ${res.root_assignment.status} (${res.child_assignments.length} child delegation(s)).`,
      )
      setObjective('')
      await refresh()
    } catch (err) {
      emitError(err instanceof Error ? err.message : 'Supervisor coordination failed.')
    } finally {
      setCoordinating(false)
    }
  }

  const handleRunWorkItem = async (workItemId: string, forceRetry: boolean) => {
    setRunningWorkId(workItemId)
    setLocalError(null)
    setLocalNotice(null)
    try {
      const res = await executeDepartmentWorkItem(workItemId, forceRetry)
      emitNotice(
        `Department employee ${res.employee_name || ''} work item -> ${res.work_item.status}.`,
      )
      await refresh()
    } catch (err) {
      emitError(err instanceof Error ? err.message : 'Work execution failed.')
    } finally {
      setRunningWorkId(null)
    }
  }

  return (
    <div className="space-y-5">
      {localError || error ? (
        <div role="alert" className="rounded-lg border border-rose-300 bg-rose-50 px-4 py-2.5 text-xs text-rose-900">
          {localError || error}
        </div>
      ) : null}

      {localNotice ? (
        <div role="status" className="rounded-lg border border-emerald-300 bg-emerald-50 px-4 py-2.5 text-xs text-emerald-900">
          {localNotice}
        </div>
      ) : null}

      <section className="rounded-lg border border-[var(--ls-border)] bg-white p-5 space-y-4">
        <div className="border-b border-[var(--ls-border)] pb-3">
          <p className="text-xs font-medium text-[var(--ls-muted)]">Supervisor delegation</p>
          <h2 className="text-base font-semibold text-[var(--ls-ink)]">
            Coordinate Grievance &amp; Delegate Across Departments
          </h2>
        </div>

        <form onSubmit={handleCoordinate} className="grid grid-cols-1 gap-3 md:grid-cols-12">
          <label className="md:col-span-3 text-xs">
            <span className="font-medium text-[var(--ls-ink)]">Grievance Tracking Ref / ID</span>
            <input
              type="text"
              aria-label="Grievance Tracking Ref"
              value={grievanceRef}
              onChange={(e) => setGrievanceRef(e.target.value)}
              placeholder="e.g. LS-2026-W001"
              className="mt-1 w-full rounded-md border border-[var(--ls-border)] bg-white px-3 py-1.5 text-xs text-[var(--ls-ink)]"
            />
          </label>
          <label className="md:col-span-3 text-xs">
            <span className="font-medium text-[var(--ls-ink)]">Target Department (Optional)</span>
            {authorizedDepts.length > 0 ? (
              <select
                aria-label="Target Department Code"
                value={targetDeptCode}
                onChange={(e) => setTargetDeptCode(e.target.value)}
                className="mt-1 w-full rounded-md border border-[var(--ls-border)] bg-white px-3 py-1.5 text-xs text-[var(--ls-ink)]"
              >
                <option value="">Auto-resolve from case / scope</option>
                {authorizedDepts.map((dept) => (
                  <option
                    key={`${dept.department_id}:${dept.jurisdiction_id ?? 'all'}`}
                    value={dept.department_code}
                  >
                    {dept.department_name} ({dept.department_code})
                  </option>
                ))}
              </select>
            ) : (
              <input
                type="text"
                aria-label="Target Department Code"
                value={targetDeptCode}
                onChange={(e) => setTargetDeptCode(e.target.value)}
                placeholder="e.g. DEPT-WATER"
                className="mt-1 w-full rounded-md border border-[var(--ls-border)] bg-white px-3 py-1.5 text-xs text-[var(--ls-ink)]"
              />
            )}
          </label>
          <label className="md:col-span-4 text-xs">
            <span className="font-medium text-[var(--ls-ink)]">Coordination Objective</span>
            <input
              type="text"
              aria-label="Coordination Objective"
              value={objective}
              onChange={(e) => setObjective(e.target.value)}
              placeholder="Verify field drainage impact and confirm SLA..."
              className="mt-1 w-full rounded-md border border-[var(--ls-border)] bg-white px-3 py-1.5 text-xs text-[var(--ls-ink)]"
            />
          </label>
          <div className="md:col-span-2 flex items-end">
            <button
              type="submit"
              disabled={coordinating}
              className="w-full rounded-md bg-[#14213d] px-3 py-1.5 text-xs font-medium text-white hover:bg-[#1d2e54] disabled:opacity-50"
            >
              {coordinating ? 'Coordinating...' : 'Run Supervisor'}
            </button>
          </div>
        </form>
      </section>

      <section className="rounded-lg border border-[var(--ls-border)] bg-white p-5 space-y-4">
        <div className="flex flex-wrap items-start justify-between gap-3 border-b border-[var(--ls-border)] pb-3">
          <div>
            <p className="text-xs font-medium text-[var(--ls-muted)]">Department AI work queue</p>
            <h2 className="text-base font-semibold text-[var(--ls-ink)] tabular-nums">
              AI Work Items ({useServerPaging ? pagedTotal : visibleWorkItems.length}
              {useServerPaging ? ` of ${effectiveCounts.total}` : ''})
            </h2>
          </div>
          <div className="flex flex-wrap gap-1.5" role="group" aria-label="Filter AI work items">
            {(
              [
                ['all', `All (${effectiveCounts.total})`],
                ['active_ai', `Active AI work (${effectiveCounts.active_ai})`],
                ['needs_my_action', `Needs my action (${effectiveCounts.needs_my_action})`],
                ...(isSupervisor
                  ? [['pending_approvals', `Pending approvals (${effectiveCounts.pending_approvals})`] as const]
                  : []),
                ['blocked_or_failed', `Blocked / failed (${effectiveCounts.blocked_or_failed})`],
                ['completed_ai', `AI work complete (${effectiveCounts.completed_ai})`],
              ] as ReadonlyArray<readonly [WorkItemFilterBucket, string]>
            ).map(([key, label]) => (
              <button
                key={key}
                type="button"
                onClick={() => {
                  setPagedOffset(0)
                  setBucket(key)
                }}
                className={`rounded-md border px-2.5 py-1 text-xs font-medium tabular-nums transition-colors ${
                  bucket === key
                    ? 'border-[#14213d] bg-[#14213d] text-white'
                    : 'border-[var(--ls-border)] bg-white text-[var(--ls-ink)] hover:bg-slate-50'
                }`}
              >
                {label}
              </button>
            ))}
          </div>
        </div>

        {pagedError ? (
          <div role="alert" className="rounded-md border border-rose-300 bg-rose-50 px-3 py-2 text-xs text-rose-900">
            {pagedError}
          </div>
        ) : null}

        {!(useServerPaging ? pagedLoading : loading) && visibleWorkItems.length === 0 ? (
          <p className="text-xs text-[var(--ls-muted)]">
            No department AI work items match the selected filter in your authorized scope.
          </p>
        ) : (
          <div className="overflow-x-auto rounded-md border border-[var(--ls-border)]">
            <table className="w-full text-left border-collapse text-xs">
              <thead className="bg-[var(--ls-surface-paper)] text-xs font-medium text-[var(--ls-muted)]">
                <tr className="border-b border-[var(--ls-border)]">
                  <th className="px-3 py-2">Case</th>
                  <th className="px-3 py-2">Department Employee</th>
                  <th className="px-3 py-2">AI Status</th>
                  <th className="px-3 py-2">Progress / Next step</th>
                  <th className="px-3 py-2 text-right">Action</th>
                </tr>
              </thead>
              <tbody>
                {visibleWorkItems.map((item) => {
                  const wi = item.work_item
                  const ref = item.tracking_ref || wi.grievance_id
                  const statusMeta = deriveOfficerAiStatusMeta(wi.status, {
                    grievanceStatus: item.grievance_status,
                    explicitLabel: item.officer_ai_status,
                    actorHint: item.actor_hint,
                  })
                  const canRun =
                    wi.status === 'QUEUED_FOR_EMPLOYEE' ||
                    wi.status === 'FAILED' ||
                    wi.status === 'BLOCKED_EMPLOYEE_UNAVAILABLE'
                  return (
                    <tr key={wi.id} className="border-b border-[var(--ls-border)] bg-white">
                      <td className="px-3 py-2.5">
                        <button
                          type="button"
                          onClick={() => onOpenGrievance(ref)}
                          className="font-semibold text-[#14213d] underline underline-offset-2 hover:text-[#8b1e24] tabular-nums"
                        >
                          {ref}
                        </button>
                        <div className="text-[11px] text-[var(--ls-muted)] truncate max-w-[200px]">
                          {item.grievance_title || wi.safe_summary}
                        </div>
                      </td>
                      <td className="px-3 py-2.5">
                        <div className="font-medium text-[var(--ls-ink)]">
                          {item.employee_name || item.department_name || wi.department_id}
                        </div>
                        <div className="text-[11px] text-[var(--ls-muted)] tabular-nums">
                          {item.pinned_revision_number != null
                            ? `Rev #${item.pinned_revision_number}`
                            : 'Unpublished / unpinned'}
                        </div>
                      </td>
                      <td className="px-3 py-2.5">
                        <StatusBadge label={statusMeta.label} tone={statusMeta.tone} />
                        <div className="mt-1 text-[11px] text-[var(--ls-muted)] tabular-nums">
                          Attempts: {item.attempt_count}
                        </div>
                      </td>
                      <td className="px-3 py-2.5 max-w-[280px]">
                        <div className="text-[var(--ls-ink)] break-words">
                          {item.result_summary ||
                            wi.blocked_reason ||
                            item.error_detail ||
                            statusMeta.description}
                        </div>
                      </td>
                      <td className="px-3 py-2.5 text-right">
                        {canRun && (
                          <button
                            type="button"
                            disabled={runningWorkId !== null}
                            onClick={() =>
                              void handleRunWorkItem(wi.id, wi.status !== 'QUEUED_FOR_EMPLOYEE')
                            }
                            className="rounded border border-[#14213d] bg-white px-2.5 py-1 text-xs font-medium text-[#14213d] hover:bg-slate-50 disabled:opacity-50"
                          >
                            {runningWorkId === wi.id
                              ? 'Running...'
                              : wi.status === 'QUEUED_FOR_EMPLOYEE'
                                ? 'Run Employee'
                                : 'Retry Execution'}
                          </button>
                        )}
                      </td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>
        )}

        {useServerPaging && pagedTotal > PAGE_SIZE ? (
          <div className="flex items-center justify-between border-t border-[var(--ls-border)] pt-3 text-xs text-[var(--ls-muted)] tabular-nums">
            <span>
              Showing {pagedOffset + 1}–{Math.min(pagedOffset + pagedItems.length, pagedTotal)} of{' '}
              {pagedTotal}
            </span>
            <div className="flex gap-2">
              <button
                type="button"
                disabled={pagedOffset === 0 || pagedLoading}
                onClick={() => setPagedOffset((o) => Math.max(0, o - PAGE_SIZE))}
                className="rounded border border-[var(--ls-border)] px-2.5 py-1 disabled:opacity-50"
              >
                Previous
              </button>
              <button
                type="button"
                disabled={pagedOffset + PAGE_SIZE >= pagedTotal || pagedLoading}
                onClick={() => setPagedOffset((o) => o + PAGE_SIZE)}
                className="rounded border border-[var(--ls-border)] px-2.5 py-1 disabled:opacity-50"
              >
                Next
              </button>
            </div>
          </div>
        ) : null}
      </section>

      <section className="rounded-lg border border-[var(--ls-border)] bg-white p-5 space-y-4">
        <div className="border-b border-[var(--ls-border)] pb-3">
          <p className="text-xs font-medium text-[var(--ls-muted)]">Assignment tree</p>
          <h2 className="text-base font-semibold text-[var(--ls-ink)]">
            Supervisor &amp; Department Delegation Tree
          </h2>
        </div>
        <DelegationTreePanel
          assignments={overview?.assignments ?? []}
          onOpenGrievance={onOpenGrievance}
        />
      </section>
    </div>
  )
}

