/**
 * Single department AI run summary card with persisted status, pinned revision, tool activity,
 * and execution event audit log.
 * Adapted from OpenMausBot / Ylar (`src/components/ActivityRun.tsx`, Apache-2.0 License).
 */

import type { DepartmentAiRunRecord, ExecutionEventItem, RunStatus } from '../types'
import { VISUAL_COLORS } from '../../officer-portal/officerVisualTokens'
import { ToolActivityList } from './ToolActivityList'

interface ActivityRunCardProps {
  run: DepartmentAiRunRecord
  events: ExecutionEventItem[]
  resumingRunId?: string | null
  onResumeRun?: (runId: string) => void
}

function getRunStatusPresentation(status: RunStatus): { label: string; color: string } {
  switch (status) {
    case 'completed':
      return { label: 'Completed', color: VISUAL_COLORS.good }
    case 'running':
      return { label: 'Running', color: VISUAL_COLORS.brand }
    case 'queued':
      return { label: 'Queued', color: VISUAL_COLORS.none }
    case 'waiting_for_input':
      return { label: 'Waiting for approval or input', color: VISUAL_COLORS.soon }
    case 'interrupted':
      return { label: 'Paused for review', color: VISUAL_COLORS.soon }
    case 'cancelled':
      return { label: 'Cancelled', color: VISUAL_COLORS.none }
    case 'failed':
    default:
      return { label: 'Failed or blocked', color: VISUAL_COLORS.late }
  }
}

const plural = (count: number, word: string) => `${count} ${word}${count === 1 ? '' : 's'}`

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
      className="min-w-0 py-4 text-sm first:pt-0"
      data-testid={`activity-run-${run.id}`}
    >
      <div className="flex min-w-0 items-center gap-2">
        <span aria-hidden="true" className="h-2 w-2 shrink-0 rounded-full" style={{ background: statusBadge.color }} />
        <span className="font-semibold text-[var(--ls-ink)]">{statusBadge.label}</span>
      </div>
      <p className="mt-1 text-xs tabular-nums text-[var(--ls-muted)]">
        {`${plural(run.steps_used, 'step')} · ${plural(run.tool_calls_used, 'tool call')}${
          run.duration_ms !== null ? ` · ${(run.duration_ms / 1000).toFixed(1)}s` : ''
        }`}
      </p>

      {run.status === 'interrupted' ? (
        <div
          role="status"
          className="mt-2 flex flex-wrap items-center justify-between gap-2 rounded-xl bg-[var(--ls-state-warning-bg)] p-3 text-xs text-[var(--ls-state-warning-fg)]"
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
              className="rounded-lg bg-[var(--ls-brand)] px-3 py-1.5 text-xs font-semibold text-[var(--ls-on-brand)] hover:bg-[var(--ls-brand-hover)] disabled:opacity-50"
            >
              {isResuming ? 'Resuming…' : 'Resume Run'}
            </button>
          ) : null}
        </div>
      ) : null}

      {run.status === 'failed' && (run.error_code || run.error_detail) ? (
        <div
          role="alert"
          className="mt-2 rounded-xl bg-[var(--ls-state-danger-bg)] p-3 text-xs text-[var(--ls-state-danger-fg)]"
        >
          <span className="font-mono font-semibold">{run.error_code ?? 'RUN_FAILED'}</span>
          {run.error_detail ? `: ${run.error_detail}` : ''}
        </div>
      ) : null}

      {run.tool_summary.length > 0 ? (
        <div className="mt-3">
          <ToolActivityList items={run.tool_summary} />
        </div>
      ) : (
        <p className="mt-2 text-[11px] text-[var(--ls-muted)]">
          No tools used.
        </p>
      )}

      <details className="mt-3">
        <summary className="cursor-pointer text-xs text-[var(--ls-muted)] hover:text-[var(--ls-ink)]">
          Technical details
        </summary>
        <p className="mt-2 flex flex-wrap gap-x-3 text-xs text-[var(--ls-muted)]">
          <span>{run.model_name}</span>
          <span>{`Pinned Rev v${run.published_revision_number}`}</span>
        </p>
        {runEvents.length > 0 ? (
          <ul className="mt-2 space-y-1 text-[11px] text-[var(--ls-muted)]">
            {runEvents.map((ev) => (
              <li key={ev.seq_id} className="flex items-start justify-between gap-2">
                <span className="min-w-0 break-words font-mono">{ev.event_type}</span>
                <span className="shrink-0 tabular-nums">{new Date(ev.occurred_at).toLocaleTimeString()}</span>
              </li>
            ))}
          </ul>
        ) : null}
      </details>
    </div>
  )
}
