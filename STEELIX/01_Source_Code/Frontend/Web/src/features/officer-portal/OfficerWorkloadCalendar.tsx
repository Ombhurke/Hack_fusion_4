import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { ChevronLeft, ChevronRight, SlidersHorizontal } from 'lucide-react'
import { AccessibilityProvider } from '../../accessibility/AccessibilityContext'
import { CitizenLoginPage } from '../public/AuthPages'
import { WorkspaceShell } from '../../components/WorkspaceShell'
import { LocaleProvider } from '../../i18n/LocaleContext'
import { navigateSpa } from '../ai-support/tourEngine'
import { getOfficerNavItems } from './officerNav'
import { OfficerContentSkeleton, OfficerShellSkeleton } from './OfficerSkeleton'
import { useAutoRefresh } from '../../hooks/useAutoRefresh'
import { useLocale } from '../../i18n/localeContextState'
import {
  processAuthCallbackAndRestoreSession,
  signOutAndRedirectToLogin,
  subscribeCitizenAuthState,
  type AuthActionError,
  type CitizenAuthSession,
} from '../../services/authService'
import { fetchOfficerWorkloadCalendar, LokSunoApiError } from '../../services/loksunoApi'
import { useStaffScope } from '../../services/staffScopeContext'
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
import { OfficerSchedulingPanel } from './OfficerSchedulingPanel'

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

function formatCalendarPeriodLabel(
  view: CalendarViewMode,
  anchorIso: string,
  range: { start_date: string; end_date: string },
): string {
  const anchor = new Date(`${anchorIso}T00:00:00Z`)
  if (Number.isNaN(anchor.getTime())) return anchorIso
  if (view === 'month') {
    return new Intl.DateTimeFormat('en-IN', {
      month: 'long',
      year: 'numeric',
      timeZone: 'UTC',
    }).format(new Date(Date.UTC(anchor.getUTCFullYear(), anchor.getUTCMonth(), 1)))
  }
  if (view === 'day') {
    return new Intl.DateTimeFormat('en-IN', {
      weekday: 'short',
      day: 'numeric',
      month: 'long',
      year: 'numeric',
      timeZone: 'UTC',
    }).format(anchor)
  }
  const start = new Date(`${range.start_date}T00:00:00Z`)
  const end = new Date(`${range.end_date}T00:00:00Z`)
  const fmt = new Intl.DateTimeFormat('en-IN', {
    day: 'numeric',
    month: 'short',
    year: 'numeric',
    timeZone: 'UTC',
  })
  return `${fmt.format(start)} – ${fmt.format(end)}`
}

function readCalendarStateFromUrl(): { view: CalendarViewMode; anchorDate: string } {
  const fallbackDate = getTodayIso()
  if (typeof window === 'undefined') return { view: 'month', anchorDate: fallbackDate }
  const params = new URLSearchParams(window.location.search)
  const rawView = params.get('calView')
  const rawDate = params.get('calDate')
  const view: CalendarViewMode =
    rawView === 'week' || rawView === 'day' || rawView === 'month' ? rawView : 'month'
  const anchorDate =
    rawDate && /^\d{4}-\d{2}-\d{2}$/.test(rawDate) ? rawDate : fallbackDate
  return { view, anchorDate }
}

export interface OfficerWorkloadCalendarProps {
  embedded?: boolean
}

