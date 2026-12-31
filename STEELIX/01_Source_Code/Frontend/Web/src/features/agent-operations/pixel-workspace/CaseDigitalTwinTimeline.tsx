import React, { useMemo, useState } from 'react'
import { ArrowRight } from 'lucide-react'
import { Button, StatusBadge } from '../../../components/ui'
import { navigateSpa } from '../../ai-support/tourEngine'
import type { CaseTimelineResponse, DigitalTwinEvent } from './liveOfficeApi'
import { formatStatusTone } from './officeLayout'

interface CaseDigitalTwinTimelineProps {
  timeline: CaseTimelineResponse | null
  loading: boolean
  error: string | null
  selectedEpoch: string
  onEpochChange: (epoch: string) => void
  isReplayMode: boolean
  replayIndex: number
  onToggleReplay: () => void
  onJumpToEvent: (index: number) => void
  onClose: () => void
  onRetry?: () => void
}

const CATEGORY_LABELS: Record<DigitalTwinEvent['category'], string> = {
  status: 'Status',
  workflow: 'Workflow',
  investigation: 'Investigation',
  tool: 'Tool receipt',
  memory: 'Memory',
  evidence: 'Evidence',
  assignment: 'Assignment',
  schedule: 'Field visit',
  communication: 'Communication',
  approval: 'Approval',
  consultation: 'Citizen feedback',
  notification: 'Notification',
  job: 'Worker job',
  wait: 'Workflow wait',
  work_order: 'Work order',
  audit: 'Audit',
}

