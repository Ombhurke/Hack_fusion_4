import React, { useMemo, useState } from 'react'
import type {
  AiActionApprovalRecord,
  AiTaskAssignmentRecord,
  DepartmentWorkExecutionRecord,
  TriageExecutionEventSummary,
} from '../../department-ai/types'
import { deriveNodeActivityState, type VisualActivityState } from '../executionState'

interface MultiAgentGraphViewProps {
  assignments: AiTaskAssignmentRecord[]
  workItems: DepartmentWorkExecutionRecord[]
  events?: TriageExecutionEventSummary[]
  approvals?: AiActionApprovalRecord[]
  onOpenGrievance?: (ref: string) => void
  highlightedDepartmentCode?: string | null
  highlightedAssignmentId?: string | null
  activeReplayEvent?: TriageExecutionEventSummary | null
  isReplayMode?: boolean
  onSelectNode?: (assignment: AiTaskAssignmentRecord | null) => void
}

const STATE_BADGE: Record<VisualActivityState, string> = {
  Completed: 'border-[var(--ls-state-success-border)] bg-[var(--ls-state-success-bg)] text-[var(--ls-state-success-fg)]',
  Recovered: 'border-[var(--ls-state-success-border)] bg-[var(--ls-state-success-bg)] text-[var(--ls-state-success-fg)]',
  'Awaiting approval': 'border-[var(--ls-state-warning-border)] bg-[var(--ls-state-warning-bg)] text-[var(--ls-state-warning-fg)]',
  'Waiting for information': 'border-[var(--ls-state-warning-border)] bg-[var(--ls-state-warning-bg)] text-[var(--ls-state-warning-fg)]',
  'Revising investigation': 'border-[var(--ls-state-warning-border)] bg-[var(--ls-state-warning-bg)] text-[var(--ls-state-warning-fg)]',
  Failed: 'border-[var(--ls-state-danger-border)] bg-[var(--ls-state-danger-bg)] text-[var(--ls-state-danger-fg)]',
  'Delegating work': 'border-[var(--ls-state-info-border)] bg-[var(--ls-state-info-bg)] text-[var(--ls-state-info-fg)]',
  Investigating: 'border-[var(--ls-state-info-border)] bg-[var(--ls-state-info-bg)] text-[var(--ls-state-info-fg)]',
  'Retrieving knowledge': 'border-[var(--ls-state-info-border)] bg-[var(--ls-state-info-bg)] text-[var(--ls-state-info-fg)]',
  'Comparing historical cases': 'border-[var(--ls-state-info-border)] bg-[var(--ls-state-info-bg)] text-[var(--ls-state-info-fg)]',
  'Understanding grievance': 'border-[var(--ls-border)] bg-[var(--ls-surface-subtle)] text-[var(--ls-ink)]',
  Pending: 'border-[var(--ls-border)] bg-[var(--ls-surface-subtle)] text-[var(--ls-muted)] border-dashed',
}

const NODE_SURFACE: Record<VisualActivityState, string> = {
  Completed: 'border-[var(--ls-state-success-border)] bg-[var(--ls-surface)]',
  Recovered: 'border-[var(--ls-state-success-border)] bg-[var(--ls-surface)]',
  'Awaiting approval': 'border-[var(--ls-state-warning-border)] bg-[var(--ls-state-warning-bg)]',
  'Waiting for information': 'border-[var(--ls-state-warning-border)] bg-[var(--ls-state-warning-bg)]',
  'Revising investigation': 'border-[var(--ls-state-warning-border)] bg-[var(--ls-state-warning-bg)]',
  Failed: 'border-[var(--ls-state-danger-border)] bg-[var(--ls-state-danger-bg)]',
  'Delegating work': 'border-[var(--ls-state-info-border)] bg-[var(--ls-surface)]',
  Investigating: 'border-[var(--ls-state-info-border)] bg-[var(--ls-surface)]',
  'Retrieving knowledge': 'border-[var(--ls-state-info-border)] bg-[var(--ls-surface)]',
  'Comparing historical cases': 'border-[var(--ls-state-info-border)] bg-[var(--ls-surface)]',
  'Understanding grievance': 'border-[var(--ls-border-strong)] bg-[var(--ls-surface)]',
  Pending: 'border-[var(--ls-border)] bg-[var(--ls-surface-subtle)]/70 opacity-65',
}

/**
 * Interactive workflow canvas rendering ONLY real persisted execution relationships:
 * Coordinator -> parallel/sequential Department AI Employees -> recorded tool receipts.
 */
