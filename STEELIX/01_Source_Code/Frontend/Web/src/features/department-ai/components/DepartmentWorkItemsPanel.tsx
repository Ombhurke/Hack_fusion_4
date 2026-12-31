import React, { useCallback, useEffect, useRef, useState } from 'react'
import { StatusBadge } from '../../../components/ui'
import { deriveOfficerAiStatusMeta } from '../aiStatus'
import {
  executeDepartmentWorkItem,
  fetchWorkItemsPaged,
  type WorkItemFilterBucket,
} from '../api'
import type {
  DepartmentWorkExecutionRecord,
  WorkItemBucketCounts,
} from '../types'

const PAGE_SIZE = 25

export interface DepartmentWorkItemsPanelProps {
  onOpenGrievance: (ref: string) => void
}

export const DepartmentWorkItemsPanel: React.FC<DepartmentWorkItemsPanelProps> = ({
  onOpenGrievance,
}) => {
  const [bucket, setBucket] = useState<WorkItemFilterBucket>('all')
  const [pagedItems, setPagedItems] = useState<DepartmentWorkExecutionRecord[]>([])
  const [pagedCounts, setPagedCounts] = useState<WorkItemBucketCounts>({
    active_ai: 0,
    needs_my_action: 0,
    pending_approvals: 0,
    blocked_or_failed: 0,
    completed_ai: 0,
    total: 0,
  })
  const [pagedTotal, setPagedTotal] = useState<number>(0)
  const [pagedOffset, setPagedOffset] = useState<number>(0)
  const [pagedLoading, setPagedLoading] = useState<boolean>(false)
  const [pagedError, setPagedError] = useState<string | null>(null)
  const [runningWorkId, setRunningWorkId] = useState<string | null>(null)
  const reqSeqRef = useRef(0)

  const loadWorkItems = useCallback(async (activeBucket: WorkItemFilterBucket, offset: number) => {
    const seq = ++reqSeqRef.current
    setPagedLoading(true)
    try {
      const res = await fetchWorkItemsPaged({
        bucket: activeBucket,
        limit: PAGE_SIZE,
        offset,
      })
      if (reqSeqRef.current !== seq) return
      setPagedItems(res.items)
      setPagedCounts(res.counts)
      setPagedTotal(res.total)
      setPagedError(null)
    } catch (err) {
      if (reqSeqRef.current !== seq) return
      setPagedError(err instanceof Error ? err.message : 'Unable to load AI work items.')
    } finally {
      if (reqSeqRef.current === seq) setPagedLoading(false)
    }
  }, [])

  useEffect(() => {
    const timer = window.setTimeout(() => {
      void loadWorkItems(bucket, pagedOffset)
    }, 0)
    return () => window.clearTimeout(timer)
  }, [bucket, pagedOffset, loadWorkItems])

  const handleRunWorkItem = async (workItemId: string, forceRetry: boolean) => {
    setRunningWorkId(workItemId)
    setPagedError(null)
    try {
      await executeDepartmentWorkItem(workItemId, forceRetry)
      await loadWorkItems(bucket, pagedOffset)
    } catch (err) {
      setPagedError(err instanceof Error ? err.message : 'Unable to execute work item.')
    } finally {
      setRunningWorkId(null)
    }
  }

  return (
    <section className="rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface)] p-5 space-y-4">
      <div className="flex flex-wrap items-start justify-between gap-3 border-b border-[var(--ls-border)] pb-3">
        <div>
          <p className="text-xs font-medium text-[var(--ls-muted)]">Department AI work queue</p>
          <h2 className="text-base font-semibold text-[var(--ls-ink)] tabular-nums">
            AI Work Items ({pagedTotal} of {pagedCounts.total})
          </h2>
        </div>
        <div className="flex flex-wrap gap-1.5" role="group" aria-label="Filter AI work items">
          {(
            [
              ['all', `All (${pagedCounts.total})`],
              ['active_ai', `Active AI work (${pagedCounts.active_ai})`],
              ['needs_my_action', `Needs my action (${pagedCounts.needs_my_action})`],
              ['blocked_or_failed', `Blocked / failed (${pagedCounts.blocked_or_failed})`],
              ['completed_ai', `AI work complete (${pagedCounts.completed_ai})`],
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
                  ? 'border-[var(--ls-heading)] bg-[var(--ls-heading)] text-[var(--ls-on-brand)]'
                  : 'border-[var(--ls-border)] bg-[var(--ls-surface)] text-[var(--ls-ink)] hover:bg-[var(--ls-surface-subtle)]'
              }`}
            >
              {label}
            </button>
          ))}
        </div>
      </div>

      {pagedError ? (
        <div
          role="alert"
          className="rounded-md border border-[var(--ls-state-danger-border)] bg-[var(--ls-state-danger-bg)] px-3 py-2 text-xs text-[var(--ls-state-danger-fg)]"
        >
          {pagedError}
        </div>
      ) : null}

      {!pagedLoading && pagedItems.length === 0 ? (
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
              {pagedItems.map((item) => {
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
                  <tr key={wi.id} className="border-b border-[var(--ls-border)] bg-[var(--ls-surface)]">
                    <td className="px-3 py-2.5">
                      <button
                        type="button"
                        onClick={() => onOpenGrievance(ref)}
                        className="font-semibold text-[var(--ls-heading)] underline underline-offset-2 hover:text-[var(--ls-state-danger-fg)] tabular-nums"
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
                          className="rounded border border-[var(--ls-heading)] bg-[var(--ls-surface)] px-2.5 py-1 text-xs font-medium text-[var(--ls-heading)] hover:bg-[var(--ls-surface-subtle)] disabled:opacity-50"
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

      {pagedTotal > PAGE_SIZE ? (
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
