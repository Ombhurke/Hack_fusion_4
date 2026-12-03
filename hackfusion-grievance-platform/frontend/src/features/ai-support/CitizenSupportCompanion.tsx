import React, { useEffect, useMemo, useRef, useState } from 'react'
import { clearActiveHighlight, executeDynamicGuideAction } from './dynamicGuideEngine'
import { resolveCurrentPageMetadata } from './pageContext'
import { captureSafePageObservation, observeLivePage } from './pageObserver'
import { navigateSpa } from './tourEngine'
import { createHandsFreeVoiceAgent, type HandsFreeVoiceHandle } from './voiceAgent'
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
  PrefilledGrievanceDraft,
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
  grievanceDraft?: PrefilledGrievanceDraft | null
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
  const voiceHandleRef = useRef<HandsFreeVoiceHandle | null>(null)
  const audioPlayerRef = useRef<HTMLAudioElement | null>(null)
  const [voiceStatus, setVoiceStatus] = useState<'idle' | 'initializing' | 'listening' | 'speaking'>(
    'idle',
  )
  const idCounterRef = useRef(0)
  const nextId = (prefix: string) => {
    idCounterRef.current += 1
    return `${prefix}-${idCounterRef.current}`
  }

  const [locationState, setLocationState] = useState(() => ({
    pathname: typeof window !== 'undefined' ? window.location.pathname : '/',
    search: typeof window !== 'undefined' ? window.location.search : '',
  }))
  useEffect(() => {
    if (typeof window === 'undefined') return
    const sync = () =>
      setLocationState({
        pathname: window.location.pathname,
        search: window.location.search,
      })
    window.addEventListener('popstate', sync)
    return () => window.removeEventListener('popstate', sync)
  }, [])
  const { pathname, search } = locationState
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
          const savedGuidance = res.conversation_state?.guidance_state
          if (
            savedGuidance &&
            ['GUIDING', 'WAITING_FOR_USER', 'REPLANNING', 'PAUSED'].includes(savedGuidance.status)
          ) {
            setGuidanceState(savedGuidance)
          }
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

  const ensureSession = async (
    forceNew = false,
  ): Promise<{ sid: string; tok: string | null }> => {
    if (sessionId && !forceNew) {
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

  const handleGuidanceControl = React.useCallback(
    async (action: 'pause' | 'resume' | 'cancel' | 'clear') => {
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
        setGuidanceState(null)
      }
    },
    [sessionId, authToken, anonToken],
  )

  const activeHighlightedTargetRef = useRef<string | null>(null)
  const pendingClickSyncRef = useRef(false)
  const runGuideActionRef = useRef<
    (
      action: NonNullable<Awaited<ReturnType<typeof sendSupportMessage>>['dynamic_guide_action']>,
      activeSid: string | null,
      activeTok: string | null,
    ) => void
  >(() => {})

  const speakStepHint = React.useCallback(
    (text: string) => {
      if (!recording || typeof window === 'undefined' || !('speechSynthesis' in window)) return
      try {
        window.speechSynthesis.cancel()
        const utter = new SpeechSynthesisUtterance(text)
        utter.lang = locale === 'hi' ? 'hi-IN' : locale === 'mr' ? 'mr-IN' : 'en-IN'
        window.speechSynthesis.speak(utter)
      } catch {
        // Ignore TTS fallback errors
      }
    },
    [recording, locale],
  )

  const runGuideAction = React.useCallback(
    (
      action: NonNullable<Awaited<ReturnType<typeof sendSupportMessage>>['dynamic_guide_action']>,
      activeSid: string | null,
      activeTok: string | null,
    ) => {
      if (
        action.action === 'clear_highlight' ||
        action.action === 'stop' ||
        action.action === 'complete'
      ) {
        activeHighlightedTargetRef.current = null
      } else if (action.target_id) {
        activeHighlightedTargetRef.current = action.target_id
      }
      void executeDynamicGuideAction(action, {
        onClear: () => {
          activeHighlightedTargetRef.current = null
          setGuidanceState(null)
        },
        onExitGuideMode: () => {
          activeHighlightedTargetRef.current = null
          void handleGuidanceControl('cancel')
        },
        onTargetClick: (targetId) => {
          if (!activeSid) return
          pendingClickSyncRef.current = true
          activeHighlightedTargetRef.current = null
          setGuidanceState((prev) =>
            prev ? { ...prev, status: 'GUIDING', highlighted_target: null } : prev,
          )
          window.setTimeout(() => {
            const obs = captureSafePageObservation()
            void observeGuidanceProgress(
              activeSid,
              obs,
              authToken,
              activeTok,
              `clicked:${targetId}`,
            )
              .then((res) => {
                setGuidanceState(res.guidance_state)
                if (res.dynamic_guide_action) {
                  if (res.dynamic_guide_action.action === 'complete') {
                    const doneMsg = res.dynamic_guide_action.explanation || 'Guided steps completed.'
                    setMessages((prev) => [
                      ...prev,
                      {
                        id: nextId('gdone'),
                        role: 'assistant',
                        content: doneMsg,
                      },
                    ])
                    speakStepHint(doneMsg)
                  } else if (res.dynamic_guide_action.action !== 'stop') {
                    const msgText = `Good! Next: ${res.dynamic_guide_action.explanation}`
                    setMessages((prev) => [
                      ...prev,
                      {
                        id: nextId('gstep'),
                        role: 'assistant',
                        content: msgText,
                      },
                    ])
                    speakStepHint(msgText)
                  }
                  runGuideActionRef.current(res.dynamic_guide_action, activeSid, activeTok)
                }
              })
              .catch(() => {
                // Keep state ready for observer sync on next DOM frame
              })
              .finally(() => {
                pendingClickSyncRef.current = false
              })
          }, 450)
        },
      })
    },
    [authToken, handleGuidanceControl, speakStepHint],
  )

  useEffect(() => {
    runGuideActionRef.current = runGuideAction
  }, [runGuideAction])

  const handleSend = async (textToSend?: string) => {
    const trimmed = (textToSend ?? input).trim()
    if (!trimmed || loading) return
    if (!textToSend) setInput('')

    const userId = nextId('u')
    setMessages((prev) => [...prev, { id: userId, role: 'citizen', content: trimmed }])
    setLoading(true)

    try {
      const { sid, tok } = await ensureSession()
      let activeSid = sid
      let activeTok = tok
      const liveObs = captureSafePageObservation()
      let resp: Awaited<ReturnType<typeof sendSupportMessage>>
      try {
        resp = await sendSupportMessage(
          sid,
          trimmed,
          locale,
          pageMeta.context,
          authToken,
          tok,
          liveObs,
        )
      } catch (err) {
        const msg = err instanceof Error ? err.message.toLowerCase() : ''
        if (msg.includes('404') || msg.includes('not found') || msg.includes('session_not_found')) {
          const fresh = await ensureSession(true)
          activeSid = fresh.sid
          activeTok = fresh.tok
          resp = await sendSupportMessage(
            fresh.sid,
            trimmed,
            locale,
            pageMeta.context,
            authToken,
            fresh.tok,
            liveObs,
          )
        } else {
          throw err
        }
      }
      if (resp.guidance_state) {
        setGuidanceState(resp.guidance_state)
      }
      if (resp.dynamic_guide_action) {
        runGuideAction(resp.dynamic_guide_action, activeSid, activeTok)
      }
      setMessages((prev) => [
        ...prev,
        {
          id: resp.message_id,
          role: 'assistant',
          content: resp.reply,
          intent: resp.intent,
          citations: resp.citations,
          suggestedActions: resp.suggested_actions,
          grievanceDraft: resp.grievance_draft,
          errorRetryText: resp.error?.retryable ? trimmed : undefined,
          providerLabel: resp.provider_used
            ? `${resp.provider_used}${resp.fallback_used ? ' (local fallback)' : ''}`
            : undefined,
        },
      ])
    } catch (err) {
      const detail = err instanceof Error && err.message.trim() ? ` (${err.message.trim()})` : ''
      setMessages((prev) => [
        ...prev,
        {
          id: nextId('err'),
          role: 'assistant',
          content: `Unable to reach the support service right now${detail}. Please retry or use the navigation menu.`,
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

  const processVoiceBlob = async (blob: Blob) => {
    setLoading(true)
    try {
      const { sid, tok } = await ensureSession()
      let activeSid = sid
      let activeTok = tok
      const liveObs = captureSafePageObservation()
      let voiceRes: Awaited<ReturnType<typeof sendVoiceTurn>>
      try {
        voiceRes = await sendVoiceTurn(
          sid,
          { audioBlob: blob, pageObservation: liveObs },
          authToken,
          tok,
        )
      } catch (err) {
        const msg = err instanceof Error ? err.message.toLowerCase() : ''
        if (msg.includes('404') || msg.includes('not found') || msg.includes('session_not_found')) {
          const fresh = await ensureSession(true)
          activeSid = fresh.sid
          activeTok = fresh.tok
          voiceRes = await sendVoiceTurn(
            fresh.sid,
            { audioBlob: blob, pageObservation: liveObs },
            authToken,
            fresh.tok,
          )
        } else {
          throw err
        }
      }
      if (!voiceRes.transcript && !voiceRes.assistant_reply) {
        return
      }
      if (voiceRes.needs_confirmation && voiceRes.transcript) {
        setInput(voiceRes.transcript)
      }
      if (voiceRes.transcript) {
        setMessages((prev) => [
          ...prev,
          { id: nextId('vu'), role: 'citizen', content: voiceRes.transcript },
        ])
      }
      if (voiceRes.guidance_state) {
        setGuidanceState(voiceRes.guidance_state)
      }
      if (voiceRes.dynamic_guide_action) {
        runGuideAction(voiceRes.dynamic_guide_action, activeSid, activeTok)
      }
      if (voiceRes.assistant_reply) {
        setMessages((prev) => [
          ...prev,
          {
            id: nextId('va'),
            role: 'assistant',
            content: voiceRes.assistant_reply,
            intent: voiceRes.intent,
            suggestedActions: voiceRes.suggested_actions,
            grievanceDraft: voiceRes.grievance_draft,
          },
        ])
      }
      if (voiceRes.audio_base64 && voiceRes.audio_content_type) {
        setAudioUrl(`data:${voiceRes.audio_content_type};base64,${voiceRes.audio_base64}`)
      } else if (
        voiceRes.assistant_reply &&
        typeof window !== 'undefined' &&
        'speechSynthesis' in window
      ) {
        try {
          window.speechSynthesis.cancel()
          const utter = new SpeechSynthesisUtterance(voiceRes.assistant_reply)
          utter.lang = locale === 'hi' ? 'hi-IN' : locale === 'mr' ? 'mr-IN' : 'en-IN'
          window.speechSynthesis.speak(utter)
        } catch {
          // Ignore speechSynthesis fallback errors
        }
      }
    } catch (err) {
      const detail = err instanceof Error && err.message.trim() ? ` (${err.message.trim()})` : ''
      setMessages((prev) => [
        ...prev,
        {
          id: nextId('verr'),
          role: 'assistant',
          content: `Voice request could not be completed${detail}. You can continue typing below.`,
        },
      ])
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => {
    if (!audioUrl || !audioPlayerRef.current) return
    audioPlayerRef.current.load()
    void audioPlayerRef.current.play().catch(() => {
      // Autoplay may be blocked if user hasn't interacted yet
    })
  }, [audioUrl])

  useEffect(() => {
    return () => {
      if (voiceHandleRef.current) {
        void voiceHandleRef.current.destroy()
        voiceHandleRef.current = null
      }
    }
  }, [])

  const handleToggleVoice = async () => {
    if (voiceHandleRef.current) {
      await voiceHandleRef.current.destroy()
      voiceHandleRef.current = null
      setRecording(false)
      setVoiceStatus('idle')
      audioPlayerRef.current?.pause()
      return
    }
    if (recording && mediaRecorderRef.current) {
      mediaRecorderRef.current.stop()
      setRecording(false)
      setVoiceStatus('idle')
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
      const handle = await createHandsFreeVoiceAgent({
        onStatusChange: (st) => {
          setVoiceStatus(st === 'error' ? 'idle' : st)
        },
        onUserSpeechStart: () => {
          if (audioPlayerRef.current && !audioPlayerRef.current.paused) {
            audioPlayerRef.current.pause()
          }
        },
        onUserUtterance: async (wavBlob) => {
          await processVoiceBlob(wavBlob)
        },
      })
      voiceHandleRef.current = handle
      setRecording(true)
      return
    } catch {
      try {
        const stream = await navigator.mediaDevices.getUserMedia({
          audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true },
        })
        const recorder = new MediaRecorder(stream)
        chunksRef.current = []
        recorder.ondataavailable = (e) => {
          if (e.data.size > 0) chunksRef.current.push(e.data)
        }
        recorder.onstop = async () => {
          stream.getTracks().forEach((t) => t.stop())
          const blob = new Blob(chunksRef.current, { type: 'audio/webm' })
          await processVoiceBlob(blob)
        }
        mediaRecorderRef.current = recorder
        recorder.start()
        setRecording(true)
        setVoiceStatus('listening')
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
    navigateSpa(route)
  }

  const guidanceStatus = guidanceState?.status ?? null
  useEffect(() => {
    if (
      !sessionId ||
      !guidanceStatus ||
      !['GUIDING', 'WAITING_FOR_USER', 'REPLANNING'].includes(guidanceStatus)
    ) {
      return
    }
    const handleObservationResult = (res: Awaited<ReturnType<typeof observeGuidanceProgress>>) => {
      setGuidanceState(res.guidance_state)
      const nextAct = res.dynamic_guide_action
      if (!nextAct) return
      const isTerminal =
        nextAct.action === 'complete' ||
        nextAct.action === 'stop' ||
        nextAct.action === 'clear_highlight'
      if (!isTerminal && nextAct.target_id && nextAct.target_id === activeHighlightedTargetRef.current) {
        return
      }
      if (nextAct.action === 'complete') {
        const doneMsg = nextAct.explanation || 'Guided steps completed.'
        setMessages((prev) => [
          ...prev,
          {
            id: nextId('gdone'),
            role: 'assistant',
            content: doneMsg,
          },
        ])
        speakStepHint(doneMsg)
      } else if (!isTerminal && nextAct.target_id) {
        const msgText = `Next: ${nextAct.explanation}`
        setMessages((prev) => [
          ...prev,
          {
            id: nextId('gstep'),
            role: 'assistant',
            content: msgText,
          },
        ])
        speakStepHint(msgText)
      }
      runGuideActionRef.current(nextAct, sessionId, anonToken)
    }
    const syncGuidance = () => {
      if (pendingClickSyncRef.current) return
      const obs = captureSafePageObservation()
      void observeGuidanceProgress(sessionId, obs, authToken, anonToken)
        .then(handleObservationResult)
        .catch(() => {
          // Ignore transient observer sync failures
        })
    }
    const routeTimer = window.setTimeout(syncGuidance, 500)
    const replanPoll =
      guidanceStatus === 'REPLANNING'
        ? window.setInterval(() => {
            if (!pendingClickSyncRef.current) syncGuidance()
          }, 750)
        : null
    const stopObserver = observeLivePage((obs) => {
      if (pendingClickSyncRef.current) return
      void observeGuidanceProgress(sessionId, obs, authToken, anonToken)
        .then(handleObservationResult)
        .catch(() => {
          // Ignore transient observer sync failures
        })
    }, 300)
    return () => {
      window.clearTimeout(routeTimer)
      if (replanPoll !== null) window.clearInterval(replanPoll)
      stopObserver()
    }
  }, [sessionId, guidanceStatus, authToken, anonToken, pathname, search, speakStepHint])

  return (
    <div
      data-support-companion-root="true"
      className="fixed bottom-5 right-5 z-40 flex flex-col items-end gap-2"
    >
      {isOpen && (
        <section
          aria-label="LokSuno Citizen Support Companion"
          className="flex w-[calc(100vw-2rem)] max-h-[78vh] flex-col overflow-hidden rounded-xl border border-[#166534]/25 bg-[var(--ls-surface)] shadow-xl sm:w-[390px]"
        >
          {/* Header */}
          <header className="flex items-center justify-between border-b border-[var(--ls-border)] bg-[#14532d] px-4 py-3 text-white">
            <div className="flex items-center gap-2.5">
              <span className="flex h-8 w-8 items-center justify-center rounded-lg bg-[#166534] border border-white/20">
                <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" className="h-4 w-4" aria-hidden="true">
                  <path d="M12 3a7 7 0 0 1 7 7v4a3 3 0 0 1-3 3h-1l-3 3-3-3H8a3 3 0 0 1-3-3v-4a7 7 0 0 1 7-7Z" />
                  <circle cx="9.5" cy="10.5" r="1" fill="currentColor" />
                  <circle cx="14.5" cy="10.5" r="1" fill="currentColor" />
                </svg>
              </span>
              <div>
                <h2 className="text-sm font-semibold leading-tight">LokSuno Sahayak</h2>
                <p className="text-[11px] text-emerald-100/90">{pageMeta.context.page_title}</p>
              </div>
            </div>

            <div className="flex items-center gap-1.5">
              <select
                aria-label="Assistant language"
                value={locale}
                onChange={(e) => setLocale(e.target.value as SupportedLocale)}
                className="rounded border border-white/25 bg-[#166534] px-1.5 py-1 text-xs text-white"
              >
                <option value="en">EN</option>
                <option value="hi">HI</option>
                <option value="mr">MR</option>
              </select>
              <button
                type="button"
                onClick={handleNewConversation}
                title="New conversation"
                className="rounded px-2 py-1 text-xs text-emerald-100 hover:bg-white/10"
              >
                New
              </button>
              <button
                type="button"
                onClick={() => setIsOpen(false)}
                aria-label="Minimise assistant"
                className="rounded px-2 py-1 text-xs text-emerald-100 hover:bg-white/10"
              >
                _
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
              <div className="flex flex-wrap gap-1.5 border-b border-[var(--ls-border)] bg-[#f0fdf4]/70 px-3 py-2">
                {pageMeta.quickActions.map((qa) => (
                  <button
                    key={qa.id}
                    type="button"
                    onClick={() => void handleSend(qa.prompt)}
                    className="rounded-full border border-[#166534]/25 bg-white px-2.5 py-1 text-[11px] font-medium text-[#14532d] hover:bg-[#dcfce7]"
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
                    <span className="font-semibold">
                      Guide Mode ({guidanceState.status.toLowerCase().replace(/_/g, ' ')})
                    </span>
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
                        className="rounded border border-red-300 bg-white px-2 py-0.5 font-semibold text-red-700 hover:bg-red-50"
                      >
                        Exit Guide Mode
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

                    {m.grievanceDraft && (
                      <button
                        type="button"
                        onClick={() => {
                          if (typeof window !== 'undefined') {
                            window.sessionStorage.setItem(
                              'loksuno_ai_prefill_grievance_v1',
                              JSON.stringify(m.grievanceDraft),
                            )
                            window.dispatchEvent(
                              new CustomEvent('loksuno:ai-prefill-grievance', {
                                detail: m.grievanceDraft,
                              }),
                            )
                          }
                          navigateSafe('/portal?view=new_grievance')
                          void executeDynamicGuideAction({
                            action: 'highlight_element',
                            target_id: 'citizen.grievance.submit',
                            explanation:
                              'Your grievance details are prefilled. Review them, confirm location if needed, and click Submit.',
                            expected_outcome: 'Grievance is submitted.',
                            language: locale,
                            candidate_targets: [],
                          })
                        }}
                        className="rounded border border-[#15803d] bg-[#15803d] px-2.5 py-1 text-[11px] font-semibold text-white hover:bg-[#166534]"
                      >
                        Open Prefilled Grievance Form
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
                  <audio ref={audioPlayerRef} autoPlay controls src={audioUrl} className="w-full h-8">
                    <track kind="captions" />
                  </audio>
                )}

                {voiceStatus !== 'idle' && (
                  <p className="text-[11px] font-medium text-[#15803d]">
                    {voiceStatus === 'initializing'
                      ? 'Loading human-voice noise filter...'
                      : voiceStatus === 'speaking'
                        ? 'Human voice detected — listening...'
                        : 'Hands-free Voice Agent active (listening for human voice)...'}
                  </p>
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
                    className="flex-1 rounded-md border border-[var(--ls-border)] px-2.5 py-1.5 text-xs focus:border-[#15803d] focus:outline-none"
                  />
                  <button
                    type="button"
                    onClick={() => void handleToggleVoice()}
                    aria-label={recording ? 'Stop voice agent' : 'Start hands-free voice agent'}
                    className={`rounded-md border px-2.5 py-1.5 text-xs font-medium ${
                      recording
                        ? 'border-red-600 bg-red-600 text-white'
                        : 'border-[var(--ls-border)] bg-white text-[var(--ls-ink)] hover:bg-stone-50'
                    }`}
                  >
                    {recording ? 'Stop Voice' : 'Voice'}
                  </button>
                  <button
                    type="submit"
                    disabled={loading || !input.trim()}
                    className="rounded-md bg-[#15803d] px-3 py-1.5 text-xs font-semibold text-white hover:bg-[#166534] disabled:opacity-50"
                  >
                    Send
                  </button>
                </form>

                <div className="flex items-center justify-between text-[11px] text-[var(--ls-muted)]">
                  <button
                    type="button"
                    onClick={() => setShowHandoff(true)}
                    className="font-medium text-[#15803d] hover:underline"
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
        className="flex items-center gap-2 rounded-full border border-[#166534]/30 bg-[#15803d] px-4 py-2.5 text-xs font-semibold text-white shadow-lg transition-colors hover:bg-[#166534] focus:outline-none focus:ring-2 focus:ring-[#15803d]/50"
      >
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" className="h-4 w-4" aria-hidden="true">
          <path d="M12 3a7 7 0 0 1 7 7v4a3 3 0 0 1-3 3h-1l-3 3-3-3H8a3 3 0 0 1-3-3v-4a7 7 0 0 1 7-7Z" />
        </svg>
        <span>{isOpen ? 'Minimise' : 'Ask Sahayak'}</span>
      </button>
    </div>
  )
}
