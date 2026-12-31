/**
 * Single department AI run summary card with persisted status, pinned revision, tool activity,
 * and execution event audit log.
 * Adapted from OpenMausBot / Ylar (`src/components/ActivityRun.tsx`, Apache-2.0 License).
 */

import type { DepartmentAiRunRecord, ExecutionEventItem, RunStatus } from '../types'
import { ToolActivityList } from './ToolActivityList'

interface ActivityRunCardProps {
  run: DepartmentAiRunRecord
  events: ExecutionEventItem[]
  resumingRunId?: string | null
  onResumeRun?: (runId: string) => void
}

function getRunStatusPresentation(status: RunStatus): { label: string; classes: string } {
  switch (status) {
    case 'completed':
      return {
        label: 'Confirmed Success',
        classes: 'border-[var(--ls-state-success-border)] bg-[var(--ls-state-success-bg)] text-[var(--ls-state-success-fg)]',
      }
    case 'running':
      return {
        label: 'Running Execution',
        classes: 'border-[var(--ls-border-strong)] bg-[var(--ls-surface-subtle)] text-[var(--ls-heading)]',
      }
    case 'queued':
      return {
        label: 'Proposed / Queued',
        classes: 'border-[var(--ls-border-strong)] bg-[var(--ls-surface-subtle)] text-[var(--ls-heading)]',
      }
    case 'waiting_for_input':
      return {
        label: 'Waiting for Approval / Input',
        classes: 'border-[var(--ls-state-warning-border)] bg-[var(--ls-state-warning-bg)] text-[var(--ls-state-warning-fg)]',
      }
    case 'interrupted':
      return {
        label: 'Paused for Review',
        classes: 'border-[var(--ls-state-warning-border)] bg-[var(--ls-state-warning-bg)] text-[var(--ls-state-warning-fg)]',
      }
    case 'cancelled':
      return {
        label: 'Cancelled',
        classes: 'border-[var(--ls-border-strong)] bg-[var(--ls-surface-subtle)] text-[var(--ls-muted)]',
      }
    case 'failed':
    default:
      return {
        label: 'Failed / Blocked Execution',
        classes: 'border-[var(--ls-state-danger-border)] bg-[var(--ls-state-danger-bg)] text-[var(--ls-state-danger-fg)]',
      }
  }
}

export function ActivityRunCard({
  run,
  events,
  resumingRunId = null,
  onResumeRun,
}: ActivityRunCardProps) {
  const statusBadge = getRunStatusPresentation(run.status)
  const runEvents = events.filter(
    (ev) =>
      ev.safe_payload.run_id === run.id ||
      ev.safe_payload.workflow_run_id === run.workflow_run_id,
  )
  const isResuming = resumingRunId === run.id

  return (
    <div
      className="min-w-0 overflow-hidden rounded-lg border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-3 text-xs"
      data-testid={`activity-run-${run.id}`}
    >
      <div className="flex min-w-0 items-center justify-between gap-2">
        <span
          className={`shrink-0 rounded-full border px-2 py-0.5 text-[10.5px] font-semibold ${statusBadge.classes}`}
        >
          {statusBadge.label}
        </span>
        <span className="truncate font-mono text-[10.5px] text-[var(--ls-muted)]">
          v{run.published_revision_number} · {run.steps_used}s · {run.tool_calls_used}t
          {run.duration_ms !== null ? ` · ${(run.duration_ms / 1000).toFixed(1)}s` : ''}
        </span>
      </div>
      <p className="mt-1 truncate font-mono text-[10.5px] text-[var(--ls-muted)]">
        {run.model_name}
      </p>

      {run.status === 'interrupted' ? (
        <div
          role="status"
          className="mt-2 flex flex-wrap items-center justify-between gap-2 rounded border border-[var(--ls-state-warning-border)] bg-[var(--ls-state-warning-bg)] p-2.5 text-xs text-[var(--ls-state-warning-fg)]"
        >
          <div>
            <span className="font-mono font-semibold">{run.error_code ?? 'INTERRUPTED_RESUMABLE'}</span>
            {run.error_detail ? `: ${run.error_detail}` : ''}
          </div>
          {run.resumable && onResumeRun ? (
            <button
              type="button"
              disabled={isResuming}
              onClick={() => onResumeRun(run.id)}
              className="rounded bg-[var(--ls-heading)] px-2.5 py-1 text-[11px] font-medium text-[var(--ls-on-brand)] hover:opacity-95 disabled:opacity-50"
            >
              {isResuming ? 'Resuming…' : 'Resume Run'}
            </button>
          ) : null}
        </div>
      ) : null}

      {run.status === 'failed' && (run.error_code || run.error_detail) ? (
        <div
          role="alert"
          className="mt-2 rounded border border-[var(--ls-state-danger-border)] bg-[var(--ls-state-danger-bg)] p-2.5 text-xs text-[var(--ls-state-danger-fg)]"
        >
          <span className="font-mono font-semibold">{run.error_code ?? 'RUN_FAILED'}</span>
          {run.error_detail ? `: ${run.error_detail}` : ''}
        </div>
      ) : null}

      {run.tool_summary.length > 0 ? (
        <div className="mt-2.5">
          <ToolActivityList items={run.tool_summary} />
        </div>
      ) : (
        <p className="mt-2 text-[11px] text-[var(--ls-muted)]">
          No tools were invoked in this run.
        </p>
      )}

      {runEvents.length > 0 ? (
        <details className="mt-2.5 border-t border-[var(--ls-border)] pt-2">
          <summary className="cursor-pointer text-[11px] font-medium text-[var(--ls-muted)] hover:text-[var(--ls-ink)]">
            Technical execution trace ({runEvents.length} events)
          </summary>
          <ul className="mt-2 space-y-1 font-mono text-[11px] text-[var(--ls-muted)]">
            {runEvents.map((ev) => (
              <li key={ev.seq_id} className="flex items-start justify-between gap-2">
                <span className="text-[var(--ls-ink)]">{ev.event_type}</span>
                <span>{new Date(ev.occurred_at).toLocaleTimeString()}</span>
              </li>
            ))}
          </ul>
        </details>
      ) : null}
    </div>
  )
}
