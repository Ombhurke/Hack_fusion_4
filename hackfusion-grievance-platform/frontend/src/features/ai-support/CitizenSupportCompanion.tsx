import React, { useEffect, useMemo, useRef, useState } from 'react'
import { clearActiveHighlight, executeDynamicGuideAction } from './dynamicGuideEngine'
import { resolveCurrentPageMetadata } from './pageContext'
import { captureSafePageObservation, observeLivePage } from './pageObserver'
import {
  cancelHandoffTicket,
  controlGuidanceSession,
  createSupportSession,
  observeGuidanceProgress,
  requestCallback,
  requestHumanHandoff,
  resumeSupportSession,
  sendSupportMessage,
  sendVoiceTurn,
} from './supportApi'
import type {
  CitationItem,
  GuidanceSessionState,
  HandoffTicketResponse,
  SuggestedAction,
  SupportedLocale,
} from './supportTypes'

interface ChatEntry {
  id: string
  role: 'citizen' | 'assistant'
  content: string
  intent?: string
  citations?: CitationItem[]
  suggestedActions?: SuggestedAction[]
  tourId?: string
  errorRetryText?: string
  providerLabel?: string
}

export interface CitizenSupportCompanionProps {
  authToken?: string | null
  initialLocale?: SupportedLocale
  onStartTour?: (tourId: string, locale: SupportedLocale) => void
  onNavigateRoute?: (route: string) => void
}

const SESSION_STORAGE_KEY = 'loksuno_ai_support_session_v1'

