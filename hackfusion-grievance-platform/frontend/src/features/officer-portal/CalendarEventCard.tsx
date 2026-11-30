import React from 'react'
import { translateCanonicalStatus, translatePriorityLevel } from '../../i18n/i18n'
import { useLocale } from '../../i18n/localeContextState'
import type { OfficerCalendarEvent } from '../../types/officer'

export interface CalendarEventCardProps {
  event: OfficerCalendarEvent
  compact?: boolean
  onSelectEvent?: (event: OfficerCalendarEvent) => void
}

const PRIORITY_BADGE_STYLES: Record<string, string> = {
  CRITICAL: 'border-red-300 bg-red-50 text-red-800',
  HIGH: 'border-amber-300 bg-amber-50 text-amber-800',
  MEDIUM: 'border-slate-300 bg-slate-100 text-slate-800',
  LOW: 'border-slate-200 bg-slate-50 text-slate-600',
}

export const CalendarEventCard: React.FC<CalendarEventCardProps> = ({
  event,
  compact = false,
  onSelectEvent,
}) => {
  const { t, tDynamic, formatDateTime } = useLocale()
  const isSla = event.event_type === 'SLA_DUE'
  const priorityStyle =
    (event.priority && PRIORITY_BADGE_STYLES[event.priority]) ||
    'border-slate-200 bg-slate-50 text-slate-700'

  const accessibleLabel = `${
    isSla ? t('officerCalendar.eventTypeSla') : t('officerCalendar.eventTypeSubmission')
  }: ${event.tracking_ref}, ${event.title}, ${translateCanonicalStatus(
    tDynamic,
    event.canonical_status,
    event.status_label,
  )}`

  if (compact) {
    return (
      <button
        type="button"
        onClick={() => onSelectEvent?.(event)}
        aria-label={accessibleLabel}
        className={`w-full rounded border px-1.5 py-1 text-left text-[11px] transition-colors focus:outline-none focus:ring-2 focus:ring-slate-500 ${
          event.is_overdue
            ? 'border-red-300 bg-red-50 text-red-900 hover:bg-red-100'
            : isSla
              ? 'border-amber-300 bg-amber-50 text-amber-950 hover:bg-amber-100'
              : 'border-slate-200 bg-white text-slate-800 hover:bg-slate-50'
        }`}
      >
        <div className="flex items-center justify-between gap-1">
          <span className="truncate font-medium tabular-nums">{event.tracking_ref}</span>
          <span className="shrink-0 text-[10px] font-medium">
            {isSla ? t('officerCalendar.slaTag') : t('officerCalendar.subTag')}
          </span>
        </div>
        <p className="truncate text-[10px] text-slate-600">{event.title}</p>
      </button>
    )
  }

  return (
    <article
      aria-label={accessibleLabel}
      className="rounded-lg border border-slate-200 bg-white p-4 shadow-2xs"
    >
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="space-y-1">
          <div className="flex flex-wrap items-center gap-2">
            <span className="text-xs font-semibold tabular-nums text-slate-900">
              {event.tracking_ref}
            </span>
            <span
              className={`rounded border px-2 py-0.5 text-[11px] font-medium ${
                isSla
                  ? 'border-amber-300 bg-amber-50 text-amber-900'
                  : 'border-slate-200 bg-slate-100 text-slate-700'
              }`}
            >
              {isSla
                ? t('officerCalendar.eventTypeSla')
                : t('officerCalendar.eventTypeSubmission')}
            </span>
            {event.priority ? (
              <span className={`rounded border px-2 py-0.5 text-[11px] font-medium ${priorityStyle}`}>
                {translatePriorityLevel(tDynamic, event.priority)}
              </span>
            ) : null}
            {event.is_overdue ? (
              <span className="rounded border border-red-300 bg-red-50 px-2 py-0.5 text-[11px] font-medium text-red-800">
                {t('officerCalendar.overdueBadge')}
              </span>
            ) : null}
          </div>
          <h3 className="text-sm font-medium text-slate-900">{event.title}</h3>
        </div>

        {onSelectEvent ? (
          <button
            type="button"
            onClick={() => onSelectEvent(event)}
            className="rounded-md border border-slate-300 bg-white px-2.5 py-1 text-xs font-medium text-slate-700 hover:bg-slate-50 focus:outline-none focus:ring-2 focus:ring-slate-500"
          >
            {t('officerCalendar.inspectDetails')}
          </button>
        ) : null}
      </div>

      <dl className="mt-3 grid grid-cols-1 gap-2 border-t border-slate-100 pt-3 text-xs sm:grid-cols-3">
        <div>
          <dt className="text-slate-500">{t('officerCalendar.categoryLabel')}</dt>
          <dd className="font-medium text-slate-800">{event.category_name}</dd>
        </div>
        <div>
          <dt className="text-slate-500">{t('officerCalendar.statusLabel')}</dt>
          <dd className="font-medium text-slate-800">
            {translateCanonicalStatus(tDynamic, event.canonical_status, event.status_label)}
          </dd>
        </div>
        <div>
          <dt className="text-slate-500">{t('officerCalendar.assignmentLabel')}</dt>
          <dd className="font-medium text-slate-800">{event.assigned_officer_label}</dd>
        </div>
        <div>
          <dt className="text-slate-500">{t('officerCalendar.verifiedDeadlineLabel')}</dt>
          <dd className="font-medium text-slate-800">
            {event.sla_due_at
              ? formatDateTime(event.sla_due_at)
              : t('officerCalendar.slaUnavailableInline')}
          </dd>
        </div>
        <div>
          <dt className="text-slate-500">{t('officerCalendar.departmentLabel')}</dt>
          <dd className="font-medium text-slate-800">{event.department_name}</dd>
        </div>
        {event.jurisdiction_name ? (
          <div>
            <dt className="text-slate-500">{t('officerCalendar.jurisdictionLabel')}</dt>
            <dd className="font-medium text-slate-800">{event.jurisdiction_name}</dd>
          </div>
        ) : null}
      </dl>
    </article>
  )
}
