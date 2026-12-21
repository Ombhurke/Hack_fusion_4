import React, { useMemo, useState } from 'react'
import type { TriageExecutionEventSummary } from '../../department-ai/types'

interface AgentTimelineAndReplayProps {
  events: TriageExecutionEventSummary[]
}

/**
 * Chronological event timeline with read-only zero-side-effect replay stepping.
 * Stepping through recorded events never invokes backend tools or mutations.
 */
export const AgentTimelineAndReplay: React.FC<AgentTimelineAndReplayProps> = ({ events }) => {
  const ordered = useMemo(
    () => [...events].sort((a, b) => a.seq_id - b.seq_id),
    [events],
  )
  const [cursor, setCursor] = useState<number>(ordered.length > 0 ? ordered.length - 1 : 0)

  if (ordered.length === 0) {
    return (
      <div className="rounded-lg border border-[var(--ls-border)] bg-white p-6 text-sm text-[var(--ls-muted)]">
        No execution events recorded yet. Timeline and replay populate automatically once agent runs
        persist events.
      </div>
    )
  }

  const safeCursor = Math.min(cursor, ordered.length - 1)
  const activeEvent = ordered[safeCursor]

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-[var(--ls-border)] bg-white px-4 py-3">
        <div>
          <h3 className="text-sm font-semibold text-[var(--ls-ink)]">
            Read-Only Execution Replay
          </h3>
          <p className="text-xs text-[var(--ls-muted)] tabular-nums">
            Event {safeCursor + 1} of {ordered.length} · Stepping replays recorded state only (no
            tool re-execution).
          </p>
        </div>
        <div className="flex items-center gap-2">
          <button
            type="button"
            disabled={safeCursor <= 0}
            onClick={() => setCursor((c) => Math.max(0, c - 1))}
            className="rounded-md border border-[var(--ls-border-strong)] bg-white px-3 py-1.5 text-xs font-medium text-[var(--ls-ink)] disabled:opacity-40"
          >
            Previous
          </button>
          <button
            type="button"
            disabled={safeCursor >= ordered.length - 1}
            onClick={() => setCursor((c) => Math.min(ordered.length - 1, c + 1))}
            className="rounded-md border border-[var(--ls-border-strong)] bg-white px-3 py-1.5 text-xs font-medium text-[var(--ls-ink)] disabled:opacity-40"
          >
            Next
          </button>
        </div>
      </div>

      {activeEvent ? (
        <div className="rounded-lg border border-[var(--ls-border)] bg-white p-4 space-y-2">
          <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
            <span className="font-mono font-semibold text-[var(--ls-ink)]">
              {activeEvent.event_type}
            </span>
            <span className="text-[var(--ls-muted)] tabular-nums">
              {new Date(activeEvent.occurred_at).toLocaleString()} · {activeEvent.actor_kind}
            </span>
          </div>
          <pre className="overflow-x-auto rounded border border-[var(--ls-border)] bg-[var(--ls-canvas)] p-3 text-[11px] text-[var(--ls-ink)]">
            {JSON.stringify(activeEvent.safe_payload ?? {}, null, 2)}
          </pre>
        </div>
      ) : null}

      <ol className="divide-y divide-[var(--ls-border)] rounded-lg border border-[var(--ls-border)] bg-white">
        {ordered.map((ev, idx) => (
          <li key={ev.seq_id}>
            <button
              type="button"
              onClick={() => setCursor(idx)}
              className={`flex w-full flex-wrap items-center justify-between gap-2 px-4 py-2.5 text-left text-xs transition-colors hover:bg-[var(--ls-hover)] ${
                idx === safeCursor ? 'bg-[var(--ls-brand-50)]' : ''
              }`}
            >
              <span className="font-mono font-medium text-[var(--ls-ink)]">{ev.event_type}</span>
              <span className="text-[var(--ls-muted)] tabular-nums">
                #{ev.seq_id} · {ev.actor_kind} · {new Date(ev.occurred_at).toLocaleTimeString()}
              </span>
            </button>
          </li>
        ))}
      </ol>
    </div>
  )
}