export const CitizenSupportCompanion: React.FC<CitizenSupportCompanionProps> = ({
  authToken = null,
  initialLocale = 'en',
  onStartTour,
  onNavigateRoute,
}) => {
  const [isOpen, setIsOpen] = useState(false)
  const [locale, setLocale] = useState<SupportedLocale>(initialLocale)
  const [sessionId, setSessionId] = useState<string | null>(null)
  const [anonToken, setAnonToken] = useState<string | null>(null)
  const [messages, setMessages] = useState<ChatEntry[]>([])
  const [input, setInput] = useState('')
  const [loading, setLoading] = useState(false)
  const [recording, setRecording] = useState(false)
  const [audioUrl, setAudioUrl] = useState<string | null>(null)

  // A06 Human Support / Callback state
  const [showHandoff, setShowHandoff] = useState(false)
  const [consentChecked, setConsentChecked] = useState(false)
  const [callbackPhone, setCallbackPhone] = useState('')
  const [callbackWindow, setCallbackWindow] = useState<
    'MORNING_9_12' | 'AFTERNOON_12_16' | 'EVENING_16_19' | 'ANYTIME'
  >('ANYTIME')
  const [activeTicket, setActiveTicket] = useState<HandoffTicketResponse | null>(null)
  const [handoffError, setHandoffError] = useState<string | null>(null)
  const [guidanceState, setGuidanceState] = useState<GuidanceSessionState | null>(null)

  const mediaRecorderRef = useRef<MediaRecorder | null>(null)
  const chunksRef = useRef<Blob[]>([])
  const idCounterRef = useRef(0)
  const nextId = (prefix: string) => {
    idCounterRef.current += 1
    return `${prefix}-${idCounterRef.current}`
  }

  const pathname = typeof window !== 'undefined' ? window.location.pathname : '/'
  const search = typeof window !== 'undefined' ? window.location.search : ''
  const pageMeta = useMemo(
    () => resolveCurrentPageMetadata(pathname, search, locale),
    [pathname, search, locale],
  )

  // Restore session on mount so minimize/reopen & page navigation preserve conversation
  useEffect(() => {
    let cancelled = false
    const raw =
      typeof window !== 'undefined' ? window.sessionStorage.getItem(SESSION_STORAGE_KEY) : null
    if (!raw) return
    try {
      const saved = JSON.parse(raw) as { sessionId: string; anonToken?: string | null }
      if (!saved.sessionId) return
      void resumeSupportSession(saved.sessionId, authToken, saved.anonToken)
        .then((res) => {
          if (cancelled) return
          setSessionId(res.session_id)
          setAnonToken(saved.anonToken ?? null)
          setLocale(res.preferred_language)
          setMessages(
            res.messages.map((m) => ({
              id: m.message_id,
              role: m.role === 'citizen' ? 'citizen' : 'assistant',
              content: m.content,
              citations: m.citations,
            })),
          )
        })
        .catch(() => {
          window.sessionStorage.removeItem(SESSION_STORAGE_KEY)
        })
    } catch {
      // Ignore malformed local storage
    }
    return () => {
      cancelled = true
    }
  }, [authToken])

  const ensureSession = async (): Promise<{ sid: string; tok: string | null }> => {
    if (sessionId) {
      return { sid: sessionId, tok: anonToken }
    }
    const created = await createSupportSession(locale, authToken)
    const tok = created.anonymous_session_token ?? null
    setSessionId(created.session_id)
    setAnonToken(tok)
    if (typeof window !== 'undefined') {
      window.sessionStorage.setItem(
        SESSION_STORAGE_KEY,
        JSON.stringify({ sessionId: created.session_id, anonToken: tok }),
      )
    }
    return { sid: created.session_id, tok }
  }

  const handleSend = async (textToSend?: string, tourHint?: string) => {
    const trimmed = (textToSend ?? input).trim()
    if (!trimmed || loading) return
    if (!textToSend) setInput('')

    const userId = nextId('u')
    setMessages((prev) => [...prev, { id: userId, role: 'citizen', content: trimmed }])
    setLoading(true)

    try {
      const { sid, tok } = await ensureSession()
      const liveObs = captureSafePageObservation()
      const resp = await sendSupportMessage(
        sid,
        trimmed,
        locale,
        pageMeta.context,
        authToken,
        tok,
        liveObs,
      )
      if (resp.guidance_state) {
        setGuidanceState(resp.guidance_state)
      }
      if (resp.dynamic_guide_action) {
        void executeDynamicGuideAction(resp.dynamic_guide_action, {
          onClear: () => setGuidanceState(null),
        })
      }
      const detectedTour =
        resp.guide_instruction?.tour_id ??
        tourHint ??
        (resp.intent === 'support.app_navigation' || resp.intent === 'support.submission_guidance'
          ? pageMeta.quickActions.find((q) => q.tourId)?.tourId
          : undefined)

      setMessages((prev) => [
        ...prev,
        {
          id: resp.message_id,
          role: 'assistant',
          content: resp.reply,
          intent: resp.intent,
          citations: resp.citations,
          suggestedActions: resp.suggested_actions,
          tourId: detectedTour,
          errorRetryText: resp.error?.retryable ? trimmed : undefined,
          providerLabel: resp.provider_used
            ? `${resp.provider_used}${resp.fallback_used ? ' (local fallback)' : ''}`
            : undefined,
        },
      ])
    } catch {
      setMessages((prev) => [
        ...prev,
        {
          id: nextId('err'),
          role: 'assistant',
          content:
            'Unable to reach the support service right now. You can retry or use the standard LokSuno navigation links.',
          errorRetryText: trimmed,
        },
      ])
    } finally {
      setLoading(false)
    }
  }

  const handleNewConversation = () => {
    setSessionId(null)
    setAnonToken(null)
    setMessages([])
    setActiveTicket(null)
    setShowHandoff(false)
    setAudioUrl(null)
    if (typeof window !== 'undefined') {
      window.sessionStorage.removeItem(SESSION_STORAGE_KEY)
    }
  }

  const handleToggleVoice = async () => {
    if (recording && mediaRecorderRef.current) {
      mediaRecorderRef.current.stop()
      setRecording(false)
      return
    }
    if (typeof navigator === 'undefined' || !navigator.mediaDevices?.getUserMedia) {
      setMessages((prev) => [
        ...prev,
        {
          id: nextId('mic'),
          role: 'assistant',
          content: 'Microphone access is unavailable in this browser. Please type your question.',
        },
      ])
      return
    }
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true })
      const recorder = new MediaRecorder(stream)
      chunksRef.current = []
      recorder.ondataavailable = (e) => {
        if (e.data.size > 0) chunksRef.current.push(e.data)
      }
      recorder.onstop = async () => {
        stream.getTracks().forEach((t) => t.stop())
        const blob = new Blob(chunksRef.current, { type: 'audio/webm' })
        setLoading(true)
        try {
          const { sid, tok } = await ensureSession()
          const voiceRes = await sendVoiceTurn(sid, { audioBlob: blob }, authToken, tok)
          if (voiceRes.transcript) {
            setMessages((prev) => [
              ...prev,
              { id: nextId('vu'), role: 'citizen', content: voiceRes.transcript },
            ])
          }
          setMessages((prev) => [
            ...prev,
            { id: nextId('va'), role: 'assistant', content: voiceRes.assistant_reply },
          ])
          if (voiceRes.audio_base64 && voiceRes.audio_content_type) {
            setAudioUrl(`data:${voiceRes.audio_content_type};base64,${voiceRes.audio_base64}`)
          }
        } catch {
          setMessages((prev) => [
            ...prev,
            {
              id: nextId('verr'),
              role: 'assistant',
              content:
                'Voice transcription is pending ElevenLabs activation or unavailable. Text support remains active.',
            },
          ])
        } finally {
          setLoading(false)
        }
      }
      mediaRecorderRef.current = recorder
      recorder.start()
      setRecording(true)
    } catch {
      setMessages((prev) => [
        ...prev,
        {
          id: nextId('mic-deny'),
          role: 'assistant',
          content: 'Microphone permission was declined. You can continue using text chat.',
        },
      ])
    }
  }

  const handleJoinHumanQueue = async () => {
    setHandoffError(null)
    if (!consentChecked) {
      setHandoffError('Please confirm consent to share your conversation summary.')
      return
    }
    try {
      const { sid, tok } = await ensureSession()
      const ticket = await requestHumanHandoff(
        {
          session_id: sid,
          consent_to_share_summary: true,
          preferred_language: locale,
          idempotency_key: nextId(`handoff-${sid}`),
        },
        authToken,
        tok,
      )
      setActiveTicket(ticket)
    } catch {
      setHandoffError('Unable to create support request right now.')
    }
  }

  const handleScheduleCallback = async () => {
    setHandoffError(null)
    if (!consentChecked) {
      setHandoffError('Please confirm consent to share your conversation summary.')
      return
    }
    if (callbackPhone.trim().length < 7) {
      setHandoffError('Please enter a valid contact number (at least 7 digits).')
      return
    }
    try {
      const { sid, tok } = await ensureSession()
      const ticket = await requestCallback(
        {
          session_id: sid,
          consent_to_share_summary: true,
          contact_phone_or_hint: callbackPhone.trim(),
          preferred_time_window: callbackWindow,
          preferred_language: locale,
          idempotency_key: nextId(`callback-${sid}`),
        },
        authToken,
        tok,
      )
      setActiveTicket(ticket)
    } catch {
      setHandoffError('Unable to schedule callback request right now.')
    }
  }

  const handleCancelTicket = async () => {
    if (!activeTicket) return
    try {
      const updated = await cancelHandoffTicket(activeTicket.ticket_id, authToken, anonToken)
      setActiveTicket(updated)
    } catch {
      setHandoffError('Unable to cancel ticket right now.')
    }
  }

  const navigateSafe = (route: string) => {
    if (onNavigateRoute) {
      onNavigateRoute(route)
      return
    }
    if (typeof window !== 'undefined') {
      window.location.assign(route)
    }
  }

  useEffect(() => {
    if (
      !sessionId ||
      !guidanceState ||
      !['GUIDING', 'WAITING_FOR_USER', 'REPLANNING'].includes(guidanceState.status)
    ) {
      return
    }
    return observeLivePage((obs) => {
      void observeGuidanceProgress(sessionId, obs, authToken, anonToken)
        .then((res) => {
          setGuidanceState(res.guidance_state)
          if (res.dynamic_guide_action) {
            void executeDynamicGuideAction(res.dynamic_guide_action)
          }
        })
        .catch(() => {
          // Ignore transient observer sync failures
        })
    }, 250)
  }, [sessionId, guidanceState, authToken, anonToken])

  const handleGuidanceControl = async (action: 'pause' | 'resume' | 'cancel' | 'clear') => {
    if (action === 'clear' || action === 'cancel') {
      clearActiveHighlight()
    }
    if (!sessionId) {
      setGuidanceState(null)
      return
    }
    try {
      const next = await controlGuidanceSession(sessionId, action, authToken, anonToken)
      setGuidanceState(next)
    } catch {
      // Ignore control errors
    }
  }

  return (
    <div
      data-support-companion-root="true"
      className="fixed bottom-5 right-5 z-40 flex flex-col items-end gap-2"
    >
      {isOpen && (
        <section
          aria-label="LokSuno Citizen Support Companion"
          className="flex w-[calc(100vw-2rem)] max-h-[78vh] flex-col overflow-hidden rounded-2xl border border-[#e5e5e5] bg-white shadow-2xl sm:w-[396px]"
        >
          {/* Header */}
          <header className="flex items-center justify-between border-b border-[#fca311]/30 bg-[#14213d] px-4 py-3.5 text-white">
            <div className="flex items-center gap-2.5">
              <span className="flex h-8 w-8 items-center justify-center rounded-lg bg-[#fca311] text-[#000000] shadow-xs">
                <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" className="h-4 w-4" aria-hidden="true">
                  <path d="M12 3a7 7 0 0 1 7 7v4a3 3 0 0 1-3 3h-1l-3 3-3-3H8a3 3 0 0 1-3-3v-4a7 7 0 0 1 7-7Z" />
                  <circle cx="9.5" cy="10.5" r="1" fill="currentColor" />
                  <circle cx="14.5" cy="10.5" r="1" fill="currentColor" />
                </svg>
              </span>
              <div>
                <h2 className="text-sm font-semibold tracking-tight leading-tight">LokSuno Sahayak</h2>
                <p className="text-[11px] text-[#e5e5e5]/85">{pageMeta.context.page_title}</p>
              </div>
            </div>

            <div className="flex items-center gap-1.5">
              <select
                aria-label="Assistant language"
                value={locale}
                onChange={(e) => setLocale(e.target.value as SupportedLocale)}
                className="rounded-md border border-white/20 bg-[#1f325c] px-1.5 py-1 text-xs font-medium text-white focus:border-[#fca311] focus:outline-none"
              >
                <option value="en">EN</option>
                <option value="hi">HI</option>
                <option value="mr">MR</option>
              </select>
              <button
                type="button"
                onClick={handleNewConversation}
                title="New conversation"
                className="rounded-md px-2 py-1 text-xs font-medium text-[#e5e5e5] hover:bg-white/10 hover:text-[#fca311] transition"
              >
                New
              </button>
              <button
                type="button"
                onClick={() => setIsOpen(false)}
                aria-label="Minimise assistant"
                className="inline-flex h-7 w-7 items-center justify-center rounded-md text-[#e5e5e5] hover:bg-white/10 hover:text-white transition"
              >
                <svg viewBox="0 0 20 20" className="h-4 w-4" fill="currentColor" aria-hidden="true">
                  <path fillRule="evenodd" d="M4 10a.75.75 0 0 1 .75-.75h10.5a.75.75 0 0 1 0 1.5H4.75A.75.75 0 0 1 4 10Z" clipRule="evenodd" />
                </svg>
              </button>
            </div>
          </header>

          {/* Body: either Human Support view or Chat view */}
          {showHandoff ? (
            <div className="flex-1 space-y-3 overflow-y-auto p-4 text-xs text-[var(--ls-ink)]">
              <div className="flex items-center justify-between">
                <h3 className="text-sm font-semibold text-[#14532d]">Human Support & Callback</h3>
                <button
                  type="button"
                  onClick={() => setShowHandoff(false)}
                  className="rounded border border-[var(--ls-border)] px-2 py-1 text-xs hover:bg-stone-100"
                >
                  Back to AI
                </button>
              </div>

              {activeTicket ? (
                <div className="space-y-2 rounded-lg border border-[#166534]/25 bg-[#f0fdf4] p-3">
                  <p className="font-semibold text-[#14532d]">
                    Status: {activeTicket.status}
                  </p>
                  <p className="text-[var(--ls-muted)]">{activeTicket.honest_status_note}</p>
                  <p className="text-[11px] text-[var(--ls-muted)]">
                    Ticket: {activeTicket.ticket_id}
                  </p>
                  {activeTicket.status !== 'CANCELLED' && (
                    <button
                      type="button"
                      onClick={handleCancelTicket}
                      className="rounded border border-red-300 bg-white px-2.5 py-1 text-xs font-medium text-red-700 hover:bg-red-50"
                    >
                      Cancel Request
                    </button>
                  )}
                </div>
              ) : (
                <div className="space-y-3">
                  <label className="flex items-start gap-2 rounded border border-[var(--ls-border)] bg-stone-50 p-2.5">
                    <input
                      type="checkbox"
                      checked={consentChecked}
                      onChange={(e) => setConsentChecked(e.target.checked)}
                      className="mt-0.5"
                    />
                    <span>
                      I consent to sharing a non-sensitive summary of this conversation with an
                      authorised LokSuno support representative.
                    </span>
                  </label>

                  <button
                    type="button"
                    onClick={handleJoinHumanQueue}
                    className="w-full rounded-md bg-[#15803d] px-3 py-2 text-xs font-semibold text-white hover:bg-[#166534]"
                  >
                    Join Human Support Queue
                  </button>

                  <div className="border-t border-[var(--ls-border)] pt-3 space-y-2">
                    <p className="font-semibold">Or request a callback</p>
                    <input
                      type="tel"
                      value={callbackPhone}
                      onChange={(e) => setCallbackPhone(e.target.value)}
                      placeholder="Phone number (7-20 digits)"
                      className="w-full rounded border border-[var(--ls-border)] px-2.5 py-1.5 text-xs"
                    />
                    <select
                      aria-label="Preferred callback window"
                      value={callbackWindow}
                      onChange={(e) =>
                        setCallbackWindow(
                          e.target.value as
                            | 'MORNING_9_12'
                            | 'AFTERNOON_12_16'
                            | 'EVENING_16_19'
                            | 'ANYTIME',
                        )
                      }
                      className="w-full rounded border border-[var(--ls-border)] px-2.5 py-1.5 text-xs"
                    >
                      <option value="ANYTIME">Anytime</option>
                      <option value="MORNING_9_12">Morning (9 AM - 12 PM)</option>
                      <option value="AFTERNOON_12_16">Afternoon (12 PM - 4 PM)</option>
                      <option value="EVENING_16_19">Evening (4 PM - 7 PM)</option>
                    </select>
                    <button
                      type="button"
                      onClick={handleScheduleCallback}
                      className="w-full rounded-md border border-[#15803d] bg-white px-3 py-2 text-xs font-semibold text-[#15803d] hover:bg-[#f0fdf4]"
                    >
                      Request Callback
                    </button>
                  </div>

                  {handoffError && <p className="text-xs text-red-700">{handoffError}</p>}
                </div>
              )}
            </div>
          ) : (
            <>
              {/* Contextual quick actions */}
              <div className="flex flex-wrap gap-1.5 border-b border-[#e5e5e5] bg-[#f5f5f5] px-3 py-2.5">
                {pageMeta.quickActions.map((qa) => (
                  <button
                    key={qa.id}
                    type="button"
                    onClick={() => void handleSend(qa.prompt, qa.tourId)}
                    className="rounded-full border border-[#e5e5e5] bg-white px-2.5 py-1 text-[11px] font-medium text-[#14213d] transition hover:border-[#fca311] hover:bg-[#fffbeb]"
                  >
                    {qa.label}
                  </button>
                ))}
              </div>

              {guidanceState &&
                ['GUIDING', 'WAITING_FOR_USER', 'PAUSED', 'REPLANNING', 'VERIFYING'].includes(
                  guidanceState.status,
                ) && (
                  <div className="flex items-center justify-between border-b border-[var(--ls-border)] bg-emerald-50 px-3 py-1.5 text-[11px] text-[#14532d]">
                    <span>Guide: {guidanceState.status}</span>
                    <div className="flex items-center gap-1.5">
                      {guidanceState.status === 'PAUSED' ? (
                        <button
                          type="button"
                          onClick={() => void handleGuidanceControl('resume')}
                          className="rounded border border-[#15803d] bg-white px-2 py-0.5 font-medium"
                        >
                          Resume
                        </button>
                      ) : (
                        <button
                          type="button"
                          onClick={() => void handleGuidanceControl('pause')}
                          className="rounded border border-[var(--ls-border)] bg-white px-2 py-0.5 font-medium"
                        >
                          Pause
                        </button>
                      )}
                      <button
                        type="button"
                        onClick={() => void handleGuidanceControl('cancel')}
                        className="rounded border border-red-300 bg-white px-2 py-0.5 font-medium text-red-700"
                      >
                        Stop
                      </button>
                    </div>
                  </div>
                )}

              {/* Messages */}
              <div className="flex-1 space-y-3 overflow-y-auto p-3 text-xs">
                {messages.length === 0 && (
                  <p className="rounded-lg border border-[var(--ls-border)] bg-stone-50 p-3 text-[var(--ls-muted)]">
                    Ask in English, Hindi, or Marathi about filing a grievance, checking status,
                    departments, or navigating LokSuno.
                  </p>
                )}
                {messages.map((m) => (
                  <div
                    key={m.id}
                    className={`flex flex-col gap-1 ${
                      m.role === 'citizen' ? 'items-end' : 'items-start'
                    }`}
                  >
                    <div
                      className={`max-w-[88%] whitespace-pre-wrap rounded-lg px-3 py-2 leading-relaxed ${
                        m.role === 'citizen'
                          ? 'bg-[#15803d] text-white'
                          : 'border border-[var(--ls-border)] bg-stone-50 text-[var(--ls-ink)]'
                      }`}
                    >
                      {m.content}
                    </div>

                    {m.citations && m.citations.length > 0 && (
                      <div className="flex flex-wrap gap-1">
                        {m.citations.map((c) => (
                          <span
                            key={c.document_id}
                            className="rounded bg-emerald-50 px-2 py-0.5 text-[10px] text-[#166534] border border-emerald-200"
                          >
                            Source: {c.title}
                          </span>
                        ))}
                      </div>
                    )}

                    {m.suggestedActions && m.suggestedActions.length > 0 && (
                      <div className="flex flex-wrap gap-1">
                        {m.suggestedActions.map((act) => (
                          <button
                            key={act.topic_id}
                            type="button"
                            onClick={() => navigateSafe(act.route)}
                            className="rounded border border-[#166534]/30 bg-white px-2 py-0.5 text-[11px] font-medium text-[#14532d] hover:bg-[#f0fdf4]"
                          >
                            {act.label}
                          </button>
                        ))}
                      </div>
                    )}

                    {m.tourId && onStartTour && (
                      <button
                        type="button"
                        onClick={() => onStartTour(m.tourId!, locale)}
                        className="rounded border border-[#15803d] bg-[#f0fdf4] px-2.5 py-1 text-[11px] font-semibold text-[#14532d] hover:bg-[#dcfce7]"
                      >
                        Start Interactive Guide
                      </button>
                    )}

                    {m.intent === 'support.submission_guidance' && (
                      <button
                        type="button"
                        onClick={() =>
                          void handleSend(
                            'Please draft a clear grievance title, description, and suggested department for this issue so I can review and submit it.',
                          )
                        }
                        className="rounded border border-[#15803d]/40 bg-white px-2.5 py-1 text-[11px] font-medium text-[#14532d] hover:bg-[#f0fdf4]"
                      >
                        Draft grievance for this issue
                      </button>
                    )}

                    {m.errorRetryText && (
                      <button
                        type="button"
                        onClick={() => void handleSend(m.errorRetryText)}
                        className="text-[11px] font-medium text-[#15803d] underline"
                      >
                        Retry
                      </button>
                    )}

                    {m.providerLabel && (
                      <span className="text-[10px] text-[var(--ls-muted)]">
                        {m.providerLabel}
                      </span>
                    )}
                  </div>
                ))}

                {loading && (
                  <p className="text-[11px] italic text-[var(--ls-muted)]">
                    Processing your request...
                  </p>
                )}

                {audioUrl && (
                  <audio controls src={audioUrl} className="w-full h-8">
                    <track kind="captions" />
                  </audio>
                )}
              </div>

              {/* Footer input */}
              <div className="border-t border-[var(--ls-border)] bg-white p-2.5 space-y-2">
                <form
                  onSubmit={(e) => {
                    e.preventDefault()
                    void handleSend()
                  }}
                  className="flex items-center gap-1.5"
                >
                  <input
                    type="text"
                    value={input}
                    onChange={(e) => setInput(e.target.value)}
                    placeholder="Ask LokSuno Sahayak..."
                    className="flex-1 rounded-lg border border-[#e5e5e5] bg-[#f5f5f5] px-3 py-2 text-xs text-[#000000] placeholder:text-[#4b5563] focus:border-[#14213d] focus:bg-white focus:outline-none"
                  />
                  <button
                    type="button"
                    onClick={() => void handleToggleVoice()}
                    aria-label={recording ? 'Stop recording' : 'Voice input'}
                    className={`inline-flex h-8 w-8 items-center justify-center rounded-lg border text-xs font-medium transition ${
                      recording
                        ? 'border-red-600 bg-red-600 text-white'
                        : 'border-[#e5e5e5] bg-white text-[#14213d] hover:border-[#fca311] hover:bg-[#fffbeb]'
                    }`}
                  >
                    {recording ? (
                      <svg viewBox="0 0 20 20" className="h-3.5 w-3.5" fill="currentColor" aria-hidden="true">
                        <rect x="5" y="5" width="10" height="10" rx="1.5" />
                      </svg>
                    ) : (
                      <svg viewBox="0 0 20 20" className="h-4 w-4" fill="none" stroke="currentColor" strokeWidth="1.75" aria-hidden="true">
                        <rect x="7" y="2.5" width="6" height="9" rx="3" />
                        <path d="M4.5 9.5a5.5 5.5 0 0 0 11 0M10 15v2.5M7.5 17.5h5" strokeLinecap="round" />
                      </svg>
                    )}
                  </button>
                  <button
                    type="submit"
                    disabled={loading || !input.trim()}
                    className="rounded-lg bg-[#14213d] px-3.5 py-2 text-xs font-semibold text-white transition hover:bg-[#1f325c] disabled:opacity-45"
                  >
                    Send
                  </button>
                </form>

                <div className="flex items-center justify-between text-[11px] text-[#4b5563]">
                  <button
                    type="button"
                    onClick={() => setShowHandoff(true)}
                    className="font-medium text-[#14213d] underline decoration-[#fca311] underline-offset-2 hover:text-[#000000]"
                  >
                    Talk to a person / Callback
                  </button>
                  <span>Emergency: 112</span>
                </div>
              </div>
            </>
          )}
        </section>
      )}

      {/* Floating Launcher */}
      <button
        type="button"
        onClick={() => setIsOpen((prev) => !prev)}
        aria-label={isOpen ? 'Close LokSuno Support Assistant' : 'Open LokSuno Support Assistant'}
        className="group flex items-center gap-2.5 rounded-full border border-[#fca311]/50 bg-[#14213d] px-4 py-2.5 text-xs font-semibold text-white shadow-xl transition hover:-translate-y-0.5 hover:bg-[#1f325c] focus:outline-none focus:ring-2 focus:ring-[#fca311]"
      >
        <span className="flex h-5 w-5 items-center justify-center rounded-full bg-[#fca311] text-[#000000]">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" className="h-3.5 w-3.5" aria-hidden="true">
            <path d="M12 3a7 7 0 0 1 7 7v4a3 3 0 0 1-3 3h-1l-3 3-3-3H8a3 3 0 0 1-3-3v-4a7 7 0 0 1 7-7Z" />
          </svg>
        </span>
        <span>{isOpen ? 'Minimise' : 'Ask Sahayak'}</span>
      </button>
    </div>
  )
}
