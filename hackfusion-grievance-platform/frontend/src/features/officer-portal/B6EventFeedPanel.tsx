import React, { useMemo, useState } from 'react'
import { StatusBadge } from '../../components/ui'
import { useLocale } from '../../i18n/localeContextState'
import {
  filterB6EventsByAuthority,
  type B6EventVisibility,
  type B6OperationalEvent,
} from './b6OperationalEvents'

export interface B6EventFeedPanelProps {
  events: B6OperationalEvent[]
  canViewRestricted: boolean
  isFixturePreview?: boolean
}

export const B6EventFeedPanel: React.FC<B6EventFeedPanelProps> = ({
  events,
  canViewRestricted,
  isFixturePreview = false,
}) => {
  const { formatDateTime } = useLocale()
  const [visibilityFilter, setVisibilityFilter] = useState<'all' | B6EventVisibility>('all')

  const authorizedEvents = useMemo(
    () => filterB6EventsByAuthority(events, { canViewRestricted }),
    [events, canViewRestricted],
  )

  const visibleEvents = useMemo(() => {
    if (visibilityFilter === 'all') return authorizedEvents
    return authorizedEvents.filter((ev) => ev.visibility === visibilityFilter)
  }, [authorizedEvents, visibilityFilter])

  return (
    <section
      aria-label="B6 Operational Execution Events"
      className="rounded-lg border border-[var(--ls-border)] bg-white p-4 space-y-3"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h3 className="text-sm font-semibold text-[var(--ls-ink)]">
            Operational Execution Events (B6)
          </h3>
          <p className="text-xs text-[var(--ls-muted)]">
            Redacted, visibility-scoped event stream consumed from D1 execution telemetry.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {isFixturePreview ? (
            <StatusBadge label="Test Fixture Mode" tone="warning" />
          ) : null}
          <select
            aria-label="Filter B6 event visibility"
            value={visibilityFilter}
            onChange={(e) => setVisibilityFilter(e.target.value as 'all' | B6EventVisibility)}
            className="rounded border border-[var(--ls-border)] bg-white px-2.5 py-1 text-xs text-[var(--ls-ink)]"
          >
            <option value="all">All permitted events</option>
            <option value="public">Public only</option>
            {canViewRestricted ? <option value="restricted">Restricted (supervisor)</option> : null}
          </select>
        </div>
      </div>

      {visibleEvents.length === 0 ? (
        <div className="rounded border border-dashed border-[var(--ls-border)] bg-[var(--ls-surface-paper)] p-3 text-xs text-[var(--ls-muted)]">
          No B6 execution events have been recorded for this case yet. Live runs from D1 appear here automatically without fabricating activity.
        </div>
      ) : (
        <ul className="space-y-2">
          {visibleEvents.map((ev) => (
            <li
              key={ev.event_id}
              data-testid={`b6-event-${ev.event_id}`}
              className="rounded-md border border-[var(--ls-border)] bg-[var(--ls-surface-paper)] p-3 text-xs space-y-1"
            >
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex flex-wrap items-center gap-1.5">
                  <StatusBadge
                    label={ev.visibility === 'restricted' ? 'Restricted' : 'Public'}
                    tone={ev.visibility === 'restricted' ? 'warning' : 'neutral'}
                  />
                  <span className="font-mono font-semibold text-[var(--ls-ink)]">
                    {ev.event_type}
                  </span>
                  {ev.tool_outcome ? (
                    <StatusBadge
                      label={ev.tool_outcome}
                      tone={
                        ev.tool_outcome.toUpperCase().includes('DEN') ||
                        ev.tool_outcome.toUpperCase().includes('FAIL')
                          ? 'danger'
                          : 'success'
                      }
                    />
                  ) : null}
                </div>
                <span className="font-mono text-[11px] text-[var(--ls-muted)]">
                  {formatDateTime(ev.timestamp)}
                </span>
              </div>
              <p className="text-[var(--ls-ink)]">{ev.safe_summary}</p>
              <div className="flex flex-wrap gap-3 font-mono text-[10px] text-[var(--ls-muted)]">
                {ev.run_id ? <span>run_id: {ev.run_id}</span> : null}
                {ev.correlation_id ? <span>correlation_id: {ev.correlation_id}</span> : null}
              </div>
            </li>
          ))}
        </ul>
      )}
    </section>
  )
}
