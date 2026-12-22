import React, { useMemo, useState } from 'react'
import type {
  AiTaskAssignmentRecord,
  DepartmentWorkExecutionRecord,
} from '../../department-ai/types'

interface MultiAgentGraphViewProps {
  assignments: AiTaskAssignmentRecord[]
  workItems: DepartmentWorkExecutionRecord[]
  onOpenGrievance?: (ref: string) => void
  highlightedDepartmentCode?: string | null
  highlightedAssignmentId?: string | null
}

const STATUS_STYLE: Record<string, string> = {
  completed: 'border-emerald-300 bg-emerald-50 text-emerald-900',
  waiting_approval: 'border-amber-300 bg-amber-50 text-amber-900',
  blocked: 'border-rose-300 bg-rose-50 text-rose-900',
  failed: 'border-rose-300 bg-rose-50 text-rose-900',
  running: 'border-sky-300 bg-sky-50 text-sky-900',
  queued: 'border-slate-300 bg-slate-50 text-slate-800',
}

/**
 * Interactive workflow canvas rendering ONLY real persisted execution relationships:
 * Supervisor Coordinator -> delegated Department AI Employees -> recorded tool receipts.
 */
export const MultiAgentGraphView: React.FC<MultiAgentGraphViewProps> = ({
  assignments,
  workItems,
  onOpenGrievance,
  highlightedDepartmentCode = null,
  highlightedAssignmentId = null,
}) => {
  const [selectedId, setSelectedId] = useState<string | null>(null)
  const [zoom, setZoom] = useState<number>(1)
  const [collapsedRoots, setCollapsedRoots] = useState<Record<string, boolean>>({})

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
    () => assignments.filter((a) => !a.parent_id || a.assignment_kind === 'supervisor_root'),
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
    () => assignments.find((a) => a.id === selectedId) ?? null,
    [assignments, selectedId],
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

  const linkedWorkItem = selected ? workItemByAssignment.get(selected.id) ?? null : null

  if (roots.length === 0) {
    return (
      <div className="rounded-lg border border-[var(--ls-border)] bg-white p-6 text-sm text-[var(--ls-muted)]">
        No multi-agent execution graphs recorded yet. Once a supervisor coordinates a grievance or
        delegates to a department AI employee, the real execution topology appears here.
      </div>
    )
  }

  return (
    <div className="grid grid-cols-1 gap-4 lg:grid-cols-12">
      <div className="space-y-3 lg:col-span-8">
        <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-[var(--ls-border)] bg-white px-3 py-2 text-xs">
          <span className="font-medium text-[var(--ls-muted)] tabular-nums">
            Execution Canvas · {roots.length} root run(s) · {Math.round(zoom * 100)}%
          </span>
          <div className="flex items-center gap-1.5">
            <button
              type="button"
              aria-label="Zoom out graph"
              onClick={() => setZoom((z) => Math.max(0.75, Number((z - 0.1).toFixed(2))))}
              className="rounded border border-[var(--ls-border-strong)] bg-white px-2 py-1 text-xs font-medium text-[var(--ls-ink)]"
            >
              −
            </button>
            <button
              type="button"
              onClick={() => setZoom(1)}
              className="rounded border border-[var(--ls-border-strong)] bg-white px-2 py-1 text-xs font-medium text-[var(--ls-ink)]"
            >
              Fit
            </button>
            <button
              type="button"
              aria-label="Zoom in graph"
              onClick={() => setZoom((z) => Math.min(1.4, Number((z + 0.1).toFixed(2))))}
              className="rounded border border-[var(--ls-border-strong)] bg-white px-2 py-1 text-xs font-medium text-[var(--ls-ink)]"
            >
              +
            </button>
          </div>
        </div>

        <div className="overflow-x-auto space-y-4">
          <div style={{ transform: `scale(${zoom})`, transformOrigin: 'top left' }} className="space-y-4">
            {roots.map((root) => {
              const kids = childrenByParent.get(root.id) ?? []
              const rootStyle = STATUS_STYLE[root.status] ?? STATUS_STYLE.queued
              const isCollapsed = Boolean(collapsedRoots[root.id])
              return (
                <div
                  key={root.id}
                  className="rounded-lg border border-[var(--ls-border)] bg-white p-4 space-y-3"
                >
                  <div className="flex items-start gap-2">
                    <button
                      type="button"
                      onClick={() => setSelectedId(root.id)}
                      className={`flex-1 rounded-md border px-4 py-3 text-left transition-colors ${
                        selectedId === root.id ? 'ring-2 ring-[var(--ls-brand)]/30' : ''
                      } ${isHighlighted(root) ? 'ring-2 ring-amber-500 border-amber-500' : ''} ${rootStyle}`}
                    >
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <span className="text-xs font-semibold uppercase tracking-wide">
                          Supervisor Coordinator
                        </span>
                        <div className="flex items-center gap-1.5">
                          {isHighlighted(root) ? (
                            <span className="rounded bg-amber-100 px-1.5 py-0.5 text-[10px] font-semibold text-amber-900">
                              Replay active
                            </span>
                          ) : null}
                          <span
                            className={`rounded border border-current/25 px-2 py-0.5 text-[11px] font-medium tabular-nums ${
                              root.status === 'running' ? 'motion-safe:animate-pulse' : ''
                            }`}
                          >
                            {root.status}
                          </span>
                        </div>
                      </div>
                      <p className="mt-1 text-sm font-medium text-[var(--ls-ink)]">
                        {root.tracking_ref ? `${root.tracking_ref} · ` : ''}
                        {root.brief}
                      </p>
                    </button>
                    {kids.length > 0 ? (
                      <button
                        type="button"
                        aria-expanded={!isCollapsed}
                        onClick={() =>
                          setCollapsedRoots((prev) => ({ ...prev, [root.id]: !isCollapsed }))
                        }
                        className="rounded border border-[var(--ls-border-strong)] bg-white px-2.5 py-2 text-[11px] font-medium text-[var(--ls-ink)]"
                      >
                        {isCollapsed ? `Expand (${kids.length})` : 'Collapse'}
                      </button>
                    ) : null}
                  </div>

                  {kids.length > 0 && !isCollapsed ? (
                    <div className="space-y-2.5">
                      <svg
                        width="32"
                        height="20"
                        viewBox="0 0 32 20"
                        className="ml-6 text-[var(--ls-muted)]"
                        aria-hidden="true"
                      >
                        <defs>
                          <marker
                            id={`arrow-${root.id}`}
                            markerWidth="6"
                            markerHeight="6"
                            refX="5"
                            refY="3"
                            orient="auto"
                          >
                            <path d="M0,0 L6,3 L0,6 Z" fill="currentColor" />
                          </marker>
                        </defs>
                        <line
                          x1="12"
                          y1="0"
                          x2="12"
                          y2="16"
                          stroke="currentColor"
                          strokeWidth="1.5"
                          markerEnd={`url(#arrow-${root.id})`}
                        />
                      </svg>
                      <div className="ml-4 border-l-2 border-[var(--ls-border)] pl-4 space-y-2.5">
                        {kids.map((child) => {
                          const childStyle = STATUS_STYLE[child.status] ?? STATUS_STYLE.queued
                          const childWi = workItemByAssignment.get(child.id)
                          const toolCount = childWi?.tool_receipts.length ?? 0
                          return (
                            <div key={child.id} className="space-y-1.5">
                              <button
                                type="button"
                                onClick={() => setSelectedId(child.id)}
                                className={`w-full rounded-md border px-3.5 py-2.5 text-left transition-colors ${
                                  selectedId === child.id
                                    ? 'ring-2 ring-[var(--ls-brand)]/30'
                                    : ''
                                } ${isHighlighted(child) ? 'ring-2 ring-amber-500 border-amber-500' : ''} ${childStyle}`}
                              >
                                <div className="flex flex-wrap items-center justify-between gap-2">
                                  <span className="text-xs font-semibold">
                                    {child.target_department_name ||
                                      child.target_department_code ||
                                      'Department AI Employee'}
                                  </span>
                                  <div className="flex items-center gap-1.5">
                                    {isHighlighted(child) ? (
                                      <span className="rounded bg-amber-100 px-1.5 py-0.5 text-[10px] font-semibold text-amber-900">
                                        Replay active
                                      </span>
                                    ) : null}
                                    <span
                                      className={`rounded border border-current/25 px-2 py-0.5 text-[11px] font-medium tabular-nums ${
                                        child.status === 'running' ? 'motion-safe:animate-pulse' : ''
                                      }`}
                                    >
                                      {child.status}
                                    </span>
                                  </div>
                                </div>
                                <p className="mt-1 text-xs text-[var(--ls-ink)] line-clamp-2">
                                  {child.result_summary || child.brief}
                                </p>
                              </button>
                              {toolCount > 0 && childWi ? (
                                <div className="ml-4 flex flex-wrap gap-1.5">
                                  {childWi.tool_receipts.map((rec, i) => (
                                    <span
                                      key={`${child.id}-tool-${String(rec.call_id ?? i)}`}
                                      className="inline-flex items-center gap-1 rounded border border-[var(--ls-border)] bg-[var(--ls-canvas)] px-2 py-0.5 text-[10px] font-mono text-[var(--ls-ink)]"
                                    >
                                      → {String(rec.tool_name ?? 'tool')}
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
                    <p className="ml-4 text-xs text-[var(--ls-muted)]">
                      Single-agent run (no child delegation created).
                    </p>
                  ) : null}
                </div>
              )
            })}
          </div>
        </div>
      </div>

      <aside className="rounded-lg border border-[var(--ls-border)] bg-white p-4 space-y-3 lg:col-span-4 h-fit">
        <h3 className="text-sm font-semibold text-[var(--ls-ink)]">Node Inspector</h3>
        {!selected ? (
          <p className="text-xs text-[var(--ls-muted)]">
            Select a supervisor or department agent node to inspect its scoped objective, tool
            receipts, and outcome.
          </p>
        ) : (
          <div className="space-y-3 text-xs">
            <div className="space-y-1">
              <p className="font-medium text-[var(--ls-muted)]">Department / Role</p>
              <p className="text-[var(--ls-ink)] font-semibold">
                {selected.assignment_kind === 'supervisor_root'
                  ? 'Supervisor Coordinator'
                  : selected.target_department_name ||
                    selected.target_department_code ||
                    selected.target_department_id}
              </p>
            </div>
            <div className="space-y-1">
              <p className="font-medium text-[var(--ls-muted)]">Objective</p>
              <p className="text-[var(--ls-ink)] leading-relaxed">{selected.brief}</p>
            </div>
            <div className="grid grid-cols-2 gap-2 border-t border-[var(--ls-border)] pt-2">
              <div>
                <p className="text-[var(--ls-muted)]">Status</p>
                <p className="font-medium text-[var(--ls-ink)]">{selected.status}</p>
              </div>
              <div>
                <p className="text-[var(--ls-muted)]">Outcome</p>
                <p className="font-medium text-[var(--ls-ink)]">{selected.outcome || '—'}</p>
              </div>
            </div>
            {selected.result_summary ? (
              <div className="space-y-1 border-t border-[var(--ls-border)] pt-2">
                <p className="font-medium text-[var(--ls-muted)]">Explainable Decision Summary</p>
                <p className="text-[var(--ls-ink)] leading-relaxed">{selected.result_summary}</p>
                <p className="text-[10px] text-[var(--ls-muted)]">
                  Recorded summary only — hidden chain-of-thought is never exposed.
                </p>
              </div>
            ) : null}
            {linkedWorkItem && linkedWorkItem.tool_receipts.length > 0 ? (
              <div className="space-y-1.5 border-t border-[var(--ls-border)] pt-2">
                <p className="font-medium text-[var(--ls-muted)] tabular-nums">
                  Tool Receipts ({linkedWorkItem.tool_receipts.length})
                </p>
                <ul className="space-y-1.5">
                  {linkedWorkItem.tool_receipts.map((rec, i) => (
                    <li
                      key={`${String(rec.call_id ?? i)}`}
                      className="rounded border border-[var(--ls-border)] bg-[var(--ls-canvas)] px-2.5 py-1.5"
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
            {selected.tracking_ref && onOpenGrievance ? (
              <button
                type="button"
                onClick={() => onOpenGrievance(selected.tracking_ref!)}
                className="w-full rounded-md border border-[var(--ls-border-strong)] bg-white px-3 py-1.5 text-xs font-medium text-[var(--ls-ink)] hover:bg-[var(--ls-hover)]"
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
