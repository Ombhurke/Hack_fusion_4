import type {
  AiTaskAssignmentRecord,
  DepartmentWorkExecutionRecord,
  TriageExecutionEventSummary,
} from '../department-ai/types'

export type VisualActivityState =
  | 'Understanding grievance'
  | 'Investigating'
  | 'Retrieving knowledge'
  | 'Comparing historical cases'
  | 'Delegating work'
  | 'Waiting for information'
  | 'Awaiting approval'
  | 'Revising investigation'
  | 'Failed'
  | 'Recovered'
  | 'Completed'
  | 'Pending'

/**
 * Derive a truthful human-readable visual state strictly from persisted node status,
 * recorded tool receipts, and (when provided) recorded execution events.
 */
export function deriveNodeActivityState(
  node: AiTaskAssignmentRecord,
  workItem: DepartmentWorkExecutionRecord | null,
  events: TriageExecutionEventSummary[] = [],
  opts?: { replayTimestampMs?: number | null; isReplayMode?: boolean },
): VisualActivityState {
  const replayTs = opts?.isReplayMode ? opts.replayTimestampMs ?? null : null
  const nodeStartMs = node.started_at ? Date.parse(node.started_at) : null

  if (replayTs !== null && nodeStartMs !== null && Number.isFinite(nodeStartMs)) {
    if (nodeStartMs > replayTs) {
      return 'Pending'
    }
  }

  const relevantEvents = events.filter((ev) => {
    const p = ev.safe_payload ?? {}
    const evAssign = typeof p.assignment_id === 'string' ? p.assignment_id : null
    const evDept = typeof p.department_code === 'string' ? p.department_code : null
    if (evAssign && evAssign === node.id) return true
    if (
      evDept &&
      node.target_department_code &&
      evDept.toUpperCase() === node.target_department_code.toUpperCase()
    ) {
      return true
    }
    return false
  })

  const boundedEvents =
    replayTs !== null
      ? relevantEvents.filter((ev) => {
          const ts = Date.parse(ev.occurred_at)
          return Number.isFinite(ts) && ts <= replayTs
        })
      : relevantEvents

  const latestEv = boundedEvents.length > 0 ? boundedEvents[boundedEvents.length - 1] : null
  const evType = latestEv ? latestEv.event_type.toLowerCase() : ''

  if (evType.includes('replan') || evType.includes('revis')) return 'Revising investigation'
  if (evType.includes('recover') || evType.includes('retry')) return 'Recovered'
  if (evType.includes('fail') || evType.includes('error')) return 'Failed'
  if (evType.includes('approv') && evType.includes('wait')) return 'Awaiting approval'
  if (evType.includes('clarif') || evType.includes('missing_info')) {
    return 'Waiting for information'
  }
  if (evType.includes('delegat')) return 'Delegating work'
  if (evType.includes('history')) return 'Comparing historical cases'
  if (evType.includes('knowledge') || evType.includes('rag')) return 'Retrieving knowledge'

  if (replayTs !== null) {
    const nodeFinishMs = node.finished_at ? Date.parse(node.finished_at) : null
    if (nodeFinishMs === null || !Number.isFinite(nodeFinishMs) || nodeFinishMs > replayTs) {
      if (node.assignment_kind === 'supervisor_root' && node.children_spawned > 0) {
        return 'Delegating work'
      }
      return 'Investigating'
    }
  }

  switch (node.status) {
    case 'failed':
      return 'Failed'
    case 'waiting_approval':
      return 'Awaiting approval'
    case 'blocked':
      return 'Waiting for information'
    case 'waiting_children':
      return 'Delegating work'
    case 'completed':
      return 'Completed'
    case 'queued':
      return 'Understanding grievance'
    case 'running': {
      const receipts = workItem?.tool_receipts ?? []
      const lastTool =
        receipts.length > 0 ? String(receipts[receipts.length - 1].tool_name ?? '') : ''
      if (lastTool === 'knowledge.retrieve') return 'Retrieving knowledge'
      if (lastTool === 'history.search') return 'Comparing historical cases'
      if (node.assignment_kind === 'supervisor_root') return 'Understanding grievance'
      return 'Investigating'
    }
    default:
      return 'Investigating'
  }
}

export interface ExecutionRunOption {
  runId: string
  trackingRef: string | null
  grievanceId: string | null
  departmentCode: string | null
  departmentName: string | null
  status: string
  brief: string
  startedAt: string | null
  label: string
}

/**
 * Build a deduplicated list of authoritative execution runs from assignments and work items.
 */
