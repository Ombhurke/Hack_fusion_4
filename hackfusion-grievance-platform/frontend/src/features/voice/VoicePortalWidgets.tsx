import React, { useCallback, useEffect, useRef, useState } from 'react'
import { useLocale } from '../../i18n/localeContextState'
import {
  createCitizenBrowserVoiceController,
  type BrowserVoiceController,
  type BrowserVoiceSnapshot,
} from './browserVoiceClient'
import {
  bindVoiceSessionConversation,
  createCitizenVoiceSession,
  decideOfficerVoiceSuggestion,
  endVoiceSession,
  fetchAdminVoiceOperations,
  fetchOfficerVoiceOverview,
  fetchVoiceReadiness,
  type VoiceAdminOperationsDto,
  type VoiceCaseOverviewDto,
  type VoiceReadinessDto,
  type VoiceSessionTokenDto,
} from './voiceBridgeApi'

export interface CitizenVoiceActionCardProps {
  trackingRef?: string | null
  canonicalStatus?: string
  modeOverride?: 'inbound_intake' | 'status_enquiry' | 'resolution_verification'
  language?: 'en' | 'hi' | 'mr'
  compact?: boolean
}

export const CitizenVoiceActionCard: React.FC<CitizenVoiceActionCardProps> = ({
  trackingRef = null,
  canonicalStatus = '',
  modeOverride,
  language = 'en',
  compact = false,
}) => {
  const { t } = useLocale()
  const [readiness, setReadiness] = useState<VoiceReadinessDto | null>(null)
  const [consent, setConsent] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [session, setSession] = useState<VoiceSessionTokenDto | null>(null)
  const [voiceSnap, setVoiceSnap] = useState<BrowserVoiceSnapshot>({
    state: 'idle',
    detail: '',
    active: false,
    conversationId: null,
  })
  const controllerRef = useRef<BrowserVoiceController | null>(null)

  useEffect(() => {
    controllerRef.current = createCitizenBrowserVoiceController({
      onSnapshot: setVoiceSnap,
      onBindConversation: bindVoiceSessionConversation,
      onEndSession: endVoiceSession,
    })
    return () => {
      void controllerRef.current?.end()
    }
  }, [])

  useEffect(() => {
    let cancelled = false
    setSession(null)
    setError(null)
    setConsent(false)
    void fetchVoiceReadiness()
      .then((res) => {
        if (!cancelled) setReadiness(res)
      })
      .catch(() => {
        if (!cancelled) setReadiness(null)
      })
    return () => {
      cancelled = true
    }
  }, [trackingRef])

  const mode: 'inbound_intake' | 'status_enquiry' | 'resolution_verification' =
    modeOverride ??
    (canonicalStatus === 'RESOLVED' || canonicalStatus === 'RESOLUTION_PENDING_REVIEW'
      ? 'resolution_verification'
      : 'status_enquiry')

  const handleStart = async () => {
    if (!consent || busy) return
    setBusy(true)
    setError(null)
    try {
      const created = await createCitizenVoiceSession({
        mode,
        case_ref: trackingRef || null,
        language,
        consent_confirmed: true,
      })
      setSession(created)
      if (created.signed_url && created.live_call_dispatched && controllerRef.current) {
        await controllerRef.current.start({
          signedUrl: created.signed_url,
          sessionId: created.session_id,
          dynamicVariables: created.dynamic_variables,
        })
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : t('voiceWidget.startError'))
    } finally {
      setBusy(false)
    }
  }

  const handleEnd = async () => {
    await controllerRef.current?.end()
    if (session && !voiceSnap.active) {
      await endVoiceSession(session.session_id).catch(() => {})
    }
  }

  const enabled = Boolean(readiness?.integration_enabled)
  const liveReady = enabled && Boolean(readiness?.live_calls_enabled) && Boolean(readiness?.provider_configured)

  return (
    <section
      className={
        compact
          ? 'space-y-2 rounded-lg border border-[var(--ls-divider)] bg-slate-50 px-3 py-2'
          : 'space-y-2 rounded-xl border border-[var(--ls-border)] bg-white p-4'
      }
    >
      <div className="flex items-center justify-between gap-2">
        <h3 className={compact ? 'text-xs font-medium text-[var(--ls-ink)]' : 'text-sm font-semibold text-[var(--ls-ink)]'}>
          {mode === 'inbound_intake'
            ? t('voiceWidget.titleIntake')
            : mode === 'resolution_verification'
              ? t('voiceWidget.titleVerify')
              : t('voiceWidget.titleStatus')}
        </h3>
        <span className="rounded border border-[var(--ls-border)] bg-slate-50 px-2 py-0.5 text-[11px] font-medium text-slate-700">
          {liveReady
            ? t('voiceWidget.statusReady')
            : enabled
              ? t('voiceWidget.statusPreview')
              : t('voiceWidget.statusDisabled')}
        </span>
      </div>

      {!enabled ? (
        <p className="text-xs text-[var(--ls-muted)]">
          {t('voiceWidget.disabledDesc')}
        </p>
      ) : (
        <div className="space-y-2">
          <p className="text-xs text-[var(--ls-muted)]">
            {mode === 'inbound_intake'
              ? t('voiceWidget.descIntake')
              : mode === 'resolution_verification'
                ? t('voiceWidget.descVerify')
                : t('voiceWidget.descStatus')}
          </p>
          <label className="flex items-start gap-2 text-xs text-slate-700">
            <input
              type="checkbox"
              checked={consent}
              onChange={(e) => setConsent(e.target.checked)}
              className="mt-0.5"
            />
            <span>
              {trackingRef
                ? t('voiceWidget.consentCase', { ref: trackingRef, lang: language.toUpperCase() })
                : t('voiceWidget.consentGeneric', { lang: language.toUpperCase() })}
            </span>
          </label>
          <div className="flex flex-wrap items-center gap-2">
            {voiceSnap.active ? (
              <button
                type="button"
                onClick={() => void handleEnd()}
                className="rounded-md bg-red-700 px-3 py-1.5 text-xs font-medium text-white"
              >
                {t('voiceWidget.endCall')}
              </button>
            ) : (
              <button
                type="button"
                disabled={!consent || busy}
                onClick={() => void handleStart()}
                className="rounded-md bg-[#24586D] px-3 py-1.5 text-xs font-medium text-white disabled:opacity-50"
              >
                {busy
                  ? t('voiceWidget.connecting')
                  : liveReady
                    ? t('voiceWidget.startCall')
                    : t('voiceWidget.preparePreview')}
              </button>
            )}
            {voiceSnap.state !== 'idle' ? (
              <span className="text-[11px] font-medium text-slate-700">
                {voiceSnap.state}
                {voiceSnap.detail ? ` — ${voiceSnap.detail}` : ''}
              </span>
            ) : null}
          </div>
        </div>
      )}

      {error ? (
        <p role="alert" className="text-xs text-red-700">
          {error}
        </p>
      ) : null}

      {session && !voiceSnap.active ? (
        <div className="rounded-md border border-slate-200 bg-slate-50 p-2 text-xs text-slate-700">
          <div className="font-mono text-[11px] text-slate-800">{session.session_id}</div>
          <p className="mt-0.5 text-[11px] text-slate-600">{session.note}</p>
        </div>
      ) : null}
    </section>
  )
}

