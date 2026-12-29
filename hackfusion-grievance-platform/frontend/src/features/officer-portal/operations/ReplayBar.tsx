import React from 'react'
import { formatTime, humanize } from './format'
import type { OperationsEvent } from './operationsApi'
import { SmallButton } from './parts'
import { REPLAY_SPEEDS, type ReplaySpeed, type useReplay } from './replayClock'

export const ReplayBar: React.FC<{
  events: OperationsEvent[]
  replay: ReturnType<typeof useReplay>
  incomplete: boolean
  scope: string
}> = ({ events, replay, incomplete, scope }) => {
  const now = events[replay.index]
  if (!events.length) return <p className="text-xs text-[var(--ls-muted)]">No recorded event to replay for {scope}.</p>
  return (
    <div role="group" aria-label="Replay" className="space-y-2">
      <div className="flex flex-wrap items-center gap-1.5">
        <SmallButton onClick={replay.active ? replay.toggle : replay.start}>{replay.playing ? 'Pause' : replay.active ? 'Resume' : 'Replay history'}</SmallButton>
        {replay.active ? (
          <>
            <SmallButton aria-label="Previous event" disabled={replay.index === 0} onClick={() => replay.step(-1)}>Previous</SmallButton>
            <SmallButton aria-label="Next event" disabled={replay.index >= events.length - 1} onClick={() => replay.step(1)}>Next</SmallButton>
            <label className="flex items-center gap-1.5 text-xs text-[var(--ls-ink)]">Speed
              <select value={replay.speed} onChange={(e) => replay.setSpeed(Number(e.target.value) as ReplaySpeed)} className="min-h-8 rounded-[var(--ls-radius-control)] border border-[var(--ls-divider)] bg-[var(--ls-surface)] px-1.5">
                {REPLAY_SPEEDS.map((s) => <option key={s} value={s}>{s}x</option>)}
              </select>
            </label>
            <SmallButton onClick={replay.exit}>Back to live</SmallButton>
          </>
        ) : null}
        <span className="text-xs text-[var(--ls-muted)]">{replay.active && now ? `Event ${replay.index + 1} of ${events.length}, ${formatTime(now.occurred_at)}: ${humanize(now.event_type)}` : `${events.length} recorded events for ${scope}`}</span>
      </div>
      {replay.active ? (
        <input
          type="range" min={0} max={events.length - 1} value={replay.index} onChange={(e) => replay.seek(Number(e.target.value))}
          aria-label="Replay position" aria-valuetext={now ? `${formatTime(now.occurred_at)}, ${humanize(now.event_type)}` : undefined} className="w-full accent-[var(--ls-brand)]"
        />
      ) : null}
      {incomplete ? <p className="text-xs text-[var(--ls-state-warning-fg)]">Some earlier or restricted history is not loaded, so this replay is incomplete.</p> : null}
    </div>
  )
}
