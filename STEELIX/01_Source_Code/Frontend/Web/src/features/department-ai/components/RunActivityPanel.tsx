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
    <section className="space-y-3" aria-label="Run Activity Panel">
      <div className="flex items-center justify-between gap-2">
        <h3 className="text-xs text-[var(--ls-muted)]">
          {runs.length} run{runs.length === 1 ? '' : 's'} in this chat
        </h3>
        <button
          type="button"
          onClick={onRefresh}
          disabled={refreshing}
          className="-mr-2 shrink-0 rounded-lg px-2 py-1 text-xs font-semibold text-[var(--ls-brand)] transition-colors hover:bg-[var(--ls-hover)] disabled:opacity-50"
        >
          {refreshing ? 'Refreshing…' : 'Refresh'}
        </button>
      </div>

      <div className="divide-y divide-[var(--ls-divider)]">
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
          <div className="text-sm text-[var(--ls-muted)]">
            No runs yet.
          </div>
        )}
      </div>
    </section>
  )
}