export interface OfficerVoiceFollowUpPanelProps {
  caseRef: string
  departmentId?: string | null
}

export const OfficerVoiceFollowUpPanel: React.FC<OfficerVoiceFollowUpPanelProps> = ({
  caseRef,
  departmentId,
}) => {
  const [readiness, setReadiness] = useState<VoiceReadinessDto | null>(null)
  const [overview, setOverview] = useState<VoiceCaseOverviewDto | null>(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [busyId, setBusyId] = useState<string | null>(null)

  const load = useCallback(async () => {
    setLoading(true)
    setError(null)
    try {
      const r = await fetchVoiceReadiness()
      setReadiness(r)
      if (!r.integration_enabled) {
        setOverview(null)
        return
      }
      const data = await fetchOfficerVoiceOverview(caseRef, departmentId)
      setOverview(data)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to load voice follow-up.')
    } finally {
      setLoading(false)
    }
  }, [caseRef, departmentId])

  useEffect(() => {
    void load()
  }, [load])

  const handleDecision = async (
    suggestionId: string,
    decision: 'approve' | 'request_callback' | 'reject',
  ) => {
    setBusyId(suggestionId)
    setError(null)
    try {
      await decideOfficerVoiceSuggestion(suggestionId, decision, departmentId)
      await load()
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Decision could not be saved.')
    } finally {
      setBusyId(null)
    }
  }

  return (
    <section className="space-y-3 rounded-lg border border-slate-200 bg-white p-3">
      <div className="flex items-center justify-between gap-2">
        <div>
          <h3 className="text-xs font-semibold text-slate-900">AI Employee voice follow-up</h3>
          <p className="text-[11px] text-slate-600">
            Department AI call suggestions, schedule state, and call reports. Voice never closes cases automatically.
          </p>
        </div>
        <button
          type="button"
          onClick={() => void load()}
          disabled={loading}
          className="rounded border border-slate-300 bg-white px-2.5 py-1 text-[11px] font-medium text-slate-700 disabled:opacity-50"
        >
          Refresh
        </button>
      </div>

      {!readiness?.integration_enabled ? (
        <p className="text-xs text-slate-600">
          Voice integration is disabled by configuration. Live calls are off.
        </p>
      ) : null}

      {error ? (
        <p role="alert" className="text-xs text-red-700">
          {error}
        </p>
      ) : null}

      {overview ? (
        <div className="space-y-3">
          {overview.suggestions.length === 0 ? (
            <p className="text-xs text-slate-500">No AI Employee voice suggestions for this case.</p>
          ) : (
            <ul className="space-y-2">
              {overview.suggestions.map((sug) => (
                <li
                  key={sug.suggestion_id}
                  className="space-y-2 rounded border border-slate-200 bg-slate-50 p-2.5 text-xs"
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="font-medium text-slate-900">{sug.objective_type}</span>
                    <div className="flex items-center gap-1.5">
                      {sug.schedule_state ? (
                        <span className="rounded border border-slate-200 bg-white px-1.5 py-0.5 font-mono text-[10px] text-slate-600">
                          {sug.schedule_state}
                        </span>
                      ) : null}
                      <span className="rounded border border-slate-200 bg-white px-1.5 py-0.5 font-mono text-[10px] text-slate-800">
                        {sug.status}
                      </span>
                    </div>
                  </div>
                  <p className="text-[11px] text-slate-700">{sug.reason_summary}</p>
                  {sug.questions && sug.questions.length > 0 ? (
                    <ul className="list-disc space-y-0.5 pl-4 text-[11px] text-slate-600">
                      {sug.questions.map((q, i) => (
                        <li key={`${sug.suggestion_id}-q-${i}`}>{q}</li>
                      ))}
                    </ul>
                  ) : null}
                  <div className="flex flex-wrap gap-2">
                    <button
                      type="button"
                      disabled={busyId === sug.suggestion_id}
                      onClick={() => void handleDecision(sug.suggestion_id, 'approve')}
                      className="rounded bg-[#24586D] px-2.5 py-1 text-[11px] font-medium text-white disabled:opacity-50"
                    >
                      Approve
                    </button>
                    <button
                      type="button"
                      disabled={busyId === sug.suggestion_id}
                      onClick={() => void handleDecision(sug.suggestion_id, 'request_callback')}
                      className="rounded border border-slate-300 bg-white px-2.5 py-1 text-[11px] font-medium text-slate-800 disabled:opacity-50"
                    >
                      Request callback
                    </button>
                    <button
                      type="button"
                      disabled={busyId === sug.suggestion_id}
                      onClick={() => void handleDecision(sug.suggestion_id, 'reject')}
                      className="rounded border border-slate-300 bg-white px-2.5 py-1 text-[11px] font-medium text-slate-700 disabled:opacity-50"
                    >
                      Reject
                    </button>
                  </div>
                </li>
              ))}
            </ul>
          )}

          {overview.clarifications.length > 0 ? (
            <div className="space-y-1">
              <div className="text-[11px] font-medium text-slate-700">Clarification call reports</div>
              <ul className="space-y-1">
                {overview.clarifications.map((c) => (
                  <li key={c.submission_id} className="rounded border border-slate-200 p-2 text-[11px] text-slate-700">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <span className="font-mono text-[10px]">{c.review_status}</span>
                      {c.ai_employee_next_action ? (
                        <span className="text-[10px] text-[#24586D]">{c.ai_employee_next_action}</span>
                      ) : null}
                    </div>
                  </li>
                ))}
              </ul>
            </div>
          ) : null}

          {overview.verifications.length > 0 ? (
            <div className="space-y-1">
              <div className="text-[11px] font-medium text-slate-700">Verification call reports</div>
              <ul className="space-y-1">
                {overview.verifications.map((v) => (
                  <li key={v.submission_id} className="rounded border border-slate-200 p-2 text-[11px] text-slate-700">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <span className="font-medium">{v.outcome}</span>
                      <span className="font-mono text-[10px]">{v.review_status}</span>
                    </div>
                    {v.ai_employee_next_action ? (
                      <p className="mt-0.5 text-[10px] text-[#24586D]">
                        Next action: {v.ai_employee_next_action}
                      </p>
                    ) : null}
                  </li>
                ))}
              </ul>
            </div>
          ) : null}

          {overview.unresolved_fields.length > 0 ? (
            <div className="text-[11px] text-slate-700">
              <span className="font-medium">Unresolved fields:</span>{' '}
              {overview.unresolved_fields.join(', ')}
            </div>
          ) : null}

          {overview.channel_provenance.length > 0 ? (
            <div className="space-y-1">
              <div className="text-[11px] font-medium text-slate-700">Channel provenance</div>
              <ul className="space-y-1">
                {overview.channel_provenance.map((item, idx) => (
                  <li
                    key={`${item.channel}-${item.recorded_at}-${idx}`}
                    className="flex items-center justify-between gap-2 rounded border border-slate-200 px-2 py-1 text-[11px] text-slate-700"
                  >
                    <span className="font-mono uppercase">{item.channel}</span>
                    <span>{item.outcome}</span>
                  </li>
                ))}
              </ul>
            </div>
          ) : null}
        </div>
      ) : null}
    </section>
  )
}

export interface AdminVoiceEventsPanelProps {
  departmentId?: string | null
}

export const AdminVoiceEventsPanel: React.FC<AdminVoiceEventsPanelProps> = ({
  departmentId = null,
}) => {
  const [ops, setOps] = useState<VoiceAdminOperationsDto | null>(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const load = useCallback(async () => {
    setLoading(true)
    setError(null)
    try {
      setOps(await fetchAdminVoiceOperations(departmentId, 25))
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to load voice operations.')
    } finally {
      setLoading(false)
    }
  }, [departmentId])

  useEffect(() => {
    void load()
  }, [load])

  const r = ops?.readiness
  return (
    <section className="space-y-3 rounded-lg border border-[var(--ls-border)] bg-white p-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h3 className="text-xs font-semibold text-[var(--ls-ink)]">Voice Operations</h3>
          <p className="text-[11px] text-[var(--ls-muted)]">
            Persisted department-scoped voice activity, budget, and outcomes.
          </p>
        </div>
        <button
          type="button"
          onClick={() => void load()}
          disabled={loading}
          className="rounded border border-slate-300 bg-white px-2.5 py-1 text-[11px] font-medium text-slate-700 disabled:opacity-50"
        >
          Refresh
        </button>
      </div>

      {r ? (
        <div className="grid grid-cols-2 gap-2 text-xs sm:grid-cols-4">
          <div className="rounded border border-slate-200 bg-slate-50 px-2.5 py-1.5">
            <div className="text-[10px] text-slate-500">Integration</div>
            <div className="font-medium text-slate-800">{r.integration_enabled ? 'Enabled' : 'Disabled'}</div>
          </div>
          <div className="rounded border border-slate-200 bg-slate-50 px-2.5 py-1.5">
            <div className="text-[10px] text-slate-500">Live Calls</div>
            <div className="font-medium text-slate-800">{r.live_calls_enabled ? 'Live' : 'Off'}</div>
          </div>
          <div className="rounded border border-slate-200 bg-slate-50 px-2.5 py-1.5">
            <div className="text-[10px] text-slate-500">Budget Used</div>
            <div className="font-mono font-medium text-slate-800">
              {r.budget_used_today} / {r.daily_call_cap}
            </div>
          </div>
          <div className="rounded border border-slate-200 bg-slate-50 px-2.5 py-1.5">
            <div className="text-[10px] text-slate-500">Unknown Blocked</div>
            <div className="font-mono font-medium text-slate-800">{r.unknown_blocked}</div>
          </div>
        </div>
      ) : null}

      {error ? (
        <p role="alert" className="text-xs text-red-700">
          {error}
        </p>
      ) : !ops || ops.events.length === 0 ? (
        <p className="text-xs text-[var(--ls-muted)]">No persisted voice events recorded for this scope.</p>
      ) : (
        <ul className="divide-y divide-slate-100">
          {ops.events.map((ev) => (
            <li key={ev.event_id} className="flex items-center justify-between gap-3 py-1.5 text-xs">
              <div className="min-w-0">
                <span className="font-mono text-[11px] text-slate-800">{ev.kind}</span>
                {ev.case_ref ? (
                  <span className="ml-2 font-mono text-[10px] text-[#24586D]">{ev.case_ref}</span>
                ) : null}
                {ev.detail ? (
                  <p className="truncate text-[11px] text-[var(--ls-muted)]">{ev.detail}</p>
                ) : null}
              </div>
              <span className="shrink-0 rounded border border-slate-200 bg-slate-50 px-1.5 py-0.5 font-mono text-[10px] text-slate-700">
                {ev.outcome}
              </span>
            </li>
          ))}
        </ul>
      )}
    </section>
  )
}
