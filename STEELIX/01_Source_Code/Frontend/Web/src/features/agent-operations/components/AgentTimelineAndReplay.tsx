import React, { useEffect, useMemo, useState } from 'react'
import type { TriageExecutionEventSummary } from '../../department-ai/types'
import { formatElapsedMs } from '../executionState'

interface AgentTimelineAndReplayProps {
  events: TriageExecutionEventSummary[]
  onActiveEventChange?: (event: TriageExecutionEventSummary | null) => void
  onInteractReplay?: () => void
  compact?: boolean
}

const SPEED_MS: Record<string, number> = {
  '0.5': 1600,
  '1': 900,
  '2': 450,
}

function eventTone(eventType: string): string {
  const low = eventType.toLowerCase()
  if (low.includes('fail') || low.includes('error') || low.includes('denied') || low.includes('block')) {
    return 'border-[var(--ls-state-danger-border)] bg-[var(--ls-state-danger-bg)] text-[var(--ls-state-danger-fg)]'
  }
  if (low.includes('retry') || low.includes('recover') || low.includes('resume') || low.includes('replan')) {
    return 'border-[var(--ls-state-warning-border)] bg-[var(--ls-state-warning-bg)] text-[var(--ls-state-warning-fg)]'
  }
  if (low.includes('complet') || low.includes('succeed') || low.includes('approv')) {
    return 'border-[var(--ls-state-success-border)] bg-[var(--ls-state-success-bg)] text-[var(--ls-state-success-fg)]'
  }
  return 'border-[var(--ls-border)] bg-[var(--ls-canvas)] text-[var(--ls-muted)]'
}

/**
 * Chronological event timeline with read-only zero-side-effect replay stepping.
 * Stepping through or playing recorded events never invokes backend tools or mutations.
 */
