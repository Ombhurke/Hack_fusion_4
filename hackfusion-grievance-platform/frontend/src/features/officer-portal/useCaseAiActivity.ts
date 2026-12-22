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

/**
 * Reusable case-scoped hook loading authorized live D1 triage & execution events
 * for the active grievance inside OfficerCaseWorkspace (serving Inbox, Team & Queue).
 */
export function useCaseAiActivity(
  trackingRef: string | null | undefined,
  options?: { enabled?: boolean },
): CaseAiActivityState {
  const enabled = options?.enabled ?? true
  const [loadedRef, setLoadedRef] = useState<string | null>(null)
  const [runs, setRuns] = useState<DepartmentAiRunRecord[]>([])
  const [aiExecutionEvents, setAiExecutionEvents] = useState<ExecutionEventItem[]>([])
  const [pendingApprovals, setPendingApprovals] = useState<AiActionApprovalRecord[]>([])
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [hasLoadedLive, setHasLoadedLive] = useState(false)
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
      setError(null)
      void Promise.allSettled([
        fetchStaffAiOverview(target),
        fetchStaffTriageDetail(target),
      ])
        .then(([ovRes, triageRes]) => {
          if (cancelled || activeRef.current !== target) return
          setLoadedRef(target)
          setRuns(ovRes.status === 'fulfilled' ? ovRes.value?.runs ?? [] : [])
          if (ovRes.status === 'rejected') {
            setPendingApprovals([])
            setError('AI runs and approvals could not be loaded. Retry to refresh this case.')
          }
          const mergedBySeq = new Map<number, TriageExecutionEventSummary>()
          if (ovRes.status === 'fulfilled' && ovRes.value) {
            for (const ev of ovRes.value.execution_events ?? []) {
              mergedBySeq.set(ev.seq_id, ev)
            }
            setPendingApprovals(
              (ovRes.value.approvals ?? []).filter((a) => a.tracking_ref === target),
            )
          }
          if (triageRes.status === 'fulfilled' && triageRes.value) {
            for (const ev of triageRes.value.execution_events ?? []) {
              mergedBySeq.set(ev.seq_id, ev)
            }
          }
          if (ovRes.status === 'rejected' && triageRes.status === 'rejected') {
            setError('Unable to load live AI activity for this grievance.')
            setHasLoadedLive(false)
            setAiExecutionEvents([])
            setPendingApprovals([])
          } else {
            const ordered = Array.from(mergedBySeq.values()).sort((a, b) => a.seq_id - b.seq_id)
            setAiExecutionEvents(toExecutionEventItems(ordered))
            setHasLoadedLive(true)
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

  const current = enabled && !!trackingRef && loadedRef === trackingRef
  return {
    aiRuns: current ? runs : [],
    aiExecutionEvents: current ? aiExecutionEvents : [],
    pendingApprovals: current ? pendingApprovals : [],
    loading: enabled && !!trackingRef && (loading || !current),
    error: current ? error : null,
    hasLoadedLive: current && hasLoadedLive,
    refresh,
  }
}
