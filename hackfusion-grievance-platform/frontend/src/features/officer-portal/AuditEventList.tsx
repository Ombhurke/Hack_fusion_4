import React, { useState } from 'react'
import { useLocale } from '../../i18n/localeContextState'
import type { AuditComparisonEvent } from '../../types/officer'
import { AuditFieldDiff } from './AuditFieldDiff'

export interface AuditEventListProps {
  events: AuditComparisonEvent[]
}

export const AuditEventList: React.FC<AuditEventListProps> = ({ events }) => {
  const { t, formatDateTime } = useLocale()
  const [expandedIds, setExpandedIds] = useState<Record<string, boolean>>(() => {
    const initial: Record<string, boolean> = {}
    if (events[0]) initial[events[0].event_id] = true
    return initial
  })

  const toggleEvent = (eventId: string) => {
    setExpandedIds((prev) => ({ ...prev, [eventId]: !prev[eventId] }))
  }

  return (
    <ol aria-label={t('officerAudit.timelineHeading')} className="space-y-3">
      {events.map((ev) => {
        const isExpanded = Boolean(expandedIds[ev.event_id])
        return (
          <li
            key={ev.event_id}
            className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs"
          >
            <div className="flex flex-wrap items-start justify-between gap-3">
              <div className="space-y-1">
                <div className="flex flex-wrap items-center gap-2 text-xs">
                  <span className="font-semibold tabular-nums text-slate-900">
                    {ev.tracking_ref}
                  </span>
                  <span className="rounded border border-slate-200 bg-slate-100 px-2 py-0.5 font-medium text-slate-800">
                    {ev.event_type}
                  </span>
                  <span className="text-slate-600">
                    {ev.actor_label} ({t(`officerAudit.actorTypes.${ev.actor_type}`)})
                  </span>
                </div>
                <p className="text-xs tabular-nums text-slate-500">
                  {formatDateTime(ev.occurred_at)}
                </p>
                {ev.change_reason ? (
                  <p className="text-xs text-slate-700">
                    <span className="font-medium">{t('officerAudit.reasonLabel')}:</span>{' '}
                    {ev.change_reason}
                  </p>
                ) : null}
              </div>

              <button
                type="button"
                aria-expanded={isExpanded}
                onClick={() => toggleEvent(ev.event_id)}
                className="rounded-md border border-slate-300 bg-white px-3 py-1 text-xs font-medium text-slate-700 hover:bg-slate-50 focus:outline-none focus:ring-2 focus:ring-slate-500"
              >
                {isExpanded ? t('officerAudit.hideDiff') : t('officerAudit.showDiff')} (
                {ev.field_diffs.length})
              </button>
            </div>

            {isExpanded ? (
              <div className="mt-4 border-t border-slate-100 pt-4">
                <AuditFieldDiff diffs={ev.field_diffs} />
              </div>
            ) : null}
          </li>
        )
      })}
    </ol>
  )
}