export const AgentTimelineAndReplay: React.FC<AgentTimelineAndReplayProps> = ({
  events,
  onActiveEventChange,
  onInteractReplay,
  compact = false,
}) => {
  const ordered = useMemo(
    () => [...events].sort((a, b) => a.seq_id - b.seq_id),
    [events],
  )
  const actorOptions = useMemo(
    () => Array.from(new Set(ordered.map((e) => e.actor_kind))).sort(),
    [ordered],
  )
  const [actorFilter, setActorFilter] = useState<string>('all')
  const [playing, setPlaying] = useState(false)
  const [speed, setSpeed] = useState<string>('1')

  const filtered = useMemo(
    () =>
      actorFilter === 'all' ? ordered : ordered.filter((e) => e.actor_kind === actorFilter),
    [ordered, actorFilter],
  )

  const [cursor, setCursor] = useState<number>(ordered.length > 0 ? ordered.length - 1 : 0)
  const safeCursor = filtered.length > 0 ? Math.min(cursor, filtered.length - 1) : 0
  const activeEvent = filtered[safeCursor] ?? null

  const firstTs = ordered.length > 0 ? Date.parse(ordered[0].occurred_at) : 0
  const activeTs = activeEvent ? Date.parse(activeEvent.occurred_at) : 0
  const elapsedLabel =
    Number.isFinite(firstTs) && Number.isFinite(activeTs)
      ? formatElapsedMs(activeTs - firstTs)
      : '+0.0s'

  useEffect(() => {
    onActiveEventChange?.(activeEvent)
  }, [activeEvent, onActiveEventChange])

  useEffect(() => {
    if (!playing || filtered.length <= 1) return
    const timer = window.setInterval(() => {
      setCursor((c) => {
        if (c >= filtered.length - 1) {
          setPlaying(false)
          return filtered.length - 1
        }
        return c + 1
      })
    }, SPEED_MS[speed] ?? 900)
    return () => window.clearInterval(timer)
  }, [playing, speed, filtered.length])

  if (ordered.length === 0) {
    return (
      <div className="rounded-xl border border-[var(--ls-border)] bg-[var(--ls-surface)] px-4 py-3 text-xs text-[var(--ls-muted)]">
        No execution events recorded yet for this selection. Timeline and replay populate
        automatically once persisted events exist.
      </div>
    )
  }

  return (
    <div className="space-y-3">
      <div className="space-y-2.5 rounded-xl border border-[var(--ls-border)] bg-[var(--ls-surface)] px-4 py-3">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h3 className="text-sm font-semibold text-[var(--ls-ink)]">
              Read-Only Execution Replay
            </h3>
            <p className="text-xs text-[var(--ls-muted)] tabular-nums">
              Event {filtered.length === 0 ? 0 : safeCursor + 1} of {filtered.length} ·{' '}
              {elapsedLabel} elapsed · Recorded state only (no tool re-execution)
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <select
              aria-label="Filter replay by actor"
              value={actorFilter}
              onChange={(e) => {
                setPlaying(false)
                setActorFilter(e.target.value)
                setCursor(0)
                onInteractReplay?.()
              }}
              className="rounded-md border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-2 py-1.5 text-xs text-[var(--ls-ink)]"
            >
              <option value="all">All actors</option>
              {actorOptions.map((a) => (
                <option key={a} value={a}>
                  {a}
                </option>
              ))}
            </select>
            <select
              aria-label="Replay speed"
              value={speed}
              onChange={(e) => setSpeed(e.target.value)}
              className="rounded-md border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-2 py-1.5 text-xs text-[var(--ls-ink)]"
            >
              <option value="0.5">0.5x</option>
              <option value="1">1x</option>
              <option value="2">2x</option>
            </select>
            <button
              type="button"
              disabled={filtered.length <= 1}
              onClick={() => {
                if (!playing && safeCursor >= filtered.length - 1) setCursor(0)
                setPlaying((p) => !p)
                onInteractReplay?.()
              }}
              className="rounded-md border border-[var(--ls-brand)] bg-[var(--ls-brand)] px-3 py-1.5 text-xs font-medium text-[var(--ls-on-brand)] disabled:opacity-40"
            >
              {playing ? 'Pause' : 'Play'}
            </button>
            <button
              type="button"
              disabled={safeCursor <= 0}
              onClick={() => {
                setPlaying(false)
                setCursor((c) => Math.max(0, c - 1))
                onInteractReplay?.()
              }}
              className="rounded-md border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-3 py-1.5 text-xs font-medium text-[var(--ls-ink)] disabled:opacity-40"
            >
              Previous
            </button>
            <button
              type="button"
              disabled={safeCursor >= filtered.length - 1}
              onClick={() => {
                setPlaying(false)
                setCursor((c) => Math.min(filtered.length - 1, c + 1))
                onInteractReplay?.()
              }}
              className="rounded-md border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-3 py-1.5 text-xs font-medium text-[var(--ls-ink)] disabled:opacity-40"
            >
              Next
            </button>
          </div>
        </div>
        {filtered.length > 1 ? (
          <input
            type="range"
            aria-label="Replay event scrubber"
            min={0}
            max={filtered.length - 1}
            value={safeCursor}
            onChange={(e) => {
              setPlaying(false)
              setCursor(Number(e.target.value))
              onInteractReplay?.()
            }}
            className="w-full accent-[var(--ls-brand)]"
          />
        ) : null}
        {activeEvent ? (
          <div className="flex flex-wrap items-center justify-between gap-2 border-t border-[var(--ls-border)] pt-2 text-xs">
            <div className="flex items-center gap-2">
              <span className="font-mono font-semibold text-[var(--ls-ink)]">
                {activeEvent.event_type}
              </span>
              <span
                className={`rounded border px-2 py-0.5 text-[11px] font-medium ${eventTone(activeEvent.event_type)}`}
              >
                {activeEvent.actor_kind}
              </span>
            </div>
            <span className="text-[var(--ls-muted)] tabular-nums">
              #{activeEvent.seq_id} · {new Date(activeEvent.occurred_at).toLocaleString()}
            </span>
          </div>
        ) : null}
      </div>

      {!compact ? (
        <ol className="divide-y divide-[var(--ls-border)] rounded-xl border border-[var(--ls-border)] bg-[var(--ls-surface)] max-h-60 overflow-y-auto">
          {filtered.map((ev, idx) => (
            <li key={ev.seq_id}>
              <button
                type="button"
                onClick={() => {
                  setPlaying(false)
                  setCursor(idx)
                  onInteractReplay?.()
                }}
                className={`flex w-full flex-wrap items-center justify-between gap-2 px-4 py-2 text-left text-xs transition-colors hover:bg-[var(--ls-hover)] ${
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
      ) : (
        <details className="rounded-xl border border-[var(--ls-border)] bg-[var(--ls-surface)]">
          <summary className="cursor-pointer px-4 py-2 text-xs font-medium text-[var(--ls-muted)]">
            Event log ({filtered.length})
          </summary>
          <ol className="divide-y divide-[var(--ls-border)] border-t border-[var(--ls-border)] max-h-56 overflow-y-auto">
            {filtered.map((ev, idx) => (
              <li key={ev.seq_id}>
                <button
                  type="button"
                  onClick={() => {
                    setPlaying(false)
                    setCursor(idx)
                    onInteractReplay?.()
                  }}
                  className={`flex w-full flex-wrap items-center justify-between gap-2 px-4 py-2 text-left text-xs transition-colors hover:bg-[var(--ls-hover)] ${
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
        </details>
      )}
    </div>
  )
}
