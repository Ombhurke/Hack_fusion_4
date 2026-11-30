import React, { useCallback, useEffect, useState } from 'react'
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
import {
  decideOfficerCorrectionRequest,
  fetchOfficerCorrectionRequests,
  LokSunoApiError,
} from '../../services/loksunoApi'
import type { OfficerCorrectionQueueResponse } from '../../types/citizen'

export const OfficerCorrectionQueuePageContent: React.FC = () => {
  const { t, formatDateTime } = useLocale()

  const [authSession, setAuthSession] = useState<CitizenAuthSession | null>(null)
  const [authChecking, setAuthChecking] = useState<boolean>(true)
  const [authCallbackError, setAuthCallbackError] = useState<AuthActionError | null>(null)

  const [data, setData] = useState<OfficerCorrectionQueueResponse | null>(null)
  const [decisionReasons, setDecisionReasons] = useState<Record<string, string>>({})
  const [isLoading, setIsLoading] = useState<boolean>(false)
  const [accessDenied, setAccessDenied] = useState<boolean>(false)
  const [loadError, setLoadError] = useState<string | null>(null)
  const [actionFeedback, setActionFeedback] = useState<string | null>(null)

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

  const loadQueue = useCallback(async () => {
    setIsLoading(true)
    setLoadError(null)
    setAccessDenied(false)
    try {
      const res = await fetchOfficerCorrectionRequests()
      setData(res)
    } catch (err) {
      if (err instanceof LokSunoApiError && err.status === 403) {
        setAccessDenied(true)
        setData(null)
      } else if (err instanceof LokSunoApiError && err.message) {
        setLoadError(err.message)
      } else {
        setLoadError(t('corrections.officerLoadError'))
      }
    } finally {
      setIsLoading(false)
    }
  }, [t])

  useEffect(() => {
    if (!authSession?.isAuthenticated) return
    const timer = window.setTimeout(() => {
      void loadQueue()
    }, 0)
    return () => window.clearTimeout(timer)
  }, [authSession?.isAuthenticated, authSession?.userId, loadQueue])

  const handleDecision = async (requestId: string, approve: boolean) => {
    const reason = (decisionReasons[requestId] ?? '').trim()
    if (reason.length < 5) {
      setActionFeedback(t('corrections.decisionRequired'))
      return
    }
    setActionFeedback(null)
    try {
      await decideOfficerCorrectionRequest(requestId, approve, reason)
      setActionFeedback(
        approve ? t('corrections.approveSuccess') : t('corrections.rejectSuccess'),
      )
      await loadQueue()
    } catch (err) {
      if (err instanceof LokSunoApiError && err.message) {
        setActionFeedback(err.message)
      }
    }
  }

  if (authChecking) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-slate-50 px-4">
        <p role="status" className="text-sm text-slate-600">
          {t('corrections.loading')}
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
              <p className="text-xs text-slate-500">{t('corrections.officerSubtitle')}</p>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <div
              role="navigation"
              aria-label={t('corrections.officerSubtitle')}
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
              <a
                href="/officer/audit"
                className="rounded px-2.5 py-1 text-xs font-medium text-slate-600 hover:text-slate-900"
              >
                {t('officerAudit.navTab')}
              </a>
              <span
                aria-current="page"
                className="rounded bg-white px-2.5 py-1 text-xs font-medium text-slate-900 shadow-2xs"
              >
                {t('corrections.navTab')}
              </span>
              <a
                href="/officer/pivot"
                className="rounded px-2.5 py-1 text-xs font-medium text-slate-600 hover:text-slate-900"
              >
                {t('officerPivot.navTab')}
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
              <h1 className="text-lg font-semibold text-slate-900">
                {t('corrections.officerHeading')}
              </h1>
              <p className="mt-1 text-xs text-slate-600">{t('corrections.officerSubheading')}</p>
              {data && !data.p1_audit_writer_available ? (
                <p className="mt-3 rounded-md border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-950">
                  {data.p1_unavailable_reason ?? t('corrections.p1PendingNotice')}
                </p>
              ) : null}
            </section>

            {actionFeedback ? (
              <p
                role="status"
                className="rounded-lg border border-slate-200 bg-white px-4 py-3 text-xs text-slate-800"
              >
                {actionFeedback}
              </p>
            ) : null}

            {loadError ? (
              <p role="alert" className="rounded-lg border border-red-200 bg-red-50 p-4 text-xs text-red-800">
                {loadError}
              </p>
            ) : null}

            {isLoading && !data ? (
              <p role="status" className="text-sm text-slate-600">
                {t('corrections.loading')}
              </p>
            ) : data ? (
              data.requests.length === 0 ? (
                <section className="rounded-xl border border-slate-200 bg-white p-8 text-center shadow-xs">
                  <p className="text-sm text-slate-600">{t('corrections.emptyQueue')}</p>
                </section>
              ) : (
                <ul className="space-y-4">
                  {data.requests.map((req) => (
                    <li
                      key={req.id}
                      className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs"
                    >
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <div className="flex items-center gap-2 text-xs">
                          <span className="font-semibold tabular-nums text-slate-900">
                            {req.tracking_ref}
                          </span>
                          <span className="rounded border border-slate-200 bg-slate-100 px-2 py-0.5 font-medium text-slate-800">
                            {t(`corrections.statuses.${req.status}`)}
                          </span>
                        </div>
                        <span className="text-xs tabular-nums text-slate-500">
                          {formatDateTime(req.created_at)}
                        </span>
                      </div>

                      <p className="mt-2 text-xs text-slate-700">{req.correction_reason}</p>

                      <div className="mt-3 space-y-1.5 rounded-lg border border-slate-200 bg-slate-50 p-3 text-xs">
                        {req.changes.map((c) => (
                          <div key={c.field_name} className="flex flex-wrap gap-2">
                            <span className="font-semibold text-slate-900">{c.field_label}:</span>
                            <span className="text-slate-600">
                              {c.previous_value ?? '—'} →{' '}
                              <strong className="text-slate-900">
                                {c.requested_value ?? '—'}
                              </strong>
                            </span>
                          </div>
                        ))}
                      </div>

                      {req.status === 'PENDING' ? (
                        <div className="mt-4 flex flex-wrap items-end gap-2">
                          <div className="min-w-56 flex-1">
                            <label
                              htmlFor={`decision-${req.id}`}
                              className="block text-xs font-medium text-slate-700"
                            >
                              {t('corrections.decisionLabel')}
                            </label>
                            <input
                              id={`decision-${req.id}`}
                              type="text"
                              value={decisionReasons[req.id] ?? ''}
                              onChange={(e) =>
                                setDecisionReasons((prev) => ({
                                  ...prev,
                                  [req.id]: e.target.value,
                                }))
                              }
                              className="mt-1 block w-full rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-xs text-slate-900"
                            />
                          </div>
                          <button
                            type="button"
                            disabled={!data.p1_audit_writer_available}
                            onClick={() => void handleDecision(req.id, true)}
                            className="rounded-md bg-slate-900 px-3 py-1.5 text-xs font-medium text-white disabled:opacity-40"
                          >
                            {t('corrections.approveButton')}
                          </button>
                          <button
                            type="button"
                            onClick={() => void handleDecision(req.id, false)}
                            className="rounded-md border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
                          >
                            {t('corrections.rejectButton')}
                          </button>
                        </div>
                      ) : null}
                    </li>
                  ))}
                </ul>
              )
            ) : null}
          </>
        )}
      </main>
    </div>
  )
}

export const OfficerCorrectionQueuePage: React.FC = () => (
  <AccessibilityProvider>
    <LocaleProvider>
      <OfficerCorrectionQueuePageContent />
    </LocaleProvider>
  </AccessibilityProvider>
)

export default OfficerCorrectionQueuePage
