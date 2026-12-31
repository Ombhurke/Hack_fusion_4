import React from 'react'
import { useLocale } from '../../i18n/localeContextState'
import type { OfficerCalendarDaySummary, OfficerCalendarEvent } from '../../types/officer'
import { CalendarEventCard } from './CalendarEventCard'

export interface CalendarMonthViewProps {
  startDate: string
  dailySummaries: OfficerCalendarDaySummary[]
  events: OfficerCalendarEvent[]
  onSelectDay: (dateIso: string) => void
  onSelectEvent: (event: OfficerCalendarEvent) => void
}

const WEEKDAY_KEYS = ['mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun'] as const

export const CalendarMonthView: React.FC<CalendarMonthViewProps> = ({
  startDate,
  dailySummaries,
  events,
  onSelectDay,
  onSelectEvent,
}) => {
  const { t } = useLocale()
  const busiest = Math.max(1, ...dailySummaries.map((day) => day.total_events))
  const today = new Date().toLocaleDateString('en-CA', { timeZone: 'Asia/Kolkata' })

  const eventsByDate = new Map<string, OfficerCalendarEvent[]>()
  for (const ev of events) {
    const list = eventsByDate.get(ev.event_date) ?? []
    list.push(ev)
    eventsByDate.set(ev.event_date, list)
  }

  // Compute Monday-first leading padding cells from startDate (YYYY-MM-DD)
  const firstDateObj = new Date(`${startDate}T00:00:00Z`)
  const jsDay = firstDateObj.getUTCDay() // 0=Sun..6=Sat
  const leadingBlanks = (jsDay + 6) % 7 // 0=Mon..6=Sun
  const monthHeading = Number.isNaN(firstDateObj.getTime())
    ? startDate.slice(0, 7)
    : new Intl.DateTimeFormat('en-IN', {
        month: 'long',
        year: 'numeric',
        timeZone: 'UTC',
      }).format(firstDateObj)

  return (
    <section
      aria-label={t('officerCalendar.views.month')}
      className="ls-panel rounded-2xl border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-3 sm:p-5"
    >
      <h2 className="sr-only">{monthHeading}</h2>

      <div className="hidden grid-cols-7 gap-1.5 pb-2 text-xs font-medium text-[var(--ls-muted)] sm:grid [&>div]:px-2">
        {WEEKDAY_KEYS.map((dayKey) => (
          <div key={dayKey}>{t(`officerCalendar.weekdays.${dayKey}`)}</div>
        ))}
      </div>

      <div className="grid grid-cols-1 gap-1.5 sm:grid-cols-7">
        {Array.from({ length: leadingBlanks }).map((_, idx) => (
          <div
            key={`blank-${idx}`}
            aria-hidden="true"
            className="hidden sm:block"
          />
        ))}

        {dailySummaries.map((day) => {
          const dayEvents = eventsByDate.get(day.date) ?? []
          const dayNum = Number(day.date.split('-')[2])
          return (
            <div
              key={day.date}
              // Busier days are tinted more; quiet days stay small.
              style={{ background: `color-mix(in srgb, #4a8fb3 ${day.total_events ? 8 + Math.round((day.total_events / busiest) * 18) : 0}%, var(--ls-surface))` }}
              className={`flex flex-col rounded-lg p-1.5 ${day.total_events ? 'min-h-24' : 'min-h-14'} ${
                day.date === today ? 'ring-2 ring-inset ring-[var(--ls-brand)]' : 'ring-1 ring-inset ring-[var(--ls-surface-subtle)]'
              }`}
            >
              <div className="flex items-center justify-between gap-1">
                <button
                  type="button"
                  onClick={() => onSelectDay(day.date)}
                  aria-label={`${day.date} (${day.total_events} ${t('officerCalendar.eventsLabel')})`}
                  className={`rounded-md px-1.5 py-0.5 text-sm tabular-nums hover:bg-[var(--ls-hover)] ${
                    day.total_events || day.date === today ? 'font-semibold text-[var(--ls-ink)]' : 'text-[var(--ls-muted)]'
                  }`}
                >
                  {dayNum}
                </button>
                {day.total_events > 0 ? (
                  <span className="px-1 text-xs font-medium tabular-nums text-[var(--ls-ink-secondary)]">
                    {day.total_events}
                  </span>
                ) : null}
              </div>

              {day.critical_high_count > 0 || day.overdue_count > 0 ? (
                <div className="mt-0.5 flex flex-wrap gap-x-2 px-1.5 text-xs font-medium">
                  {day.critical_high_count > 0 ? (
                    <span className="text-[var(--ls-state-warning-fg)]">
                      P1/P2: {day.critical_high_count}
                    </span>
                  ) : null}
                  {day.overdue_count > 0 ? (
                    <span className="text-[var(--ls-state-danger-fg)]">
                      {t('officerCalendar.overdueShort')}: {day.overdue_count}
                    </span>
                  ) : null}
                </div>
              ) : null}

              <div className="mt-1.5 space-y-1">
                {dayEvents.slice(0, 3).map((ev) => (
                  <CalendarEventCard
                    key={ev.event_id}
                    event={ev}
                    compact
                    onSelectEvent={onSelectEvent}
                  />
                ))}
                {dayEvents.length > 3 ? (
                  <button
                    type="button"
                    onClick={() => onSelectDay(day.date)}
                    className="w-full rounded-md px-1.5 py-0.5 text-left text-xs font-semibold text-[var(--ls-brand)] hover:bg-[var(--ls-hover)]"
                  >
                    +{dayEvents.length - 3} {t('officerCalendar.moreEvents')}
                  </button>
                ) : null}
              </div>
            </div>
          )
        })}
      </div>
    </section>
  )
}
