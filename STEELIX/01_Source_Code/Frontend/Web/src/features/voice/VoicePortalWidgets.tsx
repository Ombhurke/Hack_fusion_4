import React, { useCallback, useEffect, useRef, useState } from 'react'
import { useLocale } from '../../i18n/localeContextState'
import {
  createCitizenBrowserVoiceController,
  type BrowserVoiceController,
  type BrowserVoiceSnapshot,
} from './browserVoiceClient'
import {
  approveUnifiedCitizenOutreach,
  bindVoiceSessionConversation,
  cancelUnifiedCitizenOutreach,
  createCitizenVoiceSession,
  decideOfficerVoiceSuggestion,
  endVoiceSession,
  evaluateOfficerVoiceFollowup,
  fetchAdminVoiceOperations,
  fetchOfficerVoiceOverview,
  fetchUnifiedCitizenOutreach,
  fetchVoiceReadiness,
  previewUnifiedCitizenOutreach,
  sendOfficerVoiceCommand,
  type UnifiedOutreachRequestDto,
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
    transcript: [],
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
  const browserReady =
    enabled &&
    Boolean(readiness?.browser_voice_enabled ?? readiness?.live_calls_enabled) &&
    Boolean(readiness?.provider_configured)
  const pstnEnabled = Boolean(readiness?.pstn_calls_enabled ?? readiness?.live_calls_enabled)
  const liveReady = browserReady

  return (
    <section
      className={
        compact
          ? 'space-y-2 rounded-lg border border-[var(--ls-divider)] bg-[var(--ls-surface-subtle)] px-3 py-2'
          : 'space-y-2 rounded-xl border border-[var(--ls-border)] bg-[var(--ls-surface)] p-4'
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
        <span className="rounded border border-[var(--ls-border)] bg-[var(--ls-surface-subtle)] px-2 py-0.5 text-[11px] font-medium text-[var(--ls-ink-secondary)]">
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
          <label className="flex items-start gap-2 text-xs text-[var(--ls-ink-secondary)]">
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
                className="rounded-md bg-[var(--ls-red-700)] px-3 py-1.5 text-xs font-medium text-white"
              >
                {t('voiceWidget.endCall')}
              </button>
            ) : (
              <button
                type="button"
                disabled={!consent || busy}
                onClick={() => void handleStart()}
                className="rounded-md bg-[var(--ls-brand)] px-3 py-1.5 text-xs font-medium text-[var(--ls-on-brand)] disabled:opacity-50"
              >
                {busy
                  ? t('voiceWidget.connecting')
                  : liveReady
                    ? t('voiceWidget.startCall')
                    : t('voiceWidget.preparePreview')}
              </button>
            )}
            {voiceSnap.state !== 'idle' ? (
              <span className="text-[11px] font-medium text-[var(--ls-ink-secondary)]">
                {voiceSnap.state}
                {voiceSnap.detail ? ` — ${voiceSnap.detail}` : ''}
              </span>
            ) : null}
          </div>
        </div>
      )}

      {voiceSnap.transcript.length > 0 ? (
        <ul className="max-h-36 space-y-1 overflow-y-auto rounded-md border border-[var(--ls-border)] bg-[var(--ls-surface-subtle)] p-2 text-[11px]">
          {voiceSnap.transcript.map((item, idx) => (
            <li key={`${item.at}-${idx}`} className={item.role === 'user' ? 'text-[var(--ls-heading)]' : 'text-[var(--ls-brand)]'}>
              <span className="font-semibold">{item.role === 'user' ? 'You:' : 'Sahayak:'}</span> {item.text}
            </li>
          ))}
        </ul>
      ) : null}

      {enabled && !pstnEnabled ? (
        <p className="text-[11px] text-[var(--ls-muted)]">
          Browser voice is separated from phone dialing (outbound PSTN calls remain disabled).
        </p>
      ) : null}

      {error ? (
        <p role="alert" className="text-xs text-[var(--ls-state-danger-fg)]">
          {error}
        </p>
      ) : null}

      {session && !voiceSnap.active ? (
        <div className="rounded-md border border-[var(--ls-border)] bg-[var(--ls-surface-subtle)] p-2 text-xs text-[var(--ls-ink-secondary)]">
          <div className="font-mono text-[11px] text-[var(--ls-ink)]">{session.session_id}</div>
          <p className="mt-0.5 text-[11px] text-[var(--ls-ink-secondary)]">{session.note}</p>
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
  const [commandInput, setCommandInput] = useState('')
  const [commandNotice, setCommandNotice] = useState<string | null>(null)
  const [evaluating, setEvaluating] = useState(false)
  const [outreachList, setOutreachList] = useState<UnifiedOutreachRequestDto[]>([])
  const [showOutreachForm, setShowOutreachForm] = useState(false)
  const [outreachObjective, setOutreachObjective] = useState<'clarification' | 'status_update' | 'resolution_feedback'>('clarification')
  const [outreachChannel, setOutreachChannel] = useState<'whatsapp' | 'voice' | 'both'>('whatsapp')
  const [outreachPhone, setOutreachPhone] = useState('')
  const [outreachWaOptIn, setOutreachWaOptIn] = useState(true)
  const [outreachFreshConsent, setOutreachFreshConsent] = useState(false)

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
      const [data, outreach] = await Promise.all([
        fetchOfficerVoiceOverview(caseRef, departmentId),
        fetchUnifiedCitizenOutreach(caseRef, departmentId).catch(() => [] as UnifiedOutreachRequestDto[]),
      ])
      setOverview(data)
      setOutreachList(outreach)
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

  const handleEvaluateFollowup = async () => {
    setEvaluating(true)
    setError(null)
    setCommandNotice(null)
    try {
      const res = await evaluateOfficerVoiceFollowup(caseRef, departmentId, true)
      if (!res.decision.should_call) {
        setCommandNotice(res.decision.clarification_prompt || `No call proposed: ${res.decision.blocked_reason || 'information already complete'}.`)
      } else {
        setCommandNotice('Call proposal added for review (outbound PSTN dialing remains off).')
      }
      await load()
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to evaluate voice follow-up need.')
    } finally {
      setEvaluating(false)
    }
  }

  const handleCommandSubmit = async (e: React.FormEvent) => {
    e.preventDefault()
    const msg = commandInput.trim()
    if (!msg) return
    setEvaluating(true)
    setError(null)
    setCommandNotice(null)
    try {
      const res = await sendOfficerVoiceCommand({
        message: msg,
        attached_case_ref: caseRef,
        department_id: departmentId,
        auto_create_suggestion: true,
      })
      if (!res.matched_voice_command) {
        setCommandNotice('Try e.g. "Call the citizen for the exact landmark" or "Confirm whether the water supply was restored".')
      } else if (res.ambiguous || !res.authorized) {
        setCommandNotice(res.clarification_question || 'Please clarify the grievance reference and objective.')
      } else if (res.decision && !res.decision.should_call) {
        setCommandNotice(`No call proposed: ${res.decision.blocked_reason || 'information already present'}.`)
      } else {
        setCommandInput('')
        setCommandNotice('Structured voice follow-up proposal saved pending approval (no call dispatched).')
      }
      await load()
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to process voice command.')
    } finally {
      setEvaluating(false)
    }
  }

  return (
    <section className="space-y-3 rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface)] p-3">
      <div className="flex items-center justify-between gap-2">
        <div>
          <h3 className="text-xs font-semibold text-[var(--ls-heading)]">AI Employee voice follow-up</h3>
          <p className="text-[11px] text-[var(--ls-ink-secondary)]">
            Department AI call suggestions, schedule state, and call reports. Voice never closes cases automatically.
          </p>
        </div>
        <button
          type="button"
          onClick={() => void load()}
          disabled={loading}
          className="rounded border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-2.5 py-1 text-[11px] font-medium text-[var(--ls-ink-secondary)] disabled:opacity-50"
        >
          Refresh
        </button>
      </div>

      {!readiness?.integration_enabled ? (
        <p className="text-xs text-[var(--ls-ink-secondary)]">
          Voice integration is disabled by configuration. Live calls are off.
        </p>
      ) : (
        <form onSubmit={(e) => void handleCommandSubmit(e)} className="flex flex-wrap items-center gap-2">
          <input
            type="text"
            value={commandInput}
            onChange={(e) => setCommandInput(e.target.value)}
            placeholder='e.g. "Call the citizen for the exact landmark"'
            aria-label="Ask AI Employee to prepare a voice follow-up"
            className="min-w-[200px] flex-1 rounded border border-[var(--ls-border-strong)] px-2.5 py-1 text-xs text-[var(--ls-heading)]"
          />
          <button
            type="submit"
            disabled={evaluating || !commandInput.trim()}
            className="rounded bg-[var(--ls-brand)] px-2.5 py-1 text-[11px] font-medium text-[var(--ls-on-brand)] disabled:opacity-50"
          >
            Propose call
          </button>
          <button
            type="button"
            disabled={evaluating}
            onClick={() => void handleEvaluateFollowup()}
            className="rounded border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-2.5 py-1 text-[11px] font-medium text-[var(--ls-ink-secondary)] disabled:opacity-50"
          >
            Check if call needed
          </button>
        </form>
      )}

      {commandNotice ? (
        <p className="rounded border border-[var(--ls-border)] bg-[var(--ls-surface-subtle)] px-2.5 py-1.5 text-[11px] text-[var(--ls-ink-secondary)]">
          {commandNotice}
        </p>
      ) : null}

      {readiness?.integration_enabled ? (
        <div className="space-y-2 border-t border-[var(--ls-divider)] pt-2">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span className="text-[11px] font-medium text-[var(--ls-ink-secondary)]">Unified citizen outreach (WhatsApp + voice)</span>
            <button
              type="button"
              onClick={() => setShowOutreachForm((v) => !v)}
              className="rounded border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-2.5 py-1 text-[11px] font-medium text-[var(--ls-ink)]"
            >
              {showOutreachForm ? 'Close' : 'Request feedback / info'}
            </button>
          </div>
          {showOutreachForm ? (
            <form
              onSubmit={(e) => {
                e.preventDefault()
                if (!outreachPhone.trim()) return
                setEvaluating(true)
                setError(null)
                void previewUnifiedCitizenOutreach(
                  caseRef,
                  {
                    objective_type: outreachObjective,
                    channel: outreachChannel,
                    recipient_e164: outreachPhone.trim(),
                    whatsapp_opt_in: outreachWaOptIn,
                    voice_consent_confirmed: outreachFreshConsent,
                    idempotency_key: `ucr-ui-${caseRef}-${outreachObjective}-${outreachChannel}-${Date.now()}`,
                  },
                  departmentId,
                )
                  .then(() => {
                    setCommandNotice('Shared preview created. Review channel blocks and confirm consent before arming (no live send/call executed).')
                    setShowOutreachForm(false)
                    return load()
                  })
                  .catch((err) => setError(err instanceof Error ? err.message : 'Unable to create outreach preview.'))
                  .finally(() => setEvaluating(false))
              }}
              className="space-y-2 rounded border border-[var(--ls-border)] bg-[var(--ls-surface-subtle)] p-2.5 text-xs"
            >
              <div className="grid grid-cols-1 gap-2 sm:grid-cols-3">
                <select
                  aria-label="Outreach objective"
                  value={outreachObjective}
                  onChange={(e) => setOutreachObjective(e.target.value as 'clarification' | 'status_update' | 'resolution_feedback')}
                  className="rounded border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-2 py-1 text-xs"
                >
                  <option value="clarification">Request information</option>
                  <option value="status_update">Status update</option>
                  <option value="resolution_feedback">Request feedback</option>
                </select>
                <select
                  aria-label="Outreach channel"
                  value={outreachChannel}
                  onChange={(e) => setOutreachChannel(e.target.value as 'whatsapp' | 'voice' | 'both')}
                  className="rounded border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-2 py-1 text-xs"
                >
                  <option value="whatsapp">WhatsApp</option>
                  <option value="voice">Voice call</option>
                  <option value="both">WhatsApp + Voice</option>
                </select>
                <input
                  type="tel"
                  value={outreachPhone}
                  onChange={(e) => setOutreachPhone(e.target.value)}
                  placeholder="+91XXXXXXXXXX"
                  aria-label="Verified recipient phone (E.164)"
                  className="rounded border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-2 py-1 text-xs"
                />
              </div>
              <div className="flex flex-wrap items-center gap-3 text-[11px] text-[var(--ls-ink-secondary)]">
                <label className="flex items-center gap-1.5">
                  <input type="checkbox" checked={outreachWaOptIn} onChange={(e) => setOutreachWaOptIn(e.target.checked)} />
                  <span>WhatsApp opt-in verified</span>
                </label>
                <label className="flex items-center gap-1.5">
                  <input type="checkbox" checked={outreachFreshConsent} onChange={(e) => setOutreachFreshConsent(e.target.checked)} />
                  <span>Fresh voice consent confirmed</span>
                </label>
                <button
                  type="submit"
                  disabled={evaluating || !outreachPhone.trim()}
                  className="ml-auto rounded bg-[var(--ls-brand)] px-2.5 py-1 text-[11px] font-medium text-[var(--ls-on-brand)] disabled:opacity-50"
                >
                  Preview outreach
                </button>
              </div>
            </form>
          ) : null}
          {outreachList.length > 0 ? (
            <ul className="space-y-1.5">
              {outreachList.map((req) => (
                <li key={req.request_id} className="space-y-1.5 rounded border border-[var(--ls-border)] bg-[var(--ls-surface-subtle)] p-2 text-[11px]">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="font-mono font-medium text-[var(--ls-heading)]">
                      {req.request_id} · {req.objective_type}
                    </span>
                    <span className="rounded border border-[var(--ls-border)] bg-[var(--ls-surface)] px-1.5 py-0.5 font-mono text-[10px] text-[var(--ls-ink)]">
                      {req.status}
                    </span>
                  </div>
                  <div className="flex flex-wrap gap-3 text-[10px] text-[var(--ls-ink-secondary)]">
                    <span>WA: {req.whatsapp_reminder_state}</span>
                    <span>Voice: {req.voice_call_state}</span>
                    {req.accepted_channel ? <span>Accepted via {req.accepted_channel} ({req.accepted_outcome})</span> : null}
                  </div>
                  {req.preview.preview_message_whatsapp ? (
                    <pre className="whitespace-pre-wrap rounded border border-[var(--ls-border)] bg-[var(--ls-surface)] p-1.5 text-[10px] text-[var(--ls-ink-secondary)]">
                      {req.preview.preview_message_whatsapp}
                    </pre>
                  ) : null}
                  {req.status === 'PREVIEW_PENDING_APPROVAL' ? (
                    <div className="flex flex-wrap gap-2">
                      <button
                        type="button"
                        disabled={busyId === req.request_id}
                        onClick={() => {
                          setBusyId(req.request_id)
                          void approveUnifiedCitizenOutreach(req.request_id, outreachFreshConsent, departmentId)
                            .then(() => load())
                            .catch((err) => setError(err instanceof Error ? err.message : 'Unable to arm outreach.'))
                            .finally(() => setBusyId(null))
                        }}
                        className="rounded bg-[var(--ls-brand)] px-2 py-0.5 text-[10px] font-medium text-[var(--ls-on-brand)] disabled:opacity-50"
                      >
                        Arm shared wait
                      </button>
                      <button
                        type="button"
                        disabled={busyId === req.request_id}
                        onClick={() => {
                          setBusyId(req.request_id)
                          void cancelUnifiedCitizenOutreach(req.request_id, departmentId)
                            .then(() => load())
                            .catch((err) => setError(err instanceof Error ? err.message : 'Unable to cancel.'))
                            .finally(() => setBusyId(null))
                        }}
                        className="rounded border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-2 py-0.5 text-[10px] font-medium text-[var(--ls-ink-secondary)] disabled:opacity-50"
                      >
                        Cancel
                      </button>
                    </div>
                  ) : req.status === 'AWAITING_RESPONSE' ? (
                    <button
                      type="button"
                      disabled={busyId === req.request_id}
                      onClick={() => {
                        setBusyId(req.request_id)
                        void cancelUnifiedCitizenOutreach(req.request_id, departmentId)
                          .then(() => load())
                          .catch((err) => setError(err instanceof Error ? err.message : 'Unable to cancel.'))
                          .finally(() => setBusyId(null))
                      }}
                      className="rounded border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-2 py-0.5 text-[10px] font-medium text-[var(--ls-ink-secondary)] disabled:opacity-50"
                    >
                      Cancel pending outreach
                    </button>
                  ) : null}
                </li>
              ))}
            </ul>
          ) : null}
        </div>
      ) : null}

      {error ? (
        <p role="alert" className="text-xs text-[var(--ls-state-danger-fg)]">
          {error}
        </p>
      ) : null}

      {overview ? (
        <div className="space-y-3">
          {overview.suggestions.length === 0 ? (
            <p className="text-xs text-[var(--ls-muted)]">No AI Employee voice suggestions for this case.</p>
          ) : (
            <ul className="space-y-2">
              {overview.suggestions.map((sug) => (
                <li
                  key={sug.suggestion_id}
                  className="space-y-2 rounded border border-[var(--ls-border)] bg-[var(--ls-surface-subtle)] p-2.5 text-xs"
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="font-medium text-[var(--ls-heading)]">{sug.objective_type}</span>
                    <div className="flex items-center gap-1.5">
                      {sug.schedule_state ? (
                        <span className="rounded border border-[var(--ls-border)] bg-[var(--ls-surface)] px-1.5 py-0.5 font-mono text-[10px] text-[var(--ls-ink-secondary)]">
                          {sug.schedule_state}
                        </span>
                      ) : null}
                      <span className="rounded border border-[var(--ls-border)] bg-[var(--ls-surface)] px-1.5 py-0.5 font-mono text-[10px] text-[var(--ls-ink)]">
                        {sug.status}
                      </span>
                    </div>
                  </div>
                  <p className="text-[11px] text-[var(--ls-ink-secondary)]">{sug.reason_summary}</p>
                  {sug.questions && sug.questions.length > 0 ? (
                    <ul className="list-disc space-y-0.5 pl-4 text-[11px] text-[var(--ls-ink-secondary)]">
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
                      className="rounded bg-[var(--ls-brand)] px-2.5 py-1 text-[11px] font-medium text-[var(--ls-on-brand)] disabled:opacity-50"
                    >
                      Approve
                    </button>
                    <button
                      type="button"
                      disabled={busyId === sug.suggestion_id}
                      onClick={() => void handleDecision(sug.suggestion_id, 'request_callback')}
                      className="rounded border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-2.5 py-1 text-[11px] font-medium text-[var(--ls-ink)] disabled:opacity-50"
                    >
                      Request callback
                    </button>
                    <button
                      type="button"
                      disabled={busyId === sug.suggestion_id}
                      onClick={() => void handleDecision(sug.suggestion_id, 'reject')}
                      className="rounded border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-2.5 py-1 text-[11px] font-medium text-[var(--ls-ink-secondary)] disabled:opacity-50"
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
              <div className="text-[11px] font-medium text-[var(--ls-ink-secondary)]">Clarification call reports</div>
              <ul className="space-y-1">
                {overview.clarifications.map((c) => (
                  <li key={c.submission_id} className="rounded border border-[var(--ls-border)] p-2 text-[11px] text-[var(--ls-ink-secondary)]">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <span className="font-mono text-[10px]">{c.review_status}</span>
                      {c.ai_employee_next_action ? (
                        <span className="text-[10px] text-[var(--ls-brand)]">{c.ai_employee_next_action}</span>
                      ) : null}
                    </div>
                  </li>
                ))}
              </ul>
            </div>
          ) : null}

          {overview.verifications.length > 0 ? (
            <div className="space-y-1">
              <div className="text-[11px] font-medium text-[var(--ls-ink-secondary)]">Verification call reports</div>
              <ul className="space-y-1">
                {overview.verifications.map((v) => (
                  <li key={v.submission_id} className="rounded border border-[var(--ls-border)] p-2 text-[11px] text-[var(--ls-ink-secondary)]">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <span className="font-medium">{v.outcome}</span>
                      <span className="font-mono text-[10px]">{v.review_status}</span>
                    </div>
                    {v.ai_employee_next_action ? (
                      <p className="mt-0.5 text-[10px] text-[var(--ls-brand)]">
                        Next action: {v.ai_employee_next_action}
                      </p>
                    ) : null}
                  </li>
                ))}
              </ul>
            </div>
          ) : null}

          {overview.unresolved_fields.length > 0 ? (
            <div className="text-[11px] text-[var(--ls-ink-secondary)]">
              <span className="font-medium">Unresolved fields:</span>{' '}
              {overview.unresolved_fields.join(', ')}
            </div>
          ) : null}

          {overview.channel_provenance.length > 0 ? (
            <div className="space-y-1">
              <div className="text-[11px] font-medium text-[var(--ls-ink-secondary)]">Channel provenance</div>
              <ul className="space-y-1">
                {overview.channel_provenance.map((item, idx) => (
                  <li
                    key={`${item.channel}-${item.recorded_at}-${idx}`}
                    className="flex items-center justify-between gap-2 rounded border border-[var(--ls-border)] px-2 py-1 text-[11px] text-[var(--ls-ink-secondary)]"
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
    <section className="space-y-3 rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface)] p-4">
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
          className="rounded border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-2.5 py-1 text-[11px] font-medium text-[var(--ls-ink-secondary)] disabled:opacity-50"
        >
          Refresh
        </button>
      </div>

      {r ? (
        <div className="grid grid-cols-2 gap-2 text-xs sm:grid-cols-4">
          <div className="rounded border border-[var(--ls-border)] bg-[var(--ls-surface-subtle)] px-2.5 py-1.5">
            <div className="text-[10px] text-[var(--ls-muted)]">Integration</div>
            <div className="font-medium text-[var(--ls-ink)]">{r.integration_enabled ? 'Enabled' : 'Disabled'}</div>
          </div>
          <div className="rounded border border-[var(--ls-border)] bg-[var(--ls-surface-subtle)] px-2.5 py-1.5">
            <div className="text-[10px] text-[var(--ls-muted)]">Live Calls</div>
            <div className="font-medium text-[var(--ls-ink)]">{r.live_calls_enabled ? 'Live' : 'Off'}</div>
          </div>
          <div className="rounded border border-[var(--ls-border)] bg-[var(--ls-surface-subtle)] px-2.5 py-1.5">
            <div className="text-[10px] text-[var(--ls-muted)]">Budget Used</div>
            <div className="font-mono font-medium text-[var(--ls-ink)]">
              {r.budget_used_today} / {r.daily_call_cap}
            </div>
          </div>
          <div className="rounded border border-[var(--ls-border)] bg-[var(--ls-surface-subtle)] px-2.5 py-1.5">
            <div className="text-[10px] text-[var(--ls-muted)]">Unknown Blocked</div>
            <div className="font-mono font-medium text-[var(--ls-ink)]">{r.unknown_blocked}</div>
          </div>
        </div>
      ) : null}

      {error ? (
        <p role="alert" className="text-xs text-[var(--ls-state-danger-fg)]">
          {error}
        </p>
      ) : !ops || ops.events.length === 0 ? (
        <p className="text-xs text-[var(--ls-muted)]">No persisted voice events recorded for this scope.</p>
      ) : (
        <ul className="divide-y divide-[var(--ls-divider)]">
          {ops.events.map((ev) => (
            <li key={ev.event_id} className="flex items-center justify-between gap-3 py-1.5 text-xs">
              <div className="min-w-0">
                <span className="font-mono text-[11px] text-[var(--ls-ink)]">{ev.kind}</span>
                {ev.case_ref ? (
                  <span className="ml-2 font-mono text-[10px] text-[var(--ls-brand)]">{ev.case_ref}</span>
                ) : null}
                {ev.detail ? (
                  <p className="truncate text-[11px] text-[var(--ls-muted)]">{ev.detail}</p>
                ) : null}
              </div>
              <span className="shrink-0 rounded border border-[var(--ls-border)] bg-[var(--ls-surface-subtle)] px-1.5 py-0.5 font-mono text-[10px] text-[var(--ls-ink-secondary)]">
                {ev.outcome}
              </span>
            </li>
          ))}
        </ul>
      )}
    </section>
  )
}
