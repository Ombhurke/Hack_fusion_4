import React, { useCallback, useEffect, useMemo, useState } from 'react'
import { AccessibilityProvider } from '../../accessibility/AccessibilityContext'
import { AccessibilityDialog } from '../../components/AccessibilityDialog'
import { CitizenAuthPanel } from '../../components/CitizenAuthPanel'
import { LanguageSelector } from '../../components/LanguageSelector'
import { LocaleProvider } from '../../i18n/LocaleContext'
import { useLocale } from '../../i18n/localeContextState'
import {
  processAuthCallbackAndRestoreSession,
  signOutCitizenSession,
  subscribeCitizenAuthState,
  type AuthActionError,
  type CitizenAuthSession,
} from '../../services/authService'
import { fetchOfficerWorkloadCalendar, LokSunoApiError } from '../../services/loksunoApi'
import type {
  CalendarViewMode,
  OfficerCalendarEvent,
  OfficerWorkloadCalendarFilters,
  OfficerWorkloadCalendarResponse,
} from '../../types/officer'
import { CalendarDayView } from './CalendarDayView'
import { CalendarEventCard } from './CalendarEventCard'
import { CalendarFilters } from './CalendarFilters'
import { CalendarMonthView } from './CalendarMonthView'
import { CalendarWeekView } from './CalendarWeekView'

function toIsoDateUTC(d: Date): string {
  return d.toISOString().slice(0, 10)
}

function getTodayIso(): string {
  const now = new Date()
  // Asia/Kolkata (+05:30)
  const ist = new Date(now.getTime() + 330 * 60_000)
  return toIsoDateUTC(ist)
}

function computeWindowForView(
  view: CalendarViewMode,
  anchorIso: string,
): { start_date: string; end_date: string } {
  const anchor = new Date(`${anchorIso}T00:00:00Z`)
  if (view === 'day') {
    return { start_date: anchorIso, end_date: anchorIso }
  }
  if (view === 'week') {
    const jsDay = anchor.getUTCDay()
    const mondayOffset = (jsDay + 6) % 7
    const start = new Date(anchor)
    start.setUTCDate(anchor.getUTCDate() - mondayOffset)
    const end = new Date(start)
    end.setUTCDate(start.getUTCDate() + 6)
    return { start_date: toIsoDateUTC(start), end_date: toIsoDateUTC(end) }
  }
  const year = anchor.getUTCFullYear()
  const month = anchor.getUTCMonth()
  const start = new Date(Date.UTC(year, month, 1))
  const end = new Date(Date.UTC(year, month + 1, 0))
  return { start_date: toIsoDateUTC(start), end_date: toIsoDateUTC(end) }
}

function shiftAnchor(view: CalendarViewMode, anchorIso: string, delta: -1 | 1): string {
  const d = new Date(`${anchorIso}T00:00:00Z`)
  if (view === 'day') {
    d.setUTCDate(d.getUTCDate() + delta)
  } else if (view === 'week') {
    d.setUTCDate(d.getUTCDate() + delta * 7)
  } else {
    d.setUTCDate(1)
    d.setUTCMonth(d.getUTCMonth() + delta)
  }
  return toIsoDateUTC(d)
}