export const CaseDigitalTwinTimeline: React.FC<CaseDigitalTwinTimelineProps> = ({
  timeline,
  loading,
  error,
  selectedEpoch,
  onEpochChange,
  isReplayMode,
  replayIndex,
  onToggleReplay,
  onJumpToEvent,
  onClose,
  onRetry,
}) => {
  const [expandedId, setExpandedId] = useState<string | null>(null)

  const filteredEvents = useMemo(() => {
    if (!timeline) return []
    if (selectedEpoch === 'all') return timeline.events
    if (selectedEpoch === 'none') return timeline.events.filter((ev) => ev.epoch === null)
    const targetEpoch = Number(selectedEpoch)
    return timeline.events.filter((ev) => ev.epoch === targetEpoch)
  }, [timeline, selectedEpoch])

  const clampedIndex =
    filteredEvents.length === 0 ? 0 : Math.min(replayIndex, filteredEvents.length - 1)
  const activeReplayEvent =
    isReplayMode && filteredEvents.length > 0 ? filteredEvents[clampedIndex] : null

  const asOfState = useMemo(() => {
    if (!isReplayMode || filteredEvents.length === 0) return null
    const upto = filteredEvents.slice(0, clampedIndex + 1)
    let statusAsOf: string | null = null
    let epochAsOf: number | null = null
    let jobAsOf: string | null = null
    let waitAsOf: string | null = null
    for (const ev of upto) {
      if (ev.category === 'status') statusAsOf = ev.status
      if (ev.epoch !== null) epochAsOf = ev.epoch
      if (ev.category === 'job') jobAsOf = ev.status
      if (ev.category === 'wait') waitAsOf = `${ev.title} (${ev.status})`
    }
    return {
      status: statusAsOf ?? 'Unknown (not recorded yet)',
      phaseEpoch:
        epochAsOf !== null
          ? `Epoch ${epochAsOf} (exact cursor per event if job/wait)`
          : 'Unknown (not recorded yet)',
      job: jobAsOf ?? 'Not recorded up to this step',
      wait: waitAsOf,
      activity: activeReplayEvent
        ? `${activeReplayEvent.activity_label} (${activeReplayEvent.status})`
        : 'Unknown',
    }
  }, [isReplayMode, filteredEvents, clampedIndex, activeReplayEvent])

  if (loading && !timeline) {
    return (
      <section
        aria-label="Case digital twin timeline"
        className="rounded-[var(--ls-radius-panel)] border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-4 text-xs text-[var(--ls-muted)]"
      >
        Loading chronological digital twin timeline…
      </section>
    )
  }

  if (error) {
    return (
      <section
        aria-label="Case digital twin timeline"
        className="space-y-2 rounded-[var(--ls-radius-panel)] border border-[var(--ls-state-danger-border)] bg-[var(--ls-state-danger-bg)] p-4 text-xs text-[var(--ls-state-danger-fg)]"
      >
        <div className="flex items-center justify-between gap-2">
          <p>{error}</p>
          <div className="flex items-center gap-2">
            {onRetry ? (
              <Button variant="secondary" size="sm" onClick={onRetry}>
                Retry
              </Button>
            ) : null}
            <Button variant="secondary" size="sm" onClick={onClose}>
              Close
            </Button>
          </div>
        </div>
      </section>
    )
  }

  if (!timeline) return null

  return (
    <section
      aria-label={`Case digital twin timeline for ${timeline.tracking_ref}`}
      className="space-y-3 rounded-[var(--ls-radius-panel)] border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-4"
    >
      {/* Header row */}
      <div className="flex flex-wrap items-start justify-between gap-3 border-b border-[var(--ls-divider)] pb-3">
        <div className="min-w-0 space-y-1">
          <div className="flex flex-wrap items-center gap-2">
            <span className="font-mono text-xs font-semibold text-[var(--ls-brand)]">
              {timeline.tracking_ref}
            </span>
            <h3 className="truncate text-sm font-semibold text-[var(--ls-ink)]">
              {timeline.title}
            </h3>
            {timeline.is_sensitive ? <StatusBadge label="Sensitive" tone="danger" /> : null}
            {timeline.identity_hiding ? (
              <StatusBadge label="Identity shielded" tone="warning" />
            ) : null}
            {timeline.active_wait_summary ? (
              <StatusBadge label={timeline.active_wait_summary} tone="warning" />
            ) : null}
          </div>
          <p className="text-[11px] text-[var(--ls-muted)]">
            Read-only timeline ({timeline.events_total} recorded event(s)) — playback controls are
            docked directly under the office floor plan above.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <Button
            variant={isReplayMode ? 'primary' : 'secondary'}
            size="sm"
            onClick={onToggleReplay}
            disabled={filteredEvents.length === 0}
          >
            {isReplayMode ? 'Exit replay' : 'Replay timeline'}
          </Button>
          <Button variant="secondary" size="sm" onClick={onClose}>
            Close
          </Button>
        </div>
      </div>

      {/* Explicit truncation warning if any source hit cap */}
      {(timeline.has_more || timeline.truncated_sources.length > 0) ? (
        <div
          role="alert"
          className="rounded border border-[var(--ls-state-warning-border)] bg-[var(--ls-state-warning-bg)] px-3 py-2 text-[11px] text-[var(--ls-state-warning-fg)]"
        >
          <strong>Incomplete history warning:</strong>{' '}
          {timeline.has_more ? 'Additional events exist beyond current page limit. ' : ''}
          {timeline.truncated_sources.length > 0
            ? `Source cap reached for: ${timeline.truncated_sources.join(', ')}.`
            : ''}
        </div>
      ) : null}

      {/* Four strictly separated state dimensions: current live vs honest as-of replay */}
      {isReplayMode && asOfState ? (
        <div className="space-y-2">
          <div className="flex flex-wrap items-center justify-between gap-2 rounded border border-[var(--ls-divider)] bg-[var(--ls-surface-subtle)] px-3 py-1.5 text-[11px] text-[var(--ls-ink-secondary)]">
            <span>
              <span className="font-semibold text-[var(--ls-ink)]">Current live state:</span>{' '}
              {timeline.canonical_status}
              {timeline.workflow_phase ? ` · ${timeline.workflow_phase}` : ''}
              {timeline.epoch !== null ? ` (e${timeline.epoch})` : ''}
              {timeline.effective_citizen_outcome
                ? ` · citizen: ${timeline.effective_citizen_outcome}`
                : ''}
            </span>
            <span className="font-mono text-[10px]">
              Showing historical state as of Step {clampedIndex + 1}
            </span>
          </div>
          <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
            <div className="rounded border border-[var(--ls-state-warning-border)] bg-[var(--ls-state-warning-bg)] px-2.5 py-2">
              <div className="text-[10px] font-medium text-[var(--ls-state-warning-fg)]">
                Canonical status (as of step)
              </div>
              <div className="mt-0.5 text-xs font-semibold text-[var(--ls-state-warning-fg)]">{asOfState.status}</div>
            </div>
            <div className="rounded border border-[var(--ls-state-warning-border)] bg-[var(--ls-state-warning-bg)] px-2.5 py-2">
              <div className="text-[10px] font-medium text-[var(--ls-state-warning-fg)]">Epoch (as of step)</div>
              <div className="mt-0.5 text-[11px] font-medium text-[var(--ls-state-warning-fg)]">
                {asOfState.phaseEpoch}
              </div>
            </div>
            <div className="rounded border border-[var(--ls-state-warning-border)] bg-[var(--ls-state-warning-bg)] px-2.5 py-2">
              <div className="text-[10px] font-medium text-[var(--ls-state-warning-fg)]">
                Worker job (as of step)
              </div>
              <div className="mt-0.5 text-[11px] font-medium text-[var(--ls-state-warning-fg)]">{asOfState.job}</div>
            </div>
            <div className="rounded border border-[var(--ls-state-warning-border)] bg-[var(--ls-state-warning-bg)] px-2.5 py-2">
              <div className="text-[10px] font-medium text-[var(--ls-state-warning-fg)]">Recorded step event</div>
              <div className="mt-0.5 text-xs font-medium text-[var(--ls-state-warning-fg)]">{asOfState.activity}</div>
            </div>
          </div>
        </div>
      ) : (
        <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
          <div className="rounded border border-[var(--ls-divider)] bg-[var(--ls-canvas)] px-2.5 py-2">
            <div className="text-[10px] font-medium text-[var(--ls-muted)]">
              Canonical status (live)
            </div>
            <div className="mt-0.5 text-xs font-semibold text-[var(--ls-ink)]">
              {timeline.canonical_status}
            </div>
          </div>
          <div className="rounded border border-[var(--ls-divider)] bg-[var(--ls-canvas)] px-2.5 py-2">
            <div className="text-[10px] font-medium text-[var(--ls-muted)]">
              Workflow phase / epoch
            </div>
            <div className="mt-0.5 font-mono text-[11px] font-medium text-[var(--ls-ink)]">
              {timeline.workflow_phase ?? 'none'}
              {timeline.epoch !== null ? ` · e${timeline.epoch}` : ''}
            </div>
          </div>
          <div className="rounded border border-[var(--ls-divider)] bg-[var(--ls-canvas)] px-2.5 py-2">
            <div className="text-[10px] font-medium text-[var(--ls-muted)]">Worker job state</div>
            <div className="mt-0.5 font-mono text-[11px] font-medium text-[var(--ls-ink)]">
              {timeline.worker_job_state ?? 'No active worker'}
            </div>
          </div>
          <div className="rounded border border-[var(--ls-divider)] bg-[var(--ls-canvas)] px-2.5 py-2">
            <div className="text-[10px] font-medium text-[var(--ls-muted)]">Activity label</div>
            <div className="mt-0.5 text-xs font-medium text-[var(--ls-ink)]">
              {timeline.activity_label}
            </div>
          </div>
        </div>
      )}

      {/* Epoch filter chips */}
      {timeline.epoch_groups.length > 0 ? (
        <div
          className="flex flex-wrap items-center gap-1.5"
          role="group"
          aria-label="Filter timeline by epoch"
        >
          <button
            type="button"
            onClick={() => onEpochChange('all')}
            aria-pressed={selectedEpoch === 'all'}
            className={`rounded border px-2.5 py-1 text-[11px] font-medium transition-colors ${
              selectedEpoch === 'all'
                ? 'border-[var(--ls-brand)] bg-[var(--ls-brand)] text-[var(--ls-on-brand)]'
                : 'border-[var(--ls-divider)] bg-[var(--ls-surface)] text-[var(--ls-ink-secondary)] hover:bg-[var(--ls-hover)]'
            }`}
          >
            All epochs ({timeline.events.length})
          </button>
          {timeline.epoch_groups.map((grp) => {
            const val = grp.epoch === null ? 'none' : String(grp.epoch)
            const active = selectedEpoch === val
            return (
              <button
                key={val}
                type="button"
                onClick={() => onEpochChange(val)}
                aria-pressed={active}
                className={`rounded border px-2.5 py-1 text-[11px] font-medium tabular-nums transition-colors ${
                  active
                    ? 'border-[var(--ls-brand)] bg-[var(--ls-brand)] text-[var(--ls-on-brand)]'
                    : 'border-[var(--ls-divider)] bg-[var(--ls-surface)] text-[var(--ls-ink-secondary)] hover:bg-[var(--ls-hover)]'
                }`}
              >
                {grp.label} ({grp.event_count})
              </button>
            )
          })}
        </div>
      ) : null}

      {/* Missing instrumentation notice */}
      {timeline.missing_instrumentation.length > 0 ? (
        <div className="rounded border border-[var(--ls-border)] bg-[var(--ls-surface-subtle)] px-3 py-2 text-[11px] text-[var(--ls-ink-secondary)]">
          <div className="font-medium text-[var(--ls-heading)]">Telemetry notes</div>
          <ul className="mt-1 list-disc space-y-0.5 pl-4">
            {timeline.missing_instrumentation.map((note, idx) => (
              <li key={idx}>{note}</li>
            ))}
          </ul>
        </div>
      ) : null}

      {/* Chronological event feed */}
      {filteredEvents.length === 0 ? (
        <p className="text-xs text-[var(--ls-muted)]">
          No recorded events for this epoch selection.
        </p>
      ) : (
        <ol className="max-h-[380px] divide-y divide-[var(--ls-divider)] overflow-y-auto pr-1">
          {filteredEvents.map((ev, idx) => {
            const isActiveStep = isReplayMode && idx === clampedIndex
            const isExpanded = expandedId === ev.event_id
            return (
              <li
                key={ev.event_id}
                onClick={() => {
                  onJumpToEvent(idx)
                }}
                className={`cursor-pointer space-y-1 px-2 py-2.5 transition-colors hover:bg-[var(--ls-hover)] ${
                  isActiveStep ? 'rounded bg-[var(--ls-selected)] ring-1 ring-[var(--ls-brand)]/30' : ''
                }`}
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex flex-wrap items-center gap-1.5">
                    <span className="rounded bg-[var(--ls-surface-subtle)] px-1.5 py-0.5 font-mono text-[10px] font-medium text-[var(--ls-ink-secondary)]">
                      {CATEGORY_LABELS[ev.category]}
                    </span>
                    {ev.memory_kind === 'recall' && ev.retrieved_count === 0 ? (
                      <span className="rounded border border-[var(--ls-state-warning-border)] bg-[var(--ls-state-warning-bg)] px-1.5 py-0.5 font-mono text-[9.5px] font-medium text-[var(--ls-state-warning-fg)]">
                        0 useful records
                      </span>
                    ) : null}
                    {ev.memory_kind === 'proposal' &&
                    ev.memory_review_status === 'pending_review' ? (
                      <span className="rounded border border-[var(--ls-state-info-border)] bg-[var(--ls-state-info-bg)] px-1.5 py-0.5 font-mono text-[9.5px] font-medium text-[var(--ls-state-info-fg)]">
                        pending supervisor review
                      </span>
                    ) : null}
                    <span className="text-xs font-medium text-[var(--ls-ink)]">{ev.title}</span>
                    {ev.epoch !== null ? (
                      <span className="font-mono text-[10px] text-[var(--ls-muted)]">
                        e{ev.epoch}
                      </span>
                    ) : null}
                  </div>
                  <div className="flex items-center gap-2">
                    <StatusBadge label={ev.status} tone={formatStatusTone(ev.status)} />
                    <span className="font-mono text-[10px] text-[var(--ls-muted)] tabular-nums">
                      {new Date(ev.timestamp).toLocaleString()}
                    </span>
                  </div>
                </div>

                {ev.summary ? (
                  <p className="text-xs leading-relaxed text-[var(--ls-ink-secondary)]">
                    {ev.summary}
                  </p>
                ) : null}

                <div className="flex flex-wrap items-center gap-x-3 gap-y-1 font-mono text-[10px] text-[var(--ls-muted)]">
                  <span>{ev.activity_label}</span>
                  <span>station: {ev.station_id}</span>
                  <span>actor: {ev.actor_kind}</span>
                  <button
                    type="button"
                    onClick={(e) => {
                      e.stopPropagation()
                      setExpandedId(isExpanded ? null : ev.event_id)
                    }}
                    className="text-[var(--ls-brand)] underline underline-offset-2"
                  >
                    {ev.source_table}:{ev.source_id.slice(0, 12)}
                  </button>
                  {ev.duration_ms !== null ? (
                    <span className="tabular-nums">{ev.duration_ms}ms</span>
                  ) : null}
                  {ev.link_path ? (
                    <button
                      type="button"
                      onClick={(e) => {
                        e.stopPropagation()
                        navigateSpa(ev.link_path!)
                      }}
                      className="inline-flex items-center gap-1 font-sans text-[11px] font-medium text-[var(--ls-link)] hover:underline"
                    >
                      Open in Execution Explorer
                      <ArrowRight className="h-3 w-3 shrink-0" strokeWidth={1.75} aria-hidden="true" />
                    </button>
                  ) : null}
                </div>

                {isExpanded ? (
                  <div className="space-y-0.5 rounded bg-[var(--ls-canvas)] px-2.5 py-1.5 font-mono text-[10px] text-[var(--ls-muted)]">
                    <div>Event ID: {ev.event_id}</div>
                    <div>Source table: {ev.source_table}</div>
                    <div>Source ID: {ev.source_id}</div>
                    {ev.call_id ? <div>Call ID: {ev.call_id}</div> : null}
                    {ev.source_refs.length > 0 ? (
                      <div className="break-all">Refs: {ev.source_refs.join(', ')}</div>
                    ) : null}
                  </div>
                ) : null}
              </li>
            )
          })}
        </ol>
      )}

      {/* Provider-neutral communications attached to this case */}
      {timeline.communications.length > 0 ? (
        <div className="space-y-2 border-t border-[var(--ls-divider)] pt-3">
          <div className="text-xs font-semibold text-[var(--ls-ink)]">
            Recorded communications ({timeline.communications.length})
          </div>
          <ul className="grid gap-2 sm:grid-cols-2">
            {timeline.communications.map((cm) => (
              <li
                key={cm.record_id}
                className="space-y-1 rounded border border-[var(--ls-divider)] bg-[var(--ls-canvas)] p-2.5 text-[11px]"
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <span className="font-mono text-[10px] font-semibold text-[var(--ls-ink)]">
                    {cm.channel} / {cm.provider} · {cm.direction}
                  </span>
                  <StatusBadge label={cm.status} tone={formatStatusTone(cm.status)} />
                </div>
                {cm.subject ? <p className="font-medium text-[var(--ls-ink)]">{cm.subject}</p> : null}
                <div className="flex flex-wrap gap-2 font-mono text-[10px] text-[var(--ls-muted)]">
                  {cm.recipient_masked ? <span>{cm.recipient_masked}</span> : null}
                  {cm.epoch !== null ? <span>e{cm.epoch}</span> : null}
                  {cm.timestamp ? <span>{new Date(cm.timestamp).toLocaleString()}</span> : null}
                </div>
                {cm.interpretation_summary ? (
                  <p className="text-[var(--ls-ink-secondary)]">{cm.interpretation_summary}</p>
                ) : null}
              </li>
            ))}
          </ul>
        </div>
      ) : null}
    </section>
  )
}
