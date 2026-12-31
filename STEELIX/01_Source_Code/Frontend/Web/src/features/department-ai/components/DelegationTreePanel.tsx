import React from 'react'
import type { AiTaskAssignmentRecord } from '../types'

export interface DelegationTreePanelProps {
  assignments: AiTaskAssignmentRecord[]
  onOpenGrievance?: (trackingRef: string) => void
}

const ASSIGNMENT_BADGE: Record<AiTaskAssignmentRecord['status'], string> = {
  queued: 'border-[var(--ls-border)] bg-[var(--ls-surface-subtle)] text-[var(--ls-ink-secondary)]',
  running: 'border-[var(--ls-state-info-border)] bg-[var(--ls-state-info-bg)] text-[var(--ls-state-info-fg)]',
  waiting_children: 'border-[var(--ls-state-warning-border)] bg-[var(--ls-state-warning-bg)] text-[var(--ls-state-warning-fg)]',
  waiting_approval: 'border-[var(--ls-state-warning-border)] bg-[var(--ls-state-warning-bg)] text-[var(--ls-state-warning-fg)]',
  resume_due: 'border-[var(--ls-state-warning-border)] bg-[var(--ls-state-warning-bg)] text-[var(--ls-state-warning-fg)]',
  completed: 'border-[var(--ls-state-success-border)] bg-[var(--ls-state-success-bg)] text-[var(--ls-state-success-fg)]',
  failed: 'border-[var(--ls-state-danger-border)] bg-[var(--ls-state-danger-bg)] text-[var(--ls-state-danger-fg)]',
  cancelled: 'border-[var(--ls-border)] bg-[var(--ls-surface-subtle)] text-[var(--ls-ink-secondary)]',
  blocked: 'border-[var(--ls-state-danger-border)] bg-[var(--ls-state-danger-bg)] text-[var(--ls-state-danger-fg)]',
}

export const DelegationTreePanel: React.FC<DelegationTreePanelProps> = ({
  assignments,
  onOpenGrievance,
}) => {
  if (assignments.length === 0) {
    return (
      <p className="text-xs text-[var(--ls-ink-muted)]">
        No task delegations have been recorded yet.
      </p>
    )
  }

  return (
    <div className="space-y-2.5">
      {assignments.map((node) => {
        const ref = node.tracking_ref || node.grievance_id || 'Unscoped'
        return (
          <div
            key={node.id}
            style={{ marginLeft: `${Math.min(node.depth, 3) * 20}px` }}
            className="rounded-md border border-[var(--ls-border)] bg-[var(--ls-surface)] p-3.5 space-y-1.5"
          >
            <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
              <div className="flex flex-wrap items-center gap-2">
                <span className="font-mono text-[11px] font-semibold text-[var(--ls-ink-muted)]">
                  L{node.depth} · {node.assignment_kind}
                </span>
                <strong className="text-[var(--ls-ink)]">
                  {node.target_department_name || node.target_department_code || node.target_department_id}
                </strong>
                <span
                  className={`rounded border px-1.5 py-0.5 text-[11px] font-semibold ${ASSIGNMENT_BADGE[node.status]}`}
                >
                  {node.status}
                </span>
                {node.outcome && (
                  <span className="text-[11px] font-medium text-[var(--ls-ink-muted)]">
                    outcome: {node.outcome}
                  </span>
                )}
              </div>

              <div className="flex items-center gap-3 text-[11px] text-[var(--ls-ink-muted)] tabular-nums">
                {node.pinned_revision_number != null && (
                  <span>Rev #{node.pinned_revision_number}</span>
                )}
                <span>
                  Children {node.children_spawned}/{node.max_children}
                </span>
                {onOpenGrievance && node.grievance_id ? (
                  <button
                    type="button"
                    onClick={() => onOpenGrievance(ref)}
                    className="font-semibold text-[var(--ls-heading)] underline underline-offset-2 hover:text-[var(--ls-state-danger-fg)]"
                  >
                    Open {ref}
                  </button>
                ) : (
                  <span>{ref}</span>
                )}
              </div>
            </div>

            <p className="text-xs text-[var(--ls-ink)]">{node.brief}</p>

            {node.result_summary && (
              <div className="rounded border border-[var(--ls-border)] bg-[var(--ls-surface-paper)] px-2.5 py-1.5 text-xs text-[var(--ls-ink)]">
                <strong>Result:</strong> {node.result_summary}
              </div>
            )}

            {node.outcome_detail && (
              <div className="rounded border border-[var(--ls-state-danger-border)] bg-[var(--ls-state-danger-bg)] px-2.5 py-1.5 text-xs text-[var(--ls-state-danger-fg)]">
                {node.outcome_detail}
              </div>
            )}
          </div>
        )
      })}
    </div>
  )
}