export const OfficerWorkloadCalendarContent: React.FC = () => {
  const { t } = useLocale()

  const [authSession, setAuthSession] = useState<CitizenAuthSession | null>(null)
  const [authChecking, setAuthChecking] = useState<boolean>(true)
  const [authCallbackError, setAuthCallbackError] = useState<AuthActionError | null>(null)

  const [view, setView] = useState<CalendarViewMode>('month')
  const [anchorDate, setAnchorDate] = useState<string>(() => getTodayIso())
  const [filters, setFilters] = useState<OfficerWorkloadCalendarFilters>({
    department_id: '',
    officer_key: '',
    priority: '',
    status: '',
    jurisdiction_id: '',
    assigned_scope: 'all',
  })

  const [data, setData] = useState<OfficerWorkloadCalendarResponse | null>(null)
  const [selectedEvent, setSelectedEvent] = useState<OfficerCalendarEvent | null>(null)
  const [isLoading, setIsLoading] = useState<boolean>(false)
  const [accessDenied, setAccessDenied] = useState<boolean>(false)
  const [loadError, setLoadError] = useState<string | null>(null)

  const windowRange = useMemo(() => computeWindowForView(view, anchorDate), [view, anchorDate])

  useEffect(() => {
    let active = true
    void processAuthCallbackAndRestoreSession().then((res) => {
      if (!active) return
      setAuthSession(res.session)
      if (res.callbackOutcome === 'error' && res.error) {
        setAuthCallbackError(res.error)
      }
      setAuthChecking(false)
    })

    const unsubscribe = subscribeCitizenAuthState((nextSession) => {
      if (!active) return
      setAuthSession(nextSession)
      if (!nextSession) {
        setData(null)
        setSelectedEvent(null)
        setAccessDenied(false)
        setLoadError(null)
      }
    })

    return () => {
      active = false
      unsubscribe()
    }
  }, [])

  const loadCalendar = useCallback(async () => {
    setIsLoading(true)
    setLoadError(null)
    setAccessDenied(false)
    try {
      const response = await fetchOfficerWorkloadCalendar({
        ...filters,
        view,
        start_date: windowRange.start_date,
        end_date: windowRange.end_date,
      })
      setData(response)
    } catch (err) {
      if (err instanceof LokSunoApiError && err.status === 403) {
        setAccessDenied(true)
        setData(null)
      } else if (err instanceof LokSunoApiError && err.message) {
        setLoadError(err.message)
      } else {
        setLoadError(t('officerCalendar.loadError'))
      }
    } finally {
      setIsLoading(false)
    }
  }, [filters, view, windowRange, t])

  useEffect(() => {
    if (!authSession?.isAuthenticated) return
    const timer = window.setTimeout(() => {
      void loadCalendar()
    }, 0)
    return () => window.clearTimeout(timer)
  }, [authSession?.isAuthenticated, authSession?.userId, loadCalendar])

  const handleChangeFilter = <K extends keyof OfficerWorkloadCalendarFilters>(
    key: K,
    value: OfficerWorkloadCalendarFilters[K],
  ) => {
    setFilters((prev) => ({ ...prev, [key]: value }))
  }

  const handleResetFilters = () => {
    setFilters({
      department_id: '',
      officer_key: '',
      priority: '',
      status: '',
      jurisdiction_id: '',
      assigned_scope: 'all',
    })
  }

  const handleSelectDay = (dateIso: string) => {
    setAnchorDate(dateIso)
    setView('day')
  }

  if (authChecking) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-slate-50 px-4">
        <p role="status" className="text-sm text-slate-600">
          {t('officerCalendar.loading')}
        </p>
      </div>
    )
  }

  if (!authSession?.isAuthenticated) {
    return (
      <div className="min-h-screen bg-slate-50">
        <div className="mx-auto max-w-md px-4 pt-6 text-center text-xs text-slate-600">
          {t('officerQueue.authNotice')}
        </div>
        <CitizenAuthPanel
          isVerifyingCallback={false}
          callbackError={authCallbackError}
          onClearAuthFeedback={() => setAuthCallbackError(null)}
        />
      </div>
    )
  }

  return (
    <div className="min-h-screen bg-slate-50 text-slate-900">
      <header className="border-b border-slate-200 bg-white">
        <div className="mx-auto flex max-w-6xl flex-wrap items-center justify-between gap-4 px-4 py-4 sm:px-6">
          <div className="flex items-center gap-3">
            <span className="inline-flex h-8 w-8 items-center justify-center rounded-md bg-slate-900 text-xs font-semibold text-white">
              LS
            </span>
            <div>
              <p className="text-sm font-semibold text-slate-900">{t('brand.name')}</p>
              <p className="text-xs text-slate-500">{t('officerCalendar.portalSubtitle')}</p>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <div
              role="navigation"
              aria-label={t('officerCalendar.portalSubtitle')}
              className="flex items-center rounded-md border border-slate-200 bg-slate-100 p-0.5"
            >
              <a
                href="/officer"
                className="rounded px-2.5 py-1 text-xs font-medium text-slate-600 hover:text-slate-900"
              >
                {t('officerPriority.workQueueTab')}
              </a>
              <a
                href="/officer/priority"
                className="rounded px-2.5 py-1 text-xs font-medium text-slate-600 hover:text-slate-900"
              >
                {t('officerPriority.priorityQueueTab')}
              </a>
              <a
                href="/officer/workload"
                className="rounded px-2.5 py-1 text-xs font-medium text-slate-600 hover:text-slate-900"
              >
                {t('officerWorkload.navTab')}
              </a>
              <a
                href="/officer/performance"
                className="rounded px-2.5 py-1 text-xs font-medium text-slate-600 hover:text-slate-900"
              >
                {t('officerPerformance.navTab')}
              </a>
              <span
                aria-current="page"
                className="rounded bg-white px-2.5 py-1 text-xs font-medium text-slate-900 shadow-2xs"
              >
                {t('officerCalendar.navTab')}
              </span>
              <a
                href="/officer/audit"
                className="rounded px-2.5 py-1 text-xs font-medium text-slate-600 hover:text-slate-900"
              >
                {t('officerAudit.navTab')}
              </a>
            </div>
            <LanguageSelector compact />
            <AccessibilityDialog />
            <button
              type="button"
              onClick={() => void signOutCitizenSession()}
              className="rounded-md border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
            >
              {t('nav.signOut')}
            </button>
          </div>
        </div>
      </header>

      <main className="mx-auto max-w-6xl space-y-6 px-4 py-6 sm:px-6">
        {accessDenied ? (
          <section
            role="alert"
            className="rounded-xl border border-red-200 bg-red-50 p-6 shadow-xs"
          >
            <h1 className="text-base font-semibold text-red-900">
              {t('officerQueue.accessDeniedHeading')}
            </h1>
            <p className="mt-1.5 text-sm text-red-800">{t('officerQueue.accessDeniedBody')}</p>
          </section>
        ) : (
          <>
            <section className="rounded-xl border border-slate-200 bg-white p-6 shadow-xs">
              <div className="flex flex-wrap items-start justify-between gap-4">
                <div>
                  <h1 className="text-lg font-semibold text-slate-900">
                    {t('officerCalendar.heading')}
                  </h1>
                  <p className="mt-1 text-xs text-slate-600">{t('officerCalendar.subheading')}</p>
                </div>

                {/* View Switcher & Date Navigation */}
                <div className="flex flex-wrap items-center gap-2">
                  <div
                    role="group"
                    aria-label={t('officerCalendar.viewSwitcherLabel')}
                    className="inline-flex rounded-md border border-slate-200 bg-slate-100 p-0.5"
                  >
                    {(['month', 'week', 'day'] as CalendarViewMode[]).map((mode) => (
                      <button
                        key={mode}
                        type="button"
                        aria-pressed={view === mode}
                        onClick={() => setView(mode)}
                        className={`rounded px-2.5 py-1 text-xs font-medium focus:outline-none focus:ring-2 focus:ring-slate-500 ${
                          view === mode
                            ? 'bg-white text-slate-900 shadow-2xs'
                            : 'text-slate-600 hover:text-slate-900'
                        }`}
                      >
                        {t(`officerCalendar.views.${mode}`)}
                      </button>
                    ))}
                  </div>

                  <div className="inline-flex items-center gap-1">
                    <button
                      type="button"
                      onClick={() => setAnchorDate((prev) => shiftAnchor(view, prev, -1))}
                      className="rounded-md border border-slate-300 bg-white px-2.5 py-1 text-xs font-medium text-slate-700 hover:bg-slate-50 focus:outline-none focus:ring-2 focus:ring-slate-500"
                    >
                      {t('officerCalendar.prevPeriod')}
                    </button>
                    <button
                      type="button"
                      onClick={() => setAnchorDate(getTodayIso())}
                      className="rounded-md border border-slate-300 bg-white px-2.5 py-1 text-xs font-medium text-slate-700 hover:bg-slate-50 focus:outline-none focus:ring-2 focus:ring-slate-500"
                    >
                      {t('officerCalendar.today')}
                    </button>
                    <button
                      type="button"
                      onClick={() => setAnchorDate((prev) => shiftAnchor(view, prev, 1))}
                      className="rounded-md border border-slate-300 bg-white px-2.5 py-1 text-xs font-medium text-slate-700 hover:bg-slate-50 focus:outline-none focus:ring-2 focus:ring-slate-500"
                    >
                      {t('officerCalendar.nextPeriod')}
                    </button>
                  </div>
                </div>
              </div>

              <p
                role="status"
                aria-live="polite"
                className="mt-3 text-xs font-medium tabular-nums text-slate-700"
              >
                {t('officerCalendar.activeWindowLabel')}: {windowRange.start_date} –{' '}
                {windowRange.end_date} ({data?.data_availability.timezone ?? 'Asia/Kolkata'})
              </p>

              <div className="mt-3 rounded-lg border border-amber-200 bg-amber-50 px-4 py-2.5 text-xs text-amber-950">
                {data?.data_availability.sla_unavailable_reason ??
                  t('officerCalendar.slaUnavailableNotice')}
              </div>
            </section>

            <CalendarFilters
              filters={filters}
              filterOptions={data?.filter_options}
              officerOptions={data?.officer_filter_options}
              onChangeFilter={handleChangeFilter}
              onReset={handleResetFilters}
            />

            {loadError ? (
              <section
                role="alert"
                className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-red-200 bg-red-50 p-4 text-sm text-red-800"
              >
                <span>{loadError}</span>
                <button
                  type="button"
                  onClick={() => void loadCalendar()}
                  className="rounded-md border border-red-300 bg-white px-3 py-1 text-xs font-medium text-red-800 hover:bg-red-100"
                >
                  {t('officerPerformance.retry')}
                </button>
              </section>
            ) : null}

            {isLoading && !data ? (
              <section className="rounded-xl border border-slate-200 bg-white p-8 text-center">
                <p role="status" className="text-sm text-slate-600">
                  {t('officerCalendar.loading')}
                </p>
              </section>
            ) : data ? (
              <>
                {/* Workload Summary Indicators */}
                <section aria-label={t('officerCalendar.summaryHeading')}>
                  <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-6">
                    <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-xs">
                      <p className="text-xs text-slate-600">
                        {t('officerCalendar.summary.assigned')}
                      </p>
                      <p className="mt-1 text-xl font-semibold tabular-nums text-slate-900">
                        {data.summary.assigned_count}
                      </p>
                    </div>
                    <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-xs">
                      <p className="text-xs text-slate-600">
                        {t('officerCalendar.summary.unassigned')}
                      </p>
                      <p className="mt-1 text-xl font-semibold tabular-nums text-amber-700">
                        {data.summary.unassigned_count}
                      </p>
                    </div>
                    <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-xs">
                      <p className="text-xs text-slate-600">
                        {t('officerCalendar.summary.criticalHigh')}
                      </p>
                      <p className="mt-1 text-xl font-semibold tabular-nums text-slate-900">
                        {data.summary.critical_high_count}
                      </p>
                    </div>
                    <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-xs">
                      <p className="text-xs text-slate-600">
                        {t('officerCalendar.summary.upcomingDeadlines')}
                      </p>
                      <p className="mt-1 text-xl font-semibold tabular-nums text-emerald-700">
                        {data.summary.upcoming_verified_deadlines}
                      </p>
                    </div>
                    <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-xs">
                      <p className="text-xs text-slate-600">
                        {t('officerCalendar.summary.overdueDeadlines')}
                      </p>
                      <p className="mt-1 text-xl font-semibold tabular-nums text-red-700">
                        {data.summary.overdue_verified_deadlines}
                      </p>
                    </div>
                    <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-xs">
                      <p className="text-xs text-slate-600">
                        {t('officerCalendar.summary.missingSla')}
                      </p>
                      <p className="mt-1 text-xl font-semibold tabular-nums text-slate-700">
                        {data.summary.missing_sla_count}
                      </p>
                    </div>
                  </div>
                </section>

                {data.is_empty ? (
                  <section className="rounded-xl border border-slate-200 bg-white p-8 text-center shadow-xs">
                    <h2 className="text-base font-semibold text-slate-900">
                      {t('officerCalendar.emptyHeading')}
                    </h2>
                    <p className="mt-1 text-sm text-slate-600">{t('officerCalendar.emptyBody')}</p>
                  </section>
                ) : null}

                {view === 'month' ? (
                  <CalendarMonthView
                    startDate={data.start_date}
                    dailySummaries={data.daily_summaries}
                    events={data.events}
                    onSelectDay={handleSelectDay}
                    onSelectEvent={setSelectedEvent}
                  />
                ) : view === 'week' ? (
                  <CalendarWeekView
                    dailySummaries={data.daily_summaries}
                    events={data.events}
                    onSelectDay={handleSelectDay}
                    onSelectEvent={setSelectedEvent}
                  />
                ) : (
                  <CalendarDayView
                    selectedDate={anchorDate}
                    events={data.events}
                    onSelectEvent={setSelectedEvent}
                  />
                )}

                {selectedEvent ? (
                  <section
                    aria-label={t('officerCalendar.selectedEventHeading')}
                    className="rounded-xl border border-slate-300 bg-white p-5 shadow-xs"
                  >
                    <div className="mb-3 flex items-center justify-between">
                      <h2 className="text-sm font-semibold text-slate-900">
                        {t('officerCalendar.selectedEventHeading')}
                      </h2>
                      <button
                        type="button"
                        onClick={() => setSelectedEvent(null)}
                        className="rounded-md border border-slate-300 bg-white px-2.5 py-1 text-xs font-medium text-slate-700 hover:bg-slate-50"
                      >
                        {t('officerQueue.closePreview')}
                      </button>
                    </div>
                    <CalendarEventCard event={selectedEvent} />
                  </section>
                ) : null}
              </>
            ) : null}
          </>
        )}
      </main>
    </div>
  )
}

export const OfficerWorkloadCalendar: React.FC = () => (
  <AccessibilityProvider>
    <LocaleProvider>
      <OfficerWorkloadCalendarContent />
    </LocaleProvider>
  </AccessibilityProvider>
)

export default OfficerWorkloadCalendar
