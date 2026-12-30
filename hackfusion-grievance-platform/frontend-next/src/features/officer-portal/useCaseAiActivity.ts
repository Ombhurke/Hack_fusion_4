'use client'
import { useCallback, useEffect, useRef, useState } from 'react'
import { fetchStaffAiOverview, fetchStaffTriageDetail } from '../department-ai/api'
import type {
  AiActionApprovalRecord,
  DepartmentAiRunRecord,
  ExecutionEventItem,
  TriageExecutionEventSummary,
} from '../department-ai/types'

export interface CaseAiActivityState {
  aiRuns: DepartmentAiRunRecord[]
  aiExecutionEvents: ExecutionEventItem[]
  pendingApprovals: AiActionApprovalRecord[]
  loading: boolean
  error: string | null
  hasLoadedLive: boolean
  refresh: () => void
}

function toExecutionEventItems(
  events: TriageExecutionEventSummary[],
): ExecutionEventItem[] {
  return events.map((ev) => ({
    seq_id: ev.seq_id,
    event_type: ev.event_type,
    occurred_at: ev.occurred_at,
    safe_payload: {
      ...(ev.safe_payload ?? {}),
      ...(ev.workflow_run_id ? { workflow_run_id: ev.workflow_run_id } : {}),
      ...(ev.grievance_id ? { grievance_id: ev.grievance_id } : {}),
      ...(ev.correlation_id ? { correlation_id: ev.correlation_id } : {}),
    },
  }))
}

interface LoadedCaseSnapshot {
  ref: string
  aiRuns: DepartmentAiRunRecord[]
  aiExecutionEvents: ExecutionEventItem[]
  pendingApprovals: AiActionApprovalRecord[]
  hasLoadedLive: boolean
  error: string | null
}

/**
 * Reusable case-scoped hook loading authorized live D1 runs, triage & execution events
 * for the active grievance inside OfficerCaseWorkspace (serving Inbox, Team & Queue).
 * Synchronously isolates state whenever `trackingRef` changes to prevent cross-case leakage.
 */
export function useCaseAiActivity(
  trackingRef: string | null | undefined,
  options?: { enabled?: boolean },
): CaseAiActivityState {
  const enabled = options?.enabled ?? true
  const [snapshot, setSnapshot] = useState<LoadedCaseSnapshot | null>(null)
  const [loading, setLoading] = useState(false)
  const [refreshTick, setRefreshTick] = useState(0)
  const activeRef = useRef<string | null>(null)

  const refresh = useCallback(() => {
    setRefreshTick((t) => t + 1)
  }, [])

  useEffect(() => {
    if (!enabled || !trackingRef) {
      activeRef.current = null
      return
    }
    const target = trackingRef
    activeRef.current = target
    let cancelled = false

    const timer = window.setTimeout(() => {
      if (cancelled || activeRef.current !== target) return
      setLoading(true)
      void Promise.allSettled([
        fetchStaffAiOverview(target),
        fetchStaffTriageDetail(target),
      ])
        .then(([ovRes, triageRes]) => {
          if (cancelled || activeRef.current !== target) return
          const mergedBySeq = new Map<number, TriageExecutionEventSummary>()
          let nextRuns: DepartmentAiRunRecord[] = []
          let nextApprovals: AiActionApprovalRecord[] = []
          if (ovRes.status === 'fulfilled' && ovRes.value) {
            nextRuns = ovRes.value.runs ?? []
            for (const ev of ovRes.value.execution_events ?? []) {
              mergedBySeq.set(ev.seq_id, ev)
            }
            nextApprovals = (ovRes.value.approvals ?? []).filter(
              (a) => a.tracking_ref === target,
            )
          }
          if (triageRes.status === 'fulfilled' && triageRes.value) {
            for (const ev of triageRes.value.execution_events ?? []) {
              mergedBySeq.set(ev.seq_id, ev)
            }
          }
          if (ovRes.status === 'rejected' && triageRes.status === 'rejected') {
            setSnapshot({
              ref: target,
              aiRuns: [],
              aiExecutionEvents: [],
              pendingApprovals: [],
              hasLoadedLive: false,
              error: 'Unable to load live AI activity for this grievance.',
            })
          } else {
            const ordered = Array.from(mergedBySeq.values()).sort((a, b) => a.seq_id - b.seq_id)
            const partialErr =
              ovRes.status === 'rejected'
                ? 'AI runs & approvals could not be loaded (showing triage events only).'
                : triageRes.status === 'rejected'
                  ? 'Triage execution events could not be loaded (showing AI overview only).'
                  : null
            setSnapshot({
              ref: target,
              aiRuns: nextRuns,
              aiExecutionEvents: toExecutionEventItems(ordered),
              pendingApprovals: nextApprovals,
              hasLoadedLive: true,
              error: partialErr,
            })
          }
        })
        .finally(() => {
          if (!cancelled && activeRef.current === target) {
            setLoading(false)
          }
        })
    }, 0)

    return () => {
      cancelled = true
      window.clearTimeout(timer)
    }
  }, [trackingRef, enabled, refreshTick])

  const matchesCurrent = enabled && trackingRef && snapshot?.ref === trackingRef
  return {
    aiRuns: matchesCurrent ? snapshot.aiRuns : [],
    aiExecutionEvents: matchesCurrent ? snapshot.aiExecutionEvents : [],
    pendingApprovals: matchesCurrent ? snapshot.pendingApprovals : [],
    loading: Boolean(enabled && trackingRef && loading),
    error: matchesCurrent ? snapshot.error : null,
    hasLoadedLive: matchesCurrent ? snapshot.hasLoadedLive : false,
    refresh,
  }
}