export function buildExecutionRunOptions(
  assignments: AiTaskAssignmentRecord[],
  workItems: DepartmentWorkExecutionRecord[],
): ExecutionRunOption[] {
  const byRunId = new Map<string, ExecutionRunOption>()

  for (const a of assignments) {
    if (a.assignment_kind !== 'supervisor_root' && a.parent_id) continue
    const rid = a.workflow_run_id
    if (!rid || byRunId.has(rid)) continue
    const shortId = rid.slice(0, 8)
    byRunId.set(rid, {
      runId: rid,
      trackingRef: a.tracking_ref ?? null,
      grievanceId: a.grievance_id ?? null,
      departmentCode: a.target_department_code ?? null,
      departmentName: a.target_department_name ?? null,
      status: a.status,
      brief: a.brief,
      startedAt: a.started_at ?? a.created_at ?? null,
      label: `${a.tracking_ref || 'Case'} · Run ${shortId} (${a.status})`,
    })
  }

  for (const wi of workItems) {
    const rid = wi.work_item.workflow_run_id
    if (!rid || byRunId.has(rid)) continue
    const shortId = rid.slice(0, 8)
    byRunId.set(rid, {
      runId: rid,
      trackingRef: wi.tracking_ref ?? null,
      grievanceId: wi.work_item.grievance_id ?? null,
      departmentCode: wi.department_code ?? null,
      departmentName: wi.department_name ?? null,
      status: wi.work_item.status.toLowerCase(),
      brief: wi.work_item.safe_summary || wi.grievance_title || 'Department AI investigation',
      startedAt: wi.started_at ?? wi.work_item.created_at ?? null,
      label: `${wi.tracking_ref || 'Case'} · Run ${shortId} (${wi.work_item.status.toLowerCase()})`,
    })
  }

  return Array.from(byRunId.values())
}

/**
 * Filter execution events strictly to one authoritative execution run so separate
 * investigations on the same grievance never mix events.
 */
export function filterEventsForExecution(
  allEvents: TriageExecutionEventSummary[],
  selectedRunId: string | null,
  assignments: AiTaskAssignmentRecord[],
  workItems: DepartmentWorkExecutionRecord[],
): TriageExecutionEventSummary[] {
  if (!selectedRunId || selectedRunId === 'all') {
    return allEvents
  }

  const runAssignmentIds = new Set<string>()
  const runWorkItemIds = new Set<string>()
  const runCorrelationIds = new Set<string>()

  const rootIds = new Set<string>()
  for (const a of assignments) {
    if (a.workflow_run_id === selectedRunId) {
      rootIds.add(a.root_id)
      runAssignmentIds.add(a.id)
      if (a.work_item_id) runWorkItemIds.add(a.work_item_id)
      if (a.correlation_id) runCorrelationIds.add(a.correlation_id)
    }
  }
  for (const a of assignments) {
    if (rootIds.has(a.root_id)) {
      runAssignmentIds.add(a.id)
      if (a.work_item_id) runWorkItemIds.add(a.work_item_id)
      if (a.correlation_id) runCorrelationIds.add(a.correlation_id)
    }
  }
  for (const wi of workItems) {
    if (wi.work_item.workflow_run_id === selectedRunId) {
      runWorkItemIds.add(wi.work_item.id)
    }
  }

  const filtered = allEvents.filter((ev) => {
    const p = ev.safe_payload ?? {}
    const topRun = ev.workflow_run_id || null
    const payloadRun = typeof p.workflow_run_id === 'string' && p.workflow_run_id ? p.workflow_run_id : null

    // Reject explicit conflicting identities between top-level and payload immediately.
    if (topRun && payloadRun && topRun !== payloadRun) {
      return false
    }
    const explicitRun = topRun || payloadRun
    if (explicitRun) {
      return explicitRun === selectedRunId
    }

    // Only use weaker correlation / assignment / work-item links when NO explicit run id exists.
    const evAssign = typeof p.assignment_id === 'string' && p.assignment_id ? p.assignment_id : null
    if (evAssign) {
      return runAssignmentIds.has(evAssign)
    }
    const evWi = typeof p.work_item_id === 'string' && p.work_item_id ? p.work_item_id : null
    if (evWi) {
      return runWorkItemIds.has(evWi)
    }
    if (ev.correlation_id) {
      return runCorrelationIds.has(ev.correlation_id)
    }
    return false
  })

  // Deduplicate by seq_id and sort deterministically even if events arrive out of order.
  const deduped = new Map<number, TriageExecutionEventSummary>()
  for (const ev of filtered) {
    if (!deduped.has(ev.seq_id)) {
      deduped.set(ev.seq_id, ev)
    }
  }
  return Array.from(deduped.values()).sort((a, b) => {
    const ta = Date.parse(a.occurred_at)
    const tb = Date.parse(b.occurred_at)
    if (Number.isFinite(ta) && Number.isFinite(tb) && ta !== tb) {
      return ta - tb
    }
    return a.seq_id - b.seq_id
  })
}

export function formatElapsedMs(ms: number): string {
  if (!Number.isFinite(ms) || ms <= 0) return '+0.0s'
  if (ms < 60_000) return `+${(ms / 1000).toFixed(1)}s`
  const min = Math.floor(ms / 60_000)
  const sec = Math.floor((ms % 60_000) / 1000)
  return `+${min}m ${sec}s`
}

export function formatWaitingDuration(createdAt: string | null): string | null {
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
