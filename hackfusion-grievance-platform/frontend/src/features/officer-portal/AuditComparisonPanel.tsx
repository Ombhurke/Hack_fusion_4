import React, { useCallback, useEffect, useId, useState } from 'react'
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
import { fetchGrievanceAuditComparison, LokSunoApiError } from '../../services/loksunoApi'
import type { AuditComparisonFilters, AuditComparisonResponse } from '../../types/officer'
import { AuditEventFilters } from './AuditEventFilters'
import { AuditEventList } from './AuditEventList'

const PAGE_SIZE = 20

const INITIAL_FILTERS: AuditComparisonFilters = {
  event_type: '',
  actor_type: '',
  field_name: '',
  date_from: '',
  date_to: '',
  limit: PAGE_SIZE,
  offset: 0,
}

export interface AuditComparisonPanelProps {
  initialRefOrId?: string
}

export const AuditComparisonPanelContent: React.FC<AuditComparisonPanelProps> = ({
  initialRefOrId = '',
}) => {
  const { t } = useLocale()
  const baseId = useId()

  const [authSession, setAuthSession] = useState<CitizenAuthSession | null>(null)
  const [authChecking, setAuthChecking] = useState<boolean>(true)
  const [authCallbackError, setAuthCallbackError] = useState<AuthActionError | null>(null)

  const [refDraft, setRefDraft] = useState<string>(() => {
    if (initialRefOrId) return initialRefOrId
    if (typeof window !== 'undefined') {
      return new URLSearchParams(window.location.search).get('ref') ?? ''
    }
    return ''
  })
  const [activeRef, setActiveRef] = useState<string>(() => {
    if (initialRefOrId) return initialRefOrId
    if (typeof window !== 'undefined') {
      return new URLSearchParams(window.location.search).get('ref') ?? ''
    }
    return ''
  })

  const [filters, setFilters] = useState<AuditComparisonFilters>(INITIAL_FILTERS)
  const [data, setData] = useState<AuditComparisonResponse | null>(null)
  const [isLoading, setIsLoading] = useState<boolean>(false)
  const [accessDenied, setAccessDenied] = useState<boolean>(false)
  const [loadError, setLoadError] = useState<string | null>(null)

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
        setAccessDenied(false)
        setLoadError(null)
      }
    })

    return () => {
      active = false
      unsubscribe()
    }
  }, [])

  const loadAudit = useCallback(async () => {
    if (!activeRef.trim()) return
    setIsLoading(true)
    setLoadError(null)
    setAccessDenied(false)
    try {
      const response = await fetchGrievanceAuditComparison(activeRef.trim(), filters)
      setData(response)
    } catch (err) {
      if (err instanceof LokSunoApiError && err.status === 403) {
        setAccessDenied(true)
        setData(null)
      } else if (err instanceof LokSunoApiError && err.message) {
        setLoadError(err.message)
      } else {
        setLoadError(t('officerAudit.loadError'))
      }
    } finally {
      setIsLoading(false)
    }
  }, [activeRef, filters, t])

  useEffect(() => {
    if (!authSession?.isAuthenticated || !activeRef.trim()) return
    const timer = window.setTimeout(() => {
      void loadAudit()
    }, 0)
    return () => window.clearTimeout(timer)
  }, [authSession?.isAuthenticated, authSession?.userId, activeRef, loadAudit])

  const handleSubmitRef = (e: React.FormEvent) => {
    e.preventDefault()
    setFilters((prev) => ({ ...prev, offset: 0 }))
    setActiveRef(refDraft.trim())
  }

  const handleChangeFilter = <K extends keyof AuditComparisonFilters>(
    key: K,
    value: AuditComparisonFilters[K],
  ) => {
    setFilters((prev) => ({ ...prev, [key]: value, offset: 0 }))
  }

  const handleResetFilters = () => {
    setFilters(INITIAL_FILTERS)
  }

  if (authChecking) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-slate-50 px-4">
        <p role="status" className="text-sm text-slate-600">
          {t('officerAudit.loading')}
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

  const offset = filters.offset ?? 0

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
              <p className="text-xs text-slate-500">{t('officerAudit.portalSubtitle')}</p>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <div
              role="navigation"
              aria-label={t('officerAudit.portalSubtitle')}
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
              <a
                href="/officer/calendar"
                className="rounded px-2.5 py-1 text-xs font-medium text-slate-600 hover:text-slate-900"
              >
                {t('officerCalendar.navTab')}
              </a>
              <span
                aria-current="page"
                className="rounded bg-white px-2.5 py-1 text-xs font-medium text-slate-900 shadow-2xs"
              >
                {t('officerAudit.navTab')}
              </span>
              <a
                href="/officer/corrections"
                className="rounded px-2.5 py-1 text-xs font-medium text-slate-600 hover:text-slate-900"
              >
                {t('corrections.navTab')}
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
              <h1 className="text-lg font-semibold text-slate-900">{t('officerAudit.heading')}</h1>
              <p className="mt-1 text-xs text-slate-600">{t('officerAudit.subheading')}</p>

              <form onSubmit={handleSubmitRef} className="mt-4 flex flex-wrap items-end gap-3">
                <div className="min-w-64 flex-1">
                  <label
                    htmlFor={`${baseId}-ref`}
                    className="block text-xs font-medium text-slate-700"
                  >
                    {t('officerAudit.grievanceRefLabel')}
                  </label>
                  <input
                    id={`${baseId}-ref`}
                    type="text"
                    value={refDraft}
                    onChange={(e) => setRefDraft(e.target.value)}
                    placeholder={t('officerAudit.grievanceRefPlaceholder')}
                    className="mt-1 block w-full rounded-md border border-slate-300 bg-white px-3 py-1.5 text-sm text-slate-900"
                  />
                </div>
                <button
                  type="submit"
                  className="rounded-md bg-slate-900 px-4 py-1.5 text-sm font-medium text-white hover:bg-slate-800 focus:outline-none focus:ring-2 focus:ring-slate-500"
                >
                  {t('officerAudit.inspectButton')}
                </button>
              </form>
            </section>

            {!activeRef.trim() ? (
              <section className="rounded-xl border border-slate-200 bg-white p-8 text-center shadow-xs">
                <p className="text-sm text-slate-600">{t('officerAudit.enterRefPrompt')}</p>
              </section>
            ) : (
              <>
                <AuditEventFilters
                  filters={filters}
                  availableEventTypes={data?.available_event_types ?? []}
                  allowedFields={data?.allowed_fields ?? {}}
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
                      onClick={() => void loadAudit()}
                      className="rounded-md border border-red-300 bg-white px-3 py-1 text-xs font-medium text-red-800 hover:bg-red-100"
                    >
                      {t('officerPerformance.retry')}
                    </button>
                  </section>
                ) : null}

                {isLoading && !data ? (
                  <section className="rounded-xl border border-slate-200 bg-white p-8 text-center">
                    <p role="status" className="text-sm text-slate-600">
                      {t('officerAudit.loading')}
                    </p>
                  </section>
                ) : data ? (
                  data.provider_status === 'unavailable' ? (
                    <section
                      role="status"
                      className="rounded-xl border border-amber-200 bg-amber-50 p-6 shadow-xs"
                    >
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <h2 className="text-sm font-semibold text-amber-950">
                          {t('officerAudit.providerUnavailableHeading')}
                        </h2>
                        <span className="rounded-full border border-amber-300 bg-white px-2.5 py-0.5 text-xs font-medium text-amber-900">
                          {t('officerPerformance.unavailableBadge')}
                        </span>
                      </div>
                      <p className="mt-2 text-xs text-amber-900">
                        {data.unavailable_reason ?? t('officerAudit.providerUnavailableFallback')}
                      </p>
                    </section>
                  ) : data.is_empty ? (
                    <section className="rounded-xl border border-slate-200 bg-white p-8 text-center shadow-xs">
                      <h2 className="text-base font-semibold text-slate-900">
                        {t('officerAudit.emptyHeading')}
                      </h2>
                      <p className="mt-1 text-sm text-slate-600">{t('officerAudit.emptyBody')}</p>
                    </section>
                  ) : (
                    <>
                      <AuditEventList events={data.events} />

                      <div className="flex items-center justify-between rounded-xl border border-slate-200 bg-white px-4 py-3 text-xs text-slate-600">
                        <span>
                          {offset + 1}–{offset + data.events.length} / {data.pagination.total}
                        </span>
                        <div className="flex items-center gap-2">
                          <button
                            type="button"
                            disabled={offset === 0}
                            onClick={() =>
                              setFilters((prev) => ({
                                ...prev,
                                offset: Math.max(0, (prev.offset ?? 0) - PAGE_SIZE),
                              }))
                            }
                            className="rounded border border-slate-300 bg-white px-2.5 py-1 font-medium text-slate-700 disabled:opacity-40"
                          >
                            {t('officerQueue.prevPage')}
                          </button>
                          <button
                            type="button"
                            disabled={!data.pagination.has_more}
                            onClick={() =>
                              setFilters((prev) => ({
                                ...prev,
                                offset: (prev.offset ?? 0) + PAGE_SIZE,
                              }))
                            }
                            className="rounded border border-slate-300 bg-white px-2.5 py-1 font-medium text-slate-700 disabled:opacity-40"
                          >
                            {t('officerQueue.nextPage')}
                          </button>
                        </div>
                      </div>
                    </>
                  )
                ) : null}
              </>
            )}
          </>
        )}
      </main>
    </div>
  )
}

export const AuditComparisonPanel: React.FC<AuditComparisonPanelProps> = (props) => (
  <AccessibilityProvider>
    <LocaleProvider>
      <AuditComparisonPanelContent {...props} />
    </LocaleProvider>
  </AccessibilityProvider>
)

export default AuditComparisonPanel
