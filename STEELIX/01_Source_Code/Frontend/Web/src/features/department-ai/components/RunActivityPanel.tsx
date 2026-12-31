/**
 * Persisted run-activity panel for officer conversations with a department AI employee.
 * Adapted from OpenMausBot / Ylar (`src/components/ActivityPanel.tsx`, Apache-2.0 License).
 */

import type { DepartmentAiRunRecord, ExecutionEventItem } from '../types'
import { ActivityRunCard } from './ActivityRunCard'

interface RunActivityPanelProps {
  runs: DepartmentAiRunRecord[]
  executionEvents: ExecutionEventItem[]
  refreshing: boolean
  resumingRunId?: string | null
  onRefresh: () => void
  onResumeRun?: (runId: string) => void
}

export function RunActivityPanel({
  runs,
  executionEvents,
  refreshing,
  resumingRunId = null,
  onRefresh,
  onResumeRun,
}: RunActivityPanelProps) {
  const orderedRuns = [...runs].reverse()

  return (
    <section className="space-y-2.5" aria-label="Run Activity Panel">
      <div className="flex items-center justify-between gap-2">
        <h3 className="text-xs font-semibold text-[var(--ls-ink)]">
          Activity ({runs.length})
        </h3>
        <button
          type="button"
          onClick={onRefresh}
          disabled={refreshing}
          className="shrink-0 rounded-md border border-[var(--ls-divider)] bg-[var(--ls-surface)] px-2.5 py-1 text-[11px] font-medium text-[var(--ls-ink)] hover:bg-[var(--ls-surface-subtle)] disabled:opacity-50"
        >
          {refreshing ? 'Refreshing…' : 'Refresh'}
        </button>
      </div>

      <div className="space-y-2">
        {orderedRuns.length > 0 ? (
          orderedRuns.map((run) => (
            <ActivityRunCard
              key={run.id}
              run={run}
              events={executionEvents}
              resumingRunId={resumingRunId}
              onResumeRun={onResumeRun}
            />
          ))
        ) : (
          <div className="rounded-lg border border-dashed border-[var(--ls-divider)] bg-[var(--ls-surface)] p-3 text-xs text-[var(--ls-muted)]">
            No runs yet.
          </div>
        )}
      </div>
    </section>
  )
}