export const MultiAgentGraphView: React.FC<MultiAgentGraphViewProps> = ({
  assignments,
  workItems,
  events = [],
  approvals = [],
  onOpenGrievance,
  highlightedDepartmentCode = null,
  highlightedAssignmentId = null,
  activeReplayEvent = null,
  isReplayMode = false,
  onSelectNode,
}) => {
  const [selectedId, setSelectedId] = useState<string | null>(null)
  const [zoom, setZoom] = useState<number>(1)
  const [collapsedRoots, setCollapsedRoots] = useState<Record<string, boolean>>({})

  const replayTimestampMs = useMemo(() => {
    if (!isReplayMode || !activeReplayEvent?.occurred_at) return null
    const ts = Date.parse(activeReplayEvent.occurred_at)
    return Number.isFinite(ts) ? ts : null
  }, [isReplayMode, activeReplayEvent])

  const isHighlighted = (node: AiTaskAssignmentRecord): boolean => {
    if (highlightedAssignmentId && node.id === highlightedAssignmentId) return true
    if (
      highlightedDepartmentCode &&
      node.target_department_code &&
      node.target_department_code.toUpperCase() === highlightedDepartmentCode.toUpperCase()
    ) {
      return true
    }
    return false
  }

  const roots = useMemo(
    () => assignments.filter((a) => !a.parent_id),
    [assignments],
  )
  const childrenByParent = useMemo(() => {
    const map = new Map<string, AiTaskAssignmentRecord[]>()
    for (const a of assignments) {
      if (a.parent_id) {
        const list = map.get(a.parent_id) ?? []
        list.push(a)
        map.set(a.parent_id, list)
      }
    }
    return map
  }, [assignments])

  const selected = useMemo(
    () => assignments.find((a) => a.id === selectedId) ?? roots[0] ?? null,
    [assignments, selectedId, roots],
  )

  const workItemByAssignment = useMemo(() => {
    const map = new Map<string, DepartmentWorkExecutionRecord>()
    for (const a of assignments) {
      if (a.work_item_id) {
        const wi = workItems.find((w) => w.work_item.id === a.work_item_id)
        if (wi) map.set(a.id, wi)
      }
    }
    return map
  }, [assignments, workItems])

  const handleSelect = (node: AiTaskAssignmentRecord) => {
    setSelectedId(node.id)
    onSelectNode?.(node)
  }

  const linkedWorkItem = selected ? workItemByAssignment.get(selected.id) ?? null : null
  const selectedState = selected
    ? deriveNodeActivityState(selected, linkedWorkItem, events, {
        replayTimestampMs,
        isReplayMode,
      })
    : null
  const selectedEvents = selected
    ? events.filter((ev) => {
        const p = ev.safe_payload ?? {}
        const evAssign = typeof p.assignment_id === 'string' ? p.assignment_id : null
        const evDept = typeof p.department_code === 'string' ? p.department_code : null
        if (evAssign && evAssign === selected.id) return true
        if (
          evDept &&
          selected.target_department_code &&
          evDept.toUpperCase() === selected.target_department_code.toUpperCase()
        ) {
          return true
        }
        return false
      })
    : []

  const selectedApprovals = selected
    ? approvals.filter(
        (ap) =>
          (selected.grievance_id && ap.grievance_id === selected.grievance_id) ||
          (selected.work_item_id && ap.work_item_id === selected.work_item_id),
      )
    : []

  if (roots.length === 0) {
    return (
      <div className="rounded-xl border border-[var(--ls-border)] bg-[var(--ls-surface)] p-6 text-sm text-[var(--ls-muted)]">
        No multi-agent execution graphs recorded yet. Once coordination runs for a grievance or
        delegates to a department AI employee, the real execution topology appears here.
      </div>
    )
  }

  return (
    <div className="grid grid-cols-1 gap-4 lg:grid-cols-12">
      <div className="space-y-3 lg:col-span-8">
        <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-[var(--ls-border)] bg-[var(--ls-surface)] px-4 py-2 text-xs">
          <span className="font-medium text-[var(--ls-muted)] tabular-nums">
            Execution Canvas · {roots.length} root run(s) · {assignments.length} node(s) ·{' '}
            {Math.round(zoom * 100)}%
          </span>
          <div className="flex items-center gap-1.5">
            <button
              type="button"
              aria-label="Zoom out graph"
              onClick={() => setZoom((z) => Math.max(0.75, Number((z - 0.1).toFixed(2))))}
              className="rounded-md border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-2 py-1 text-xs font-medium text-[var(--ls-ink)] hover:bg-[var(--ls-hover)]"
            >
              −
            </button>
            <button
              type="button"
              onClick={() => setZoom(1)}
              className="rounded-md border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-2.5 py-1 text-xs font-medium text-[var(--ls-ink)] hover:bg-[var(--ls-hover)]"
            >
              Fit
            </button>
            <button
              type="button"
              aria-label="Zoom in graph"
              onClick={() => setZoom((z) => Math.min(1.4, Number((z + 0.1).toFixed(2))))}
              className="rounded-md border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-2 py-1 text-xs font-medium text-[var(--ls-ink)] hover:bg-[var(--ls-hover)]"
            >
              +
            </button>
          </div>
        </div>

        <div className="overflow-x-auto rounded-xl border border-[var(--ls-border)] bg-[var(--ls-canvas)] p-4">
          <div
            style={{ transform: `scale(${zoom})`, transformOrigin: 'top left' }}
            className="space-y-4"
          >
            {roots.map((root) => {
              const kids = childrenByParent.get(root.id) ?? []
              const rootWi = workItemByAssignment.get(root.id) ?? null
              const rootState = deriveNodeActivityState(root, rootWi, events, {
                replayTimestampMs,
                isReplayMode,
              })
              const isCollapsed = Boolean(collapsedRoots[root.id])
              const isParallel = kids.length >= 2

              return (
                <div
                  key={root.id}
                  className="rounded-xl border border-[var(--ls-border)] bg-[var(--ls-surface)] p-4 space-y-3"
                >
                  <div className="flex items-start gap-2">
                    <button
                      type="button"
                      onClick={() => handleSelect(root)}
                      className={`flex-1 rounded-lg border px-4 py-3 text-left transition-colors ${
                        selected?.id === root.id ? 'ring-2 ring-[var(--ls-brand)]/25' : ''
                      } ${
                        isHighlighted(root) ? 'ring-2 ring-[var(--ls-state-warning-icon)] border-[var(--ls-state-warning-border)]' : ''
                      } ${NODE_SURFACE[rootState]}`}
                    >
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <span className="text-xs font-semibold text-[var(--ls-ink)]">
                          Department Coordinator
                        </span>
                        <div className="flex items-center gap-1.5">
                          {isHighlighted(root) ? (
                            <span className="rounded bg-[var(--ls-state-warning-bg)] px-2 py-0.5 text-[11px] font-medium text-[var(--ls-state-warning-fg)]">
                              Replay active
                            </span>
                          ) : null}
                          <span
                            className={`rounded border px-2 py-0.5 text-[11px] font-medium ${STATE_BADGE[rootState]}`}
                          >
                            {rootState}
                          </span>
                        </div>
                      </div>
                      <p className="mt-1.5 text-sm font-medium text-[var(--ls-ink)]">
                        {root.tracking_ref ? `${root.tracking_ref} · ` : ''}
                        {root.brief}
                      </p>
                      <p className="mt-1 text-xs text-[var(--ls-muted)] tabular-nums">
                        Run {(root.workflow_run_id || root.id).slice(0, 8)} ·{' '}
                        {isParallel ? `${kids.length} parallel branches` : `${kids.length} child`}
                      </p>
                    </button>
                    {kids.length > 0 ? (
                      <button
                        type="button"
                        aria-expanded={!isCollapsed}
                        onClick={() =>
                          setCollapsedRoots((prev) => ({ ...prev, [root.id]: !isCollapsed }))
                        }
                        className="rounded-md border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-2.5 py-2 text-xs font-medium text-[var(--ls-ink)] hover:bg-[var(--ls-hover)]"
                      >
                        {isCollapsed ? `Expand (${kids.length})` : 'Collapse'}
                      </button>
                    ) : null}
                  </div>

                  {kids.length > 0 && !isCollapsed ? (
                    <div className="space-y-2">
                      <svg
                        width="100%"
                        height="20"
                        viewBox="0 0 240 20"
                        preserveAspectRatio="none"
                        className="text-[var(--ls-border-strong)]"
                        aria-hidden="true"
                      >
                        <line x1="120" y1="0" x2="120" y2="10" stroke="currentColor" strokeWidth="1.5" />
                        {isParallel ? (
                          <>
                            <line x1="60" y1="10" x2="180" y2="10" stroke="currentColor" strokeWidth="1.5" />
                            <line x1="60" y1="10" x2="60" y2="20" stroke="currentColor" strokeWidth="1.5" />
                            <line x1="180" y1="10" x2="180" y2="20" stroke="currentColor" strokeWidth="1.5" />
                          </>
                        ) : (
                          <line x1="120" y1="10" x2="120" y2="20" stroke="currentColor" strokeWidth="1.5" />
                        )}
                      </svg>
                      <div
                        className={`grid grid-cols-1 gap-3 ${isParallel ? 'md:grid-cols-2' : ''}`}
                      >
                        {kids.map((child) => {
                          const childWi = workItemByAssignment.get(child.id) ?? null
                          const childState = deriveNodeActivityState(child, childWi, events, {
                            replayTimestampMs,
                            isReplayMode,
                          })
                          const toolCount = childWi?.tool_receipts.length ?? 0
                          const visibleReceipts =
                            isReplayMode && replayTimestampMs !== null && childState === 'Pending'
                              ? []
                              : childWi?.tool_receipts ?? []
                          return (
                            <div
                              key={child.id}
                              className="flex flex-col gap-2 rounded-lg border border-[var(--ls-border)] bg-[var(--ls-canvas)] p-2.5"
                            >
                              <button
                                type="button"
                                onClick={() => handleSelect(child)}
                                className={`w-full rounded-md border px-3.5 py-2.5 text-left transition-colors ${
                                  selected?.id === child.id
                                    ? 'ring-2 ring-[var(--ls-brand)]/25'
                                    : ''
                                } ${
                                  isHighlighted(child)
                                    ? 'ring-2 ring-[var(--ls-state-warning-icon)] border-[var(--ls-state-warning-border)]'
                                    : ''
                                } ${NODE_SURFACE[childState]}`}
                              >
                                <div className="flex flex-wrap items-center justify-between gap-2">
                                  <span className="text-xs font-semibold text-[var(--ls-ink)]">
                                    {child.target_department_name ||
                                      child.target_department_code ||
                                      'Department AI Employee'}
                                  </span>
                                  <div className="flex items-center gap-1.5">
                                    {isHighlighted(child) ? (
                                      <span className="rounded bg-[var(--ls-state-warning-bg)] px-1.5 py-0.5 text-[10px] font-medium text-[var(--ls-state-warning-fg)]">
                                        Replay active
                                      </span>
                                    ) : null}
                                    <span
                                      className={`rounded border px-2 py-0.5 text-[10px] font-medium ${STATE_BADGE[childState]}`}
                                    >
                                      {childState}
                                    </span>
                                  </div>
                                </div>
                                <p className="mt-1 text-xs text-[var(--ls-muted)] line-clamp-2">
                                  {childState === 'Pending'
                                    ? 'Not yet started at this replay cursor.'
                                    : child.result_summary || child.brief}
                                </p>
                              </button>
                              {toolCount > 0 && visibleReceipts.length > 0 ? (
                                <div className="flex flex-wrap gap-1.5 px-1">
                                  {visibleReceipts.map((rec, i) => (
                                    <span
                                      key={`${child.id}-tool-${String(rec.call_id ?? i)}`}
                                      className="inline-flex items-center gap-1 rounded border border-[var(--ls-border)] bg-[var(--ls-surface)] px-2 py-0.5 text-[11px] font-mono text-[var(--ls-ink)]"
                                    >
                                      {String(rec.tool_name ?? 'tool')}
                                      <span className="text-[var(--ls-muted)]">
                                        ({String(rec.policy_outcome ?? 'LOGGED')})
                                      </span>
                                    </span>
                                  ))}
                                </div>
                              ) : null}
                            </div>
                          )
                        })}
                      </div>
                    </div>
                  ) : kids.length === 0 ? (
                    <p className="text-xs text-[var(--ls-muted)]">
                      Single-agent run (no child delegation recorded).
                    </p>
                  ) : null}
                </div>
              )
            })}
          </div>
        </div>
      </div>

      <aside className="rounded-xl border border-[var(--ls-border)] bg-[var(--ls-surface)] p-4 space-y-4 lg:col-span-4 h-fit">
        <div className="flex items-center justify-between gap-2 border-b border-[var(--ls-border)] pb-2.5">
          <h3 className="text-sm font-semibold text-[var(--ls-ink)]">Contextual Inspector</h3>
          {selectedState ? (
            <span
              className={`rounded border px-2 py-0.5 text-[11px] font-medium ${STATE_BADGE[selectedState]}`}
            >
              {selectedState}
            </span>
          ) : null}
        </div>
        {!selected ? (
          <p className="text-xs text-[var(--ls-muted)]">
            Select a coordinator or department agent node to inspect its scoped objective, tool
            receipts, and recorded outcome.
          </p>
        ) : (
          <div className="space-y-3 text-xs">
            <div className="space-y-1">
              <p className="font-medium text-[var(--ls-muted)]">Agent / Department</p>
              <p className="text-[var(--ls-ink)] font-semibold">
                {!selected.parent_id
                  ? 'Department Coordinator'
                  : selected.target_department_name ||
                    selected.target_department_code ||
                    selected.target_department_id}
              </p>
            </div>
            <div className="space-y-1">
              <p className="font-medium text-[var(--ls-muted)]">Objective</p>
              <p className="text-[var(--ls-ink)] leading-relaxed">{selected.brief}</p>
            </div>
            <div className="grid grid-cols-2 gap-2 border-t border-[var(--ls-border)] pt-2.5">
              <div>
                <p className="text-[var(--ls-muted)]">Status</p>
                <p className="font-medium text-[var(--ls-ink)]">{selected.status}</p>
              </div>
              <div>
                <p className="text-[var(--ls-muted)]">Outcome</p>
                <p className="font-medium text-[var(--ls-ink)]">{selected.outcome || '—'}</p>
              </div>
            </div>
            {selectedApprovals.length > 0 ? (
              <div className="space-y-1 border-t border-[var(--ls-border)] pt-2.5">
                <p className="font-medium text-[var(--ls-muted)] tabular-nums">
                  Approval status ({selectedApprovals.length})
                </p>
                {selectedApprovals.slice(0, 3).map((ap) => (
                  <p key={ap.id} className="text-[var(--ls-ink)]">
                    {ap.action_type.replace(/_/g, ' ')} ·{' '}
                    <span className="font-medium">{ap.status}</span>
                  </p>
                ))}
              </div>
            ) : null}
            {selected.result_summary ? (
              <div className="space-y-1 border-t border-[var(--ls-border)] pt-2.5">
                <p className="font-medium text-[var(--ls-muted)]">Decision explanation</p>
                <p className="text-[var(--ls-ink)] leading-relaxed">{selected.result_summary}</p>
                <p className="text-[11px] text-[var(--ls-muted)]">
                  Recorded summary only. Hidden chain-of-thought is never exposed.
                </p>
              </div>
            ) : null}
            {linkedWorkItem && linkedWorkItem.tool_receipts.length > 0 ? (
              <div className="space-y-1.5 border-t border-[var(--ls-border)] pt-2.5">
                <p className="font-medium text-[var(--ls-muted)] tabular-nums">
                  Tool receipts ({linkedWorkItem.tool_receipts.length})
                </p>
                <ul className="space-y-1.5">
                  {linkedWorkItem.tool_receipts.map((rec, i) => (
                    <li
                      key={`${String(rec.call_id ?? i)}`}
                      className="rounded-md border border-[var(--ls-border)] bg-[var(--ls-canvas)] px-2.5 py-1.5"
                    >
                      <span className="font-mono font-medium text-[var(--ls-ink)]">
                        {String(rec.tool_name ?? 'tool')}
                      </span>
                      <span className="ml-2 text-[var(--ls-muted)]">
                        {String(rec.policy_outcome ?? (rec.allowed ? 'ALLOWED' : 'DENIED'))}
                      </span>
                    </li>
                  ))}
                </ul>
              </div>
            ) : null}
            {selectedEvents.length > 0 ? (
              <div className="space-y-1 border-t border-[var(--ls-border)] pt-2.5">
                <p className="font-medium text-[var(--ls-muted)] tabular-nums">
                  Node events ({selectedEvents.length})
                </p>
                <ul className="space-y-1 text-[11px]">
                  {selectedEvents.slice(-3).map((ev) => (
                    <li key={ev.seq_id} className="font-mono text-[var(--ls-ink)]">
                      #{ev.seq_id} {ev.event_type}
                    </li>
                  ))}
                </ul>
              </div>
            ) : null}
            {activeReplayEvent ? (
              <div className="space-y-1 rounded-md border border-[var(--ls-state-warning-border)] bg-[var(--ls-state-warning-bg)] p-2.5 text-[11px]">
                <p className="font-medium text-[var(--ls-state-warning-fg)]">Active replay event</p>
                <p className="font-mono text-[var(--ls-ink)]">{activeReplayEvent.event_type}</p>
                <p className="text-[var(--ls-muted)] tabular-nums">
                  #{activeReplayEvent.seq_id} ·{' '}
                  {new Date(activeReplayEvent.occurred_at).toLocaleTimeString()}
                </p>
              </div>
            ) : null}
            {selected.tracking_ref && onOpenGrievance ? (
              <button
                type="button"
                onClick={() => onOpenGrievance(selected.tracking_ref!)}
                className="w-full rounded-md border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-3 py-1.5 text-xs font-medium text-[var(--ls-ink)] hover:bg-[var(--ls-hover)]"
              >
                Open {selected.tracking_ref}
              </button>
            ) : null}
          </div>
        )}
      </aside>
    </div>
  )
}