export const OfficerWorkloadCalendarContent: React.FC<OfficerWorkloadCalendarProps> = ({
  embedded = false,
}) => {
  const { t } = useLocale()
  const { isAdmin } = useStaffScope()

  const [authSession, setAuthSession] = useState<CitizenAuthSession | null>(null)
  const [authChecking, setAuthChecking] = useState<boolean>(true)
  const [, setAuthCallbackError] = useState<AuthActionError | null>(null)

  const [view, setView] = useState<CalendarViewMode>(() => readCalendarStateFromUrl().view)
  const [anchorDate, setAnchorDate] = useState<string>(() => readCalendarStateFromUrl().anchorDate)
  const selectedEventSectionRef = useRef<HTMLElement | null>(null)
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
  const [filtersOpen, setFiltersOpen] = useState<boolean>(false)
  const [isLoading, setIsLoading] = useState<boolean>(false)
  const [accessDenied, setAccessDenied] = useState<boolean>(false)
  const [loadError, setLoadError] = useState<string | null>(null)

  const windowRange = useMemo(() => computeWindowForView(view, anchorDate), [view, anchorDate])
  const periodLabel = useMemo(
    () => formatCalendarPeriodLabel(view, anchorDate, windowRange),
    [view, anchorDate, windowRange],
  )

  const pushCalendarHistory = useCallback((nextView: CalendarViewMode, nextDate: string) => {
    if (typeof window === 'undefined' || !window.location.pathname.startsWith('/officer')) return
    const url = new URL(window.location.href)
    url.searchParams.set('calView', nextView)
    url.searchParams.set('calDate', nextDate)
    const nextUrl = `${url.pathname}${url.search}${url.hash}`
    if (nextUrl !== `${window.location.pathname}${window.location.search}${window.location.hash}`) {
      window.history.pushState({}, '', nextUrl)
    }
  }, [])

  useEffect(() => {
    if (typeof window === 'undefined') return
    const onPopState = () => {
      const next = readCalendarStateFromUrl()
      setView(next.view)
      setAnchorDate(next.anchorDate)
    }
    window.addEventListener('popstate', onPopState)
    return () => window.removeEventListener('popstate', onPopState)
  }, [])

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

  const loadCalendar = useCallback(async (silent = false) => {
    if (!silent) {
      setIsLoading(true)
      setLoadError(null)
      setAccessDenied(false)
    }
    try {
      const response = await fetchOfficerWorkloadCalendar({
        ...filters,
        view,
        start_date: windowRange.start_date,
        end_date: windowRange.end_date,
      })
      setData(response)
    } catch (err) {
      if (silent) return
      if (err instanceof LokSunoApiError && err.status === 403) {
        setAccessDenied(true)
        setData(null)
      } else if (err instanceof LokSunoApiError && err.message) {
        setLoadError(err.message)
      } else {
        setLoadError(t('officerCalendar.loadError'))
      }
    } finally {
      if (!silent) {
        setIsLoading(false)
      }
    }
  }, [filters, view, windowRange, t])

  useEffect(() => {
    if (!authSession?.isAuthenticated) return
    const timer = window.setTimeout(() => {
      void loadCalendar(false)
    }, 0)
    return () => window.clearTimeout(timer)
  }, [authSession?.isAuthenticated, authSession?.userId, loadCalendar])

  useAutoRefresh(
    () => loadCalendar(true),
    Boolean(authSession?.isAuthenticated && !accessDenied),
    4000,
  )

  const activeFilterCount = [
    filters.priority,
    filters.status,
    filters.assigned_scope && filters.assigned_scope !== 'all' ? filters.assigned_scope : '',
  ].filter(Boolean).length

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

  const updateCalendarView = (nextView: CalendarViewMode, nextDate = anchorDate) => {
    setView(nextView)
    setAnchorDate(nextDate)
    pushCalendarHistory(nextView, nextDate)
  }

  const handleSelectDay = (dateIso: string) => {
    updateCalendarView('day', dateIso)
  }

  const handleSelectEvent = (event: OfficerCalendarEvent) => {
    setSelectedEvent(event)
    if (typeof window !== 'undefined') {
      window.requestAnimationFrame(() => {
        const el = selectedEventSectionRef.current
        if (el && typeof el.scrollIntoView === 'function') {
          el.scrollIntoView({ behavior: 'smooth', block: 'nearest' })
        }
      })
    }
  }

  if (authChecking) {
    return (
      <OfficerShellSkeleton label={t('officerCalendar.loading')} activePath="/officer/calendar" />
    )
  }

  if (!authSession?.isAuthenticated) {
    return (
      <div className="min-h-screen bg-[var(--ls-surface-subtle)]">
        <div className="mx-auto max-w-md px-4 pt-6 text-center text-xs text-[var(--ls-muted)]">
          {t('officerQueue.authNotice')}
        </div>
        <CitizenLoginPage initialMode="officer" />
      </div>
    )
  }

  if (embedded) {
    return (
      <div className="space-y-5">
        {loadError ? (
          <div
            role="alert"
            className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-[var(--ls-state-danger-border)] bg-[var(--ls-state-danger-bg)] p-4 text-xs text-[var(--ls-state-danger-fg)]"
          >
            <span>{loadError}</span>
            <button
              type="button"
              onClick={() => void loadCalendar()}
              className="rounded-md border border-[var(--ls-state-danger-border)] bg-[var(--ls-surface)] px-3 py-1.5 text-xs font-medium text-[var(--ls-state-danger-fg)]"
            >
              {t('common.retry')}
            </button>
          </div>
        ) : null}

        {!accessDenied && (
          <section className="rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface)] p-4 shadow-xs space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div className="flex flex-wrap items-center gap-3">
                <div className="flex items-center gap-2" role="group" aria-label={t('officerCalendar.heading')}>
                  {(['month', 'week', 'day'] as CalendarViewMode[]).map((mode) => (
                    <button
                      key={mode}
                      type="button"
                      aria-pressed={view === mode}
                      onClick={() => updateCalendarView(mode)}
                      className={`rounded-md px-3 py-1.5 text-xs font-semibold transition-colors ${
                        view === mode
                          ? 'bg-[var(--ls-brand)] text-[var(--ls-on-brand)]'
                          : 'border border-[var(--ls-border)] bg-[var(--ls-surface)] text-[var(--ls-ink)] hover:bg-[var(--ls-surface-subtle)]'
                      }`}
                    >
                      {t(`officerCalendar.views.${mode}`)}
                    </button>
                  ))}
                </div>
                <span className="text-sm font-semibold text-[var(--ls-ink)]">{periodLabel}</span>
              </div>
              <div className="flex items-center gap-2">
                {view !== 'month' ? (
                  <button
                    type="button"
                    onClick={() => updateCalendarView('month', anchorDate)}
                    className="rounded-md border border-[var(--ls-border)] bg-[var(--ls-surface)] px-3 py-1.5 text-xs font-medium text-[var(--ls-ink)] hover:bg-[var(--ls-surface-subtle)]"
                  >
                    &larr; Month
                  </button>
                ) : null}
                <button
                  type="button"
                  onClick={() => updateCalendarView(view, shiftAnchor(view, anchorDate, -1))}
                  className="rounded-md border border-[var(--ls-border)] bg-[var(--ls-surface)] px-3 py-1.5 text-xs font-medium text-[var(--ls-ink)] hover:bg-[var(--ls-surface-subtle)]"
                >
                  {t('officerCalendar.prevPeriod')}
                </button>
                <button
                  type="button"
                  onClick={() => updateCalendarView(view, getTodayIso())}
                  className="rounded-md border border-[var(--ls-border)] bg-[var(--ls-surface)] px-3 py-1.5 text-xs font-medium text-[var(--ls-ink)] hover:bg-[var(--ls-surface-subtle)]"
                >
                  {t('officerCalendar.today')}
                </button>
                <button
                  type="button"
                  onClick={() => updateCalendarView(view, shiftAnchor(view, anchorDate, 1))}
                  className="rounded-md border border-[var(--ls-border)] bg-[var(--ls-surface)] px-3 py-1.5 text-xs font-medium text-[var(--ls-ink)] hover:bg-[var(--ls-surface-subtle)]"
                >
                  {t('officerCalendar.nextPeriod')}
                </button>
              </div>
            </div>
            <CalendarFilters
              filters={filters}
              filterOptions={data?.filter_options}
              onChangeFilter={handleChangeFilter}
              onReset={handleResetFilters}
            />
          </section>
        )}

        {isLoading ? (
          <div className="p-4 text-xs text-[var(--ls-muted)]">{t('officerCalendar.loading')}</div>
        ) : data && !accessDenied ? (
          <>
            {view === 'month' ? (
              <CalendarMonthView
                startDate={data.start_date}
                dailySummaries={data.daily_summaries}
                events={data.events}
                onSelectDay={handleSelectDay}
                onSelectEvent={handleSelectEvent}
              />
            ) : view === 'week' ? (
              <CalendarWeekView
                dailySummaries={data.daily_summaries}
                events={data.events}
                onSelectDay={handleSelectDay}
                onSelectEvent={handleSelectEvent}
              />
            ) : (
              <CalendarDayView
                selectedDate={anchorDate}
                events={data.events}
                onSelectEvent={handleSelectEvent}
              />
            )}
            {selectedEvent ? (
              <section
                ref={selectedEventSectionRef}
                className="rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface)] p-5 shadow-xs"
              >
                <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
                  <h2 className="text-sm font-semibold text-[var(--ls-ink)]">
                    {t('officerCalendar.selectedEventHeading')}
                  </h2>
                  <div className="flex items-center gap-2">
                    <button
                      type="button"
                      onClick={() =>
                        navigateSpa(
                          `/officer/grievances/${encodeURIComponent(selectedEvent.tracking_ref)}`,
                        )
                      }
                      className="rounded-md bg-[var(--ls-brand)] px-2.5 py-1 text-xs font-medium text-[var(--ls-on-brand)] hover:bg-[var(--ls-brand-hover)]"
                    >
                      Open Case
                    </button>
                    <button
                      type="button"
                      onClick={() => setSelectedEvent(null)}
                      className="rounded-md border border-[var(--ls-border)] bg-[var(--ls-surface)] px-2.5 py-1 text-xs font-medium text-[var(--ls-ink)]"
                    >
                      {t('officerQueue.closePreview')}
                    </button>
                  </div>
                </div>
                <CalendarEventCard event={selectedEvent} />
              </section>
            ) : null}
          </>
        ) : null}
      </div>
    )
  }

  return (
    <WorkspaceShell
      workspaceLabel="OFFICER WORKSPACE"
      title={t('officerCalendar.navTab')}
      subtitle="Live SLA deadlines and scheduled field visits."
      navItems={getOfficerNavItems('/officer/calendar', { isAdmin })}
      userLabel={authSession.email}
      onSignOut={() => void signOutAndRedirectToLogin()}
      helpHref="/help"
    >
      <div className="space-y-4">
        {accessDenied ? (
          <section
            role="alert"
            className="rounded-lg border border-[var(--ls-state-danger-border)] bg-[var(--ls-state-danger-bg)] p-6 shadow-xs"
          >
            <h1 className="text-base font-semibold text-[var(--ls-state-danger-fg)]">
              {t('officerQueue.accessDeniedHeading')}
            </h1>
            <p className="mt-1.5 text-sm text-[var(--ls-state-danger-fg)]">{t('officerQueue.accessDeniedBody')}</p>
          </section>
        ) : (
          <>
            <section className="rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface)] px-4 py-3 shadow-xs">
              <div className="flex flex-wrap items-center justify-between gap-3">
                <div className="flex flex-wrap items-center gap-3">
                  <span
                    role="status"
                    aria-live="polite"
                    className="text-sm font-semibold tabular-nums text-[var(--ls-ink)]"
                  >
                    {periodLabel}
                  </span>
                  <span className="inline-flex items-center gap-1.5 rounded-full border border-[var(--ls-state-success-border)] bg-[var(--ls-state-success-bg)] px-2 py-0.5 text-[11px] font-medium text-[var(--ls-state-success-fg)]">
                    <span className="h-1.5 w-1.5 rounded-full bg-[var(--ls-state-success-icon)]" />
                    Live
                  </span>
                </div>

                {/* View Switcher, Date Navigation & Filters Toggle */}
                <div className="flex flex-wrap items-center gap-2">
                  <button
                    type="button"
                    aria-expanded={filtersOpen}
                    onClick={() => setFiltersOpen((prev) => !prev)}
                    className="inline-flex items-center gap-1.5 rounded-md border border-[var(--ls-border)] bg-[var(--ls-surface)] px-2.5 py-1 text-xs font-medium text-[var(--ls-ink)] hover:bg-[var(--ls-surface-subtle)]"
                  >
                    <SlidersHorizontal className="h-3.5 w-3.5 shrink-0 text-[var(--ls-muted)]" strokeWidth={1.75} aria-hidden="true" />
                    {filtersOpen ? 'Hide filters' : 'Filters'}
                    {activeFilterCount > 0 ? ` (${activeFilterCount})` : ''}
                  </button>

                  <div
                    role="group"
                    aria-label={t('officerCalendar.viewSwitcherLabel')}
                    className="inline-flex rounded-md border border-[var(--ls-border)] bg-[var(--ls-surface-subtle)] p-0.5"
                  >
                    {(['month', 'week', 'day'] as CalendarViewMode[]).map((mode) => (
                      <button
                        key={mode}
                        type="button"
                        aria-pressed={view === mode}
                        onClick={() => updateCalendarView(mode)}
                        className={`rounded px-2.5 py-1 text-xs font-medium focus:outline-none focus:ring-2 focus:ring-[var(--ls-focus-ring)] ${
                          view === mode
                            ? 'bg-[var(--ls-surface)] text-[var(--ls-ink)] shadow-2xs'
                            : 'text-[var(--ls-muted)] hover:text-[var(--ls-ink)]'
                        }`}
                      >
                        {t(`officerCalendar.views.${mode}`)}
                      </button>
                    ))}
                  </div>

                  <div className="inline-flex items-center gap-1">
                    {view !== 'month' ? (
                      <button
                        type="button"
                        onClick={() => updateCalendarView('month', anchorDate)}
                        className="inline-flex items-center gap-1 rounded-md border border-[var(--ls-border)] bg-[var(--ls-surface)] px-2.5 py-1 text-xs font-medium text-[var(--ls-ink)] hover:bg-[var(--ls-surface-subtle)] focus:outline-none focus:ring-2 focus:ring-[var(--ls-focus-ring)]"
                      >
                        <ChevronLeft className="h-3.5 w-3.5 shrink-0" strokeWidth={1.75} aria-hidden="true" />
                        Month
                      </button>
                    ) : null}
                    <button
                      type="button"
                      onClick={() => updateCalendarView(view, shiftAnchor(view, anchorDate, -1))}
                      className="inline-flex items-center gap-1 rounded-md border border-[var(--ls-border)] bg-[var(--ls-surface)] px-2.5 py-1 text-xs font-medium text-[var(--ls-ink)] hover:bg-[var(--ls-surface-subtle)] focus:outline-none focus:ring-2 focus:ring-[var(--ls-focus-ring)]"
                    >
                      <ChevronLeft className="h-3.5 w-3.5 shrink-0" strokeWidth={1.75} aria-hidden="true" />
                      {t('officerCalendar.prevPeriod')}
                    </button>
                    <button
                      type="button"
                      onClick={() => updateCalendarView(view, getTodayIso())}
                      className="rounded-md border border-[var(--ls-border)] bg-[var(--ls-surface)] px-2.5 py-1 text-xs font-medium text-[var(--ls-ink)] hover:bg-[var(--ls-surface-subtle)] focus:outline-none focus:ring-2 focus:ring-[var(--ls-focus-ring)]"
                    >
                      {t('officerCalendar.today')}
                    </button>
                    <button
                      type="button"
                      onClick={() => updateCalendarView(view, shiftAnchor(view, anchorDate, 1))}
                      className="inline-flex items-center gap-1 rounded-md border border-[var(--ls-border)] bg-[var(--ls-surface)] px-2.5 py-1 text-xs font-medium text-[var(--ls-ink)] hover:bg-[var(--ls-surface-subtle)] focus:outline-none focus:ring-2 focus:ring-[var(--ls-focus-ring)]"
                    >
                      {t('officerCalendar.nextPeriod')}
                      <ChevronRight className="h-3.5 w-3.5 shrink-0" strokeWidth={1.75} aria-hidden="true" />
                    </button>
                  </div>
                </div>
              </div>

              {data && data.summary.missing_sla_count > 0 && data.data_availability.sla_unavailable_reason ? (
                <div className="mt-2.5 rounded-lg border border-[var(--ls-state-warning-border)] bg-[var(--ls-state-warning-bg)] px-3 py-2 text-xs text-[var(--ls-state-warning-fg)]">
                  {data.data_availability.sla_unavailable_reason}
                </div>
              ) : null}
            </section>

            {filtersOpen ? (
              <CalendarFilters
                filters={filters}
                filterOptions={data?.filter_options}
                onChangeFilter={handleChangeFilter}
                onReset={handleResetFilters}
              />
            ) : null}

            {loadError ? (
              <section
                role="alert"
                className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-[var(--ls-state-danger-border)] bg-[var(--ls-state-danger-bg)] p-4 text-sm text-[var(--ls-state-danger-fg)]"
              >
                <span>{loadError}</span>
                <button
                  type="button"
                  onClick={() => void loadCalendar()}
                  className="rounded-md border border-[var(--ls-state-danger-border)] bg-[var(--ls-surface)] px-3 py-1 text-xs font-medium text-[var(--ls-state-danger-fg)] hover:bg-[var(--ls-state-danger-bg)]"
                >
                  {t('officerPerformance.retry')}
                </button>
              </section>
            ) : null}

            {isLoading && !data ? (
              <OfficerContentSkeleton label={t('officerCalendar.loading')} />
            ) : data ? (
              <>
                {/* Workload Summary Indicators */}
                <section aria-label={t('officerCalendar.summaryHeading')}>
                  <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-6">
                    <div className="rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface)] px-3.5 py-2.5 shadow-xs">
                      <p className="text-[11px] text-[var(--ls-muted)]">
                        {t('officerCalendar.summary.assigned')}
                      </p>
                      <p className="mt-0.5 text-xl font-semibold tabular-nums text-[var(--ls-ink)]">
                        {data.summary.assigned_count}
                      </p>
                    </div>
                    <div className="rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface)] px-3.5 py-2.5 shadow-xs">
                      <p className="text-[11px] text-[var(--ls-muted)]">
                        {t('officerCalendar.summary.unassigned')}
                      </p>
                      <p className="mt-0.5 text-xl font-semibold tabular-nums text-[var(--ls-state-warning-fg)]">
                        {data.summary.unassigned_count}
                      </p>
                    </div>
                    <div className="rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface)] px-3.5 py-2.5 shadow-xs">
                      <p className="text-[11px] text-[var(--ls-muted)]">
                        {t('officerCalendar.summary.criticalHigh')}
                      </p>
                      <p className="mt-0.5 text-xl font-semibold tabular-nums text-[var(--ls-ink)]">
                        {data.summary.critical_high_count}
                      </p>
                    </div>
                    <div className="rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface)] px-3.5 py-2.5 shadow-xs">
                      <p className="text-[11px] text-[var(--ls-muted)]">
                        {t('officerCalendar.summary.upcomingDeadlines')}
                      </p>
                      <p className="mt-0.5 text-xl font-semibold tabular-nums text-[var(--ls-ink)]">
                        {data.summary.upcoming_verified_deadlines}
                      </p>
                    </div>
                    <div className="rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface)] px-3.5 py-2.5 shadow-xs">
                      <p className="text-[11px] text-[var(--ls-muted)]">
                        {t('officerCalendar.summary.overdueDeadlines')}
                      </p>
                      <p className="mt-0.5 text-xl font-semibold tabular-nums text-[var(--ls-state-danger-fg)]">
                        {data.summary.overdue_verified_deadlines}
                      </p>
                    </div>
                    <div className="rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface)] px-3.5 py-2.5 shadow-xs">
                      <p className="text-[11px] text-[var(--ls-muted)]">
                        {t('officerCalendar.summary.missingSla')}
                      </p>
                      <p className="mt-0.5 text-xl font-semibold tabular-nums text-[var(--ls-ink)]">
                        {data.summary.missing_sla_count}
                      </p>
                    </div>
                  </div>
                </section>

                {data.is_empty ? (
                  <section className="rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface)] p-8 text-center shadow-xs">
                    <h2 className="text-base font-semibold text-[var(--ls-ink)]">
                      {t('officerCalendar.emptyHeading')}
                    </h2>
                    <p className="mt-1 text-sm text-[var(--ls-muted)]">{t('officerCalendar.emptyBody')}</p>
                  </section>
                ) : null}

                {view === 'month' ? (
                  <CalendarMonthView
                    startDate={data.start_date}
                    dailySummaries={data.daily_summaries}
                    events={data.events}
                    onSelectDay={handleSelectDay}
                    onSelectEvent={handleSelectEvent}
                  />
                ) : view === 'week' ? (
                  <CalendarWeekView
                    dailySummaries={data.daily_summaries}
                    events={data.events}
                    onSelectDay={handleSelectDay}
                    onSelectEvent={handleSelectEvent}
                  />
                ) : (
                  <CalendarDayView
                    selectedDate={anchorDate}
                    events={data.events}
                    onSelectEvent={handleSelectEvent}
                  />
                )}

                {selectedEvent ? (
                  <section
                    ref={selectedEventSectionRef}
                    aria-label={t('officerCalendar.selectedEventHeading')}
                    className="rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface)] p-5 shadow-xs"
                  >
                    <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
                      <h2 className="text-sm font-semibold text-[var(--ls-ink)]">
                        {t('officerCalendar.selectedEventHeading')}
                      </h2>
                      <div className="flex items-center gap-2">
                        <button
                          type="button"
                          onClick={() =>
                            navigateSpa(
                              `/officer/grievances/${encodeURIComponent(selectedEvent.tracking_ref)}`,
                            )
                          }
                          className="rounded-md bg-[var(--ls-brand)] px-2.5 py-1 text-xs font-medium text-[var(--ls-on-brand)] hover:bg-[var(--ls-brand-hover)]"
                        >
                          Open Case
                        </button>
                        <button
                          type="button"
                          onClick={() => setSelectedEvent(null)}
                          className="rounded-md border border-[var(--ls-border)] bg-[var(--ls-surface)] px-2.5 py-1 text-xs font-medium text-[var(--ls-ink)] hover:bg-[var(--ls-surface-subtle)]"
                        >
                          {t('officerQueue.closePreview')}
                        </button>
                      </div>
                    </div>
                    <CalendarEventCard event={selectedEvent} />
                  </section>
                ) : null}

                <OfficerSchedulingPanel
                  departmentId={filters.department_id || undefined}
                  onScheduleChanged={() => void loadCalendar()}
                />
              </>
            ) : null}
          </>
        )}
      </div>
    </WorkspaceShell>
  )
}

export const OfficerWorkloadCalendar: React.FC<OfficerWorkloadCalendarProps> = ({
  embedded = false,
}) => (
  <AccessibilityProvider>
    <LocaleProvider>
      <OfficerWorkloadCalendarContent embedded={embedded} />
    </LocaleProvider>
  </AccessibilityProvider>
)

export default OfficerWorkloadCalendar
