import React, { useEffect, useRef, useState } from 'react'
import { FileEdit, MapPin, Mic, Paperclip, RotateCcw, Send, Square } from 'lucide-react'
import {
  createSahayakSession,
  reverseGeocode,
  sendSahayakMessage,
  sendSahayakVoiceTurn,
  type SahayakClientContext,
  type SahayakDraft,
  type SahayakSuggestedAction,
} from '../lib/api'
import { getStrings } from '../lib/i18n'
import type { CitizenProfile, LanguageCode } from '../types'

interface GpsFix {
  lat: number
  lng: number
  acc: number
  capturedAt: string
  address?: string | null
}

interface Msg {
  id: string
  role: 'citizen' | 'assistant'
  text: string
  clientAction?: 'none' | 'request_live_location' | 'prompt_evidence_upload' | 'prefill_grievance_form'
  draft?: SahayakDraft | null
  suggestedActions?: SahayakSuggestedAction[]
}

const CHAT_STORAGE_KEY = 'loksuno.mobile.sahayak_chat_v1'

interface StoredChatState {
  sessionId: string | null
  anonToken: string | null
  messages: Msg[]
}

// Detect when Sahayak asks the citizen for taluka/locality/address in EN/HI/MR
// even if the backend LLM didn't explicitly emit client_action="request_live_location".
const LOCATION_QUESTION_RE =
  /\b(taluka|locality|address|landmark|location|ward|area|which\s+place|where\s+is|grant\s+location|share\s+your\s+location)\b|तालुका|पत्ता|ठिकाण|परिसर|पता|इलाका|जगह|कहाँ|कहां|लोकेशन/i

function shouldShowLocationButton(msg: Msg, hasGps: boolean, gpsDenied: boolean): boolean {
  if (msg.role !== 'assistant' || hasGps || gpsDenied) return false
  if (msg.clientAction === 'request_live_location') return true
  if (msg.draft) return false
  // Show when the assistant asks a question referencing taluka/address/locality/location
  const looksLikeQuestion = msg.text.includes('?') || /please\s+(tell|share|provide|grant|enter)/i.test(msg.text)
  return looksLikeQuestion && LOCATION_QUESTION_RE.test(msg.text)
}

function getWelcomeMessage(locale: LanguageCode): Msg {
  return {
    id: 'welcome',
    role: 'assistant',
    text:
      locale === 'mr'
        ? 'नमस्कार. तक्रार नोंदवण्यासाठी, स्थिती तपासण्यासाठी किंवा तुमचे नागरी हक्क जाणून घेण्यासाठी विचारा.'
        : locale === 'hi'
          ? 'नमस्ते। शिकायत दर्ज करने, स्थिति जांचने या अपने नागरिक अधिकार जानने के लिए पूछें।'
          : 'Ask about filing a grievance, checking status, departments, or your civic rights under Indian and Maharashtra law.',
  }
}

function loadStoredChat(locale: LanguageCode): StoredChatState {
  try {
    const raw = localStorage.getItem(CHAT_STORAGE_KEY)
    if (raw) {
      const parsed = JSON.parse(raw) as Partial<StoredChatState>
      if (Array.isArray(parsed.messages) && parsed.messages.length > 0) {
        return {
          sessionId: typeof parsed.sessionId === 'string' ? parsed.sessionId : null,
          anonToken: typeof parsed.anonToken === 'string' ? parsed.anonToken : null,
          messages: parsed.messages.filter(
            (m): m is Msg =>
              Boolean(m) &&
              typeof m.id === 'string' &&
              (m.role === 'citizen' || m.role === 'assistant') &&
              typeof m.text === 'string',
          ),
        }
      }
    }
  } catch {
    // ignore storage errors
  }
  return { sessionId: null, anonToken: null, messages: [getWelcomeMessage(locale)] }
}

function getCurrentPositionWithFallback(): Promise<GeolocationPosition> {
  return new Promise((resolve, reject) => {
    if (!navigator.geolocation) {
      reject(new Error('GPS_UNSUPPORTED'))
      return
    }
    navigator.geolocation.getCurrentPosition(
      resolve,
      (firstErr) => {
        if (firstErr.code === 3 || firstErr.code === 2) {
          navigator.geolocation.getCurrentPosition(resolve, reject, {
            enableHighAccuracy: false,
            timeout: 12000,
            maximumAge: 60000,
          })
          return
        }
        reject(firstErr)
      },
      { enableHighAccuracy: true, timeout: 10000, maximumAge: 30000 },
    )
  })
}

function pickSupportedAudioMime(): string {
  if (typeof MediaRecorder === 'undefined') return ''
  const candidates = ['audio/webm;codecs=opus', 'audio/webm', 'audio/mp4', 'audio/ogg;codecs=opus', 'audio/ogg']
  for (const mime of candidates) {
    try {
      if (MediaRecorder.isTypeSupported(mime)) return mime
    } catch {
      // ignore
    }
  }
  return ''
}

function playBase64Audio(base64: string, contentType: string): void {
  try {
    const audio = new Audio(`data:${contentType || 'audio/mpeg'};base64,${base64}`)
    void audio.play().catch(() => {
      // Ignore autoplay restrictions cleanly
    })
  } catch {
    // ignore playback errors
  }
}

interface SahayakScreenProps {
  locale: LanguageCode
  profile?: CitizenProfile | null
  onApplyDraft?: (
    draft: SahayakDraft,
    gps?: { lat: number; lng: number; acc: number } | null,
    openReportTab?: boolean,
  ) => void
  onOpenReport?: () => void
}

export const SahayakScreen: React.FC<SahayakScreenProps> = ({
  locale,
  profile = null,
  onApplyDraft,
  onOpenReport,
}) => {
  const s = getStrings(locale)
  const [initial] = useState<StoredChatState>(() => loadStoredChat(locale))
  const [sessionId, setSessionId] = useState<string | null>(initial.sessionId)
  const [anonToken, setAnonToken] = useState<string | null>(initial.anonToken)
  const [messages, setMessages] = useState<Msg[]>(initial.messages)
  const [input, setInput] = useState('')
  const [busy, setBusy] = useState(false)
  const [locating, setLocating] = useState(false)
  const [recording, setRecording] = useState(false)
  const [lastGps, setLastGps] = useState<GpsFix | null>(null)
  const [gpsDenied, setGpsDenied] = useState(false)
  const mediaRecorderRef = useRef<MediaRecorder | null>(null)
  const mediaStreamRef = useRef<MediaStream | null>(null)
  const audioChunksRef = useRef<Blob[]>([])
  const endRef = useRef<HTMLDivElement | null>(null)

  useEffect(() => {
    try {
      const state: StoredChatState = {
        sessionId,
        anonToken,
        messages: messages.slice(-60),
      }
      localStorage.setItem(CHAT_STORAGE_KEY, JSON.stringify(state))
    } catch {
      // ignore quota/storage errors
    }
    endRef.current?.scrollIntoView({ behavior: 'smooth', block: 'end' })
  }, [sessionId, anonToken, messages])

  useEffect(() => {
    return () => {
      try {
        mediaStreamRef.current?.getTracks().forEach((t) => t.stop())
      } catch {
        // ignore
      }
    }
  }, [])

  const resetChat = () => {
    setSessionId(null)
    setAnonToken(null)
    setLastGps(null)
    setGpsDenied(false)
    setMessages([getWelcomeMessage(locale)])
    try {
      localStorage.removeItem(CHAT_STORAGE_KEY)
    } catch {
      // ignore
    }
  }

  const ensureSession = async () => {
    if (sessionId) return { id: sessionId, token: anonToken }
    const created = await createSahayakSession(locale)
    const token = created.anonymous_session_token ?? created.anonymous_token ?? null
    setSessionId(created.session_id)
    setAnonToken(token)
    return { id: created.session_id, token }
  }

  const buildBaseClientContext = (): SahayakClientContext => ({
    ...(profile?.home_jurisdiction_id
      ? {
          saved_jurisdiction_id: profile.home_jurisdiction_id,
          saved_taluka_name: profile.home_taluka_name ?? null,
          saved_locality: profile.home_locality ?? null,
          location_suggestion_source: 'saved_profile_suggestion' as const,
        }
      : { location_suggestion_source: 'none' as const }),
    ...(lastGps
      ? {
          gps_available: true,
          gps_latitude: lastGps.lat,
          gps_longitude: lastGps.lng,
          gps_accuracy_metres: lastGps.acc,
          gps_captured_at: lastGps.capturedAt,
          gps_address: lastGps.address ?? null,
        }
      : gpsDenied
        ? { gps_available: false }
        : {}),
  })

  const applyDraftFromResponse = (
    draft: SahayakDraft | null,
    contextOverride?: SahayakClientContext,
  ) => {
    if (!draft || !onApplyDraft) return
    const gpsArg = lastGps
      ? { lat: lastGps.lat, lng: lastGps.lng, acc: lastGps.acc }
      : contextOverride?.gps_latitude != null && contextOverride?.gps_longitude != null
        ? {
            lat: contextOverride.gps_latitude,
            lng: contextOverride.gps_longitude,
            acc: contextOverride.gps_accuracy_metres ?? 15,
          }
        : null
    onApplyDraft(draft, gpsArg, false)
  }

  const send = async (textOverride?: string, contextOverride?: SahayakClientContext) => {
    const text = (textOverride ?? input).trim()
    if (!text || busy) return
    setInput('')
    setMessages((prev) => [...prev, { id: `u_${Date.now()}`, role: 'citizen', text }])
    setBusy(true)
    try {
      const { id, token } = await ensureSession()
      const mergedContext: SahayakClientContext = {
        ...buildBaseClientContext(),
        ...(contextOverride ?? {}),
      }
      const res = await sendSahayakMessage(id, text, locale, token, mergedContext)
      const replyText =
        res.assistant_message?.content ||
        res.reply ||
        'I received your message. Could you share a bit more detail?'
      const draft = res.grievance_draft ?? null
      const clientAction = res.client_action ?? 'none'
      const suggestedActions = Array.isArray(res.suggested_actions) ? res.suggested_actions : []

      setMessages((prev) => [
        ...prev,
        {
          id: `a_${Date.now()}`,
          role: 'assistant',
          text: replyText,
          clientAction,
          draft,
          suggestedActions,
        },
      ])
      applyDraftFromResponse(draft, contextOverride)
    } catch (err) {
      setMessages((prev) => [
        ...prev,
        {
          id: `e_${Date.now()}`,
          role: 'assistant',
          text:
            err instanceof Error
              ? err.message
              : 'Sahayak is temporarily unreachable. Please retry.',
        },
      ])
    } finally {
      setBusy(false)
    }
  }

  const shareLiveLocation = async () => {
    if (locating || busy) return
    setLocating(true)
    try {
      const pos = await getCurrentPositionWithFallback()
      const lat = Number(pos.coords.latitude.toFixed(6))
      const lng = Number(pos.coords.longitude.toFixed(6))
      const acc = Math.round(pos.coords.accuracy || 15)
      const capturedAt = new Date().toISOString()

      let address: string | null = null
      let localityHint: string | null = null
      try {
        const geo = await reverseGeocode(lat, lng, locale)
        if (geo.found && geo.result) {
          address = geo.result.display_address ?? null
          localityHint = geo.result.locality_hint ?? null
        }
      } catch {
        // reverse geocoding is optional; coordinates still work
      }

      const fix: GpsFix = { lat, lng, acc, capturedAt, address }
      setLastGps(fix)
      setGpsDenied(false)

      const userSummary = address
        ? `My live location is ${address} (GPS ${lat}, ${lng}).`
        : localityHint
          ? `My live location is near ${localityHint} (GPS ${lat}, ${lng}).`
          : `My live GPS location is ${lat}, ${lng} (±${acc}m).`

      await send(userSummary, {
        gps_available: true,
        gps_latitude: lat,
        gps_longitude: lng,
        gps_accuracy_metres: acc,
        gps_captured_at: capturedAt,
        gps_address: address,
      })
    } catch (err) {
      const geoErr = err as { code?: number; message?: string }
      const errCode =
        geoErr?.message === 'GPS_UNSUPPORTED'
          ? 'GPS_UNSUPPORTED'
          : geoErr?.code === 1
            ? 'PERMISSION_DENIED'
            : geoErr?.code === 3
              ? 'TIMEOUT'
              : 'POSITION_UNAVAILABLE'
      if (errCode === 'PERMISSION_DENIED') setGpsDenied(true)
      const humanMsg =
        errCode === 'PERMISSION_DENIED'
          ? 'Location permission was denied. Enable Location for LokSuno in Android Settings, or type your locality and taluka.'
          : errCode === 'TIMEOUT'
            ? 'GPS timed out. Move near a window / turn on device Location, or type your locality and taluka.'
            : 'Could not get live GPS location right now. You can type your locality and taluka instead.'

      setMessages((prev) => [
        ...prev,
        {
          id: `loc_err_${Date.now()}`,
          role: 'assistant',
          text: humanMsg,
        },
      ])
    } finally {
      setLocating(false)
    }
  }

  const submitVoiceBlob = async (blob: Blob) => {
    if (blob.size < 400) {
      setMessages((prev) => [
        ...prev,
        {
          id: `v_short_${Date.now()}`,
          role: 'assistant',
          text: 'Recording was too short. Tap the mic, speak your question, then tap stop.',
        },
      ])
      return
    }
    setBusy(true)
    try {
      const { id, token } = await ensureSession()
      const res = await sendSahayakVoiceTurn(id, blob, token, buildBaseClientContext())
      const transcript = (res.transcript || '').trim()
      const replyText =
        res.assistant_reply || 'I heard your message. Could you share a bit more detail?'
      const draft = res.grievance_draft ?? null
      const clientAction = res.client_action ?? 'none'
      const suggestedActions = Array.isArray(res.suggested_actions) ? res.suggested_actions : []

      setMessages((prev) => [
        ...prev,
        ...(transcript
          ? [{ id: `vu_${Date.now()}`, role: 'citizen' as const, text: transcript }]
          : []),
        {
          id: `va_${Date.now() + 1}`,
          role: 'assistant' as const,
          text: replyText,
          clientAction,
          draft,
          suggestedActions,
        },
      ])
      applyDraftFromResponse(draft)
      if (res.audio_base64 && res.tts_status === 'synthesized') {
        playBase64Audio(res.audio_base64, res.audio_content_type || 'audio/mpeg')
      }
    } catch (err) {
      setMessages((prev) => [
        ...prev,
        {
          id: `ve_${Date.now()}`,
          role: 'assistant',
          text:
            err instanceof Error
              ? `Voice failed: ${err.message}`
              : 'Voice could not be processed right now. Try typing instead.',
        },
      ])
    } finally {
      setBusy(false)
    }
  }

  const stopVoiceRecording = () => {
    const rec = mediaRecorderRef.current
    if (rec && rec.state !== 'inactive') {
      rec.stop()
    }
    setRecording(false)
  }

  const toggleVoiceRecording = async () => {
    if (busy || locating) return
    if (recording) {
      stopVoiceRecording()
      return
    }
    // Use MediaRecorder -> backend ElevenLabs STT/TTS (works reliably on Android WebView,
    // unlike window.SpeechRecognition which is unsupported in Android WebView).
    if (!navigator.mediaDevices?.getUserMedia || typeof MediaRecorder === 'undefined') {
      setMessages((prev) => [
        ...prev,
        {
          id: `v_unsup_${Date.now()}`,
          role: 'assistant',
          text: 'Microphone recording is not supported on this device/browser. Please type your message.',
        },
      ])
      return
    }

    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true })
      mediaStreamRef.current = stream
      const mimeType = pickSupportedAudioMime()
      const recorder = mimeType ? new MediaRecorder(stream, { mimeType }) : new MediaRecorder(stream)
      audioChunksRef.current = []

      recorder.ondataavailable = (ev) => {
        if (ev.data && ev.data.size > 0) audioChunksRef.current.push(ev.data)
      }
      recorder.onstop = () => {
        try {
          stream.getTracks().forEach((t) => t.stop())
        } catch {
          // ignore
        }
        mediaStreamRef.current = null
        mediaRecorderRef.current = null
        const finalType = recorder.mimeType || mimeType || 'audio/webm'
        const blob = new Blob(audioChunksRef.current, { type: finalType })
        audioChunksRef.current = []
        void submitVoiceBlob(blob)
      }

      mediaRecorderRef.current = recorder
      recorder.start()
      setRecording(true)
    } catch (err) {
      const msg =
        err instanceof Error && err.name === 'NotAllowedError'
          ? 'Microphone permission denied. Allow Microphone for LokSuno in Android Settings.'
          : 'Could not start microphone recording. Check permissions and try again.'
      setMessages((prev) => [
        ...prev,
        { id: `v_perm_${Date.now()}`, role: 'assistant', text: msg },
      ])
    }
  }

  const openDraftInReport = (draft: SahayakDraft) => {
    if (!onApplyDraft) return
    onApplyDraft(
      draft,
      lastGps ? { lat: lastGps.lat, lng: lastGps.lng, acc: lastGps.acc } : null,
      true,
    )
  }

  return (
    <div className="flex min-h-[calc(100vh-190px)] flex-col gap-3">
      <div className="flex items-center justify-between gap-2">
        <h2 className="text-base font-semibold text-[var(--ls-ink)]">{s.sahayakTitle}</h2>
        <button
          type="button"
          onClick={resetChat}
          disabled={busy || locating || recording}
          className="inline-flex min-h-8 items-center gap-1 rounded-lg border border-[var(--ls-divider)] bg-white px-2.5 text-xs font-medium text-[var(--ls-ink)] disabled:opacity-50"
        >
          <RotateCcw className="h-3.5 w-3.5" strokeWidth={1.5} />
          New chat
        </button>
      </div>

      <div className="flex-1 space-y-3 overflow-y-auto rounded-xl border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-3">
        {messages.map((m, idx) => {
          const isLatestAssistant =
            m.role === 'assistant' &&
            idx === messages.length - 1
          const asksForLocation = shouldShowLocationButton(
            m,
            Boolean(lastGps),
            gpsDenied,
          ) && (m.clientAction === 'request_live_location' || isLatestAssistant)
          const asksForEvidence =
            m.role === 'assistant' && m.clientAction === 'prompt_evidence_upload'
          const hasDraft = m.role === 'assistant' && Boolean(m.draft)

          return (
            <div
              key={m.id}
              className={`flex flex-col gap-2 ${
                m.role === 'citizen' ? 'items-end' : 'items-start'
              }`}
            >
              <div
                className={`max-w-[88%] whitespace-pre-wrap rounded-xl px-3.5 py-2.5 text-sm leading-relaxed ${
                  m.role === 'citizen'
                    ? 'bg-[var(--ls-brand)] text-white'
                    : 'border border-[var(--ls-divider)] bg-white text-[var(--ls-ink)]'
                }`}
              >
                {m.text}
              </div>

              {asksForLocation ? (
                <button
                  type="button"
                  disabled={locating || busy}
                  onClick={() => void shareLiveLocation()}
                  className="inline-flex min-h-10 items-center gap-2 rounded-lg bg-[var(--ls-brand)] px-3.5 text-xs font-medium text-white disabled:opacity-50"
                >
                  <MapPin className="h-4 w-4" strokeWidth={1.5} />
                  {locating ? 'Getting live location...' : 'Use live location'}
                </button>
              ) : null}

              {asksForEvidence && onOpenReport ? (
                <button
                  type="button"
                  onClick={() => {
                    if (m.draft && onApplyDraft) openDraftInReport(m.draft)
                    else onOpenReport()
                  }}
                  className="inline-flex min-h-10 items-center gap-2 rounded-lg border border-[var(--ls-brand)] bg-white px-3.5 text-xs font-medium text-[var(--ls-brand)]"
                >
                  <Paperclip className="h-4 w-4" strokeWidth={1.5} />
                  Open Report to attach proof
                </button>
              ) : null}

              {hasDraft && m.draft ? (
                <div className="w-full max-w-[92%] space-y-2 rounded-xl border border-[var(--ls-success-border)] bg-[var(--ls-success-bg)] p-3 text-xs text-[var(--ls-ink)]">
                  <div className="font-semibold text-[var(--ls-success-fg)]">
                    Grievance draft ready
                  </div>
                  <div className="font-medium">{m.draft.title}</div>
                  <div className="space-y-0.5 text-[11px] text-[var(--ls-ink-secondary)]">
                    {m.draft.category_name ? (
                      <div>
                        Category: <strong>{m.draft.category_name}</strong>
                        {m.draft.subcategory ? ` — ${m.draft.subcategory}` : ''}
                      </div>
                    ) : null}
                    {m.draft.department_name ? (
                      <div>
                        Department: <strong>{m.draft.department_name}</strong>
                      </div>
                    ) : null}
                    {m.draft.locality || m.draft.taluka_name ? (
                      <div>
                        Location:{' '}
                        <strong>
                          {[m.draft.locality, m.draft.taluka_name].filter(Boolean).join(', ')}
                        </strong>
                      </div>
                    ) : null}
                    {m.draft.incident_duration ? (
                      <div>Duration: {m.draft.incident_duration.replace(/_/g, ' ')}</div>
                    ) : null}
                  </div>
                  <button
                    type="button"
                    onClick={() => openDraftInReport(m.draft!)}
                    className="inline-flex min-h-10 w-full items-center justify-center gap-2 rounded-lg bg-[var(--ls-brand)] px-3 text-xs font-medium text-white"
                  >
                    <FileEdit className="h-4 w-4" strokeWidth={1.5} />
                    Open pre-filled grievance form
                  </button>
                </div>
              ) : null}

              {m.suggestedActions && m.suggestedActions.length > 0 && !hasDraft ? (
                <div className="flex max-w-[92%] flex-wrap gap-1.5">
                  {m.suggestedActions.slice(0, 4).map((act, aIdx) => (
                    <button
                      key={`${act.label}-${aIdx}`}
                      type="button"
                      disabled={busy}
                      onClick={() => {
                        if (act.route?.includes('new') && onOpenReport) {
                          if (m.draft && onApplyDraft) openDraftInReport(m.draft)
                          else onOpenReport()
                          return
                        }
                        void send(act.label)
                      }}
                      className="rounded-full border border-[var(--ls-divider)] bg-white px-3 py-1.5 text-[11px] font-medium text-[var(--ls-brand)] disabled:opacity-50"
                    >
                      {act.label}
                    </button>
                  ))}
                </div>
              ) : null}
            </div>
          )
        })}
        {recording ? (
          <p className="text-xs font-medium text-[var(--ls-danger-fg)]">
            Recording… tap the stop button to send your voice message.
          </p>
        ) : null}
        {busy ? <p className="text-xs text-[var(--ls-muted)]">Thinking...</p> : null}
        {locating ? <p className="text-xs text-[var(--ls-muted)]">Acquiring GPS location...</p> : null}
        <div ref={endRef} />
      </div>

      <form
        onSubmit={(e) => {
          e.preventDefault()
          void send()
        }}
        className="flex gap-2"
      >
        <button
          type="button"
          aria-label="Share live location"
          disabled={locating || busy || recording}
          onClick={() => void shareLiveLocation()}
          className="inline-flex h-11 w-11 shrink-0 items-center justify-center rounded-lg border border-[var(--ls-divider)] bg-white text-[var(--ls-brand)] disabled:opacity-50"
        >
          <MapPin className="h-4 w-4" strokeWidth={1.5} />
        </button>
        <button
          type="button"
          aria-label={recording ? 'Stop recording and send' : 'Record voice message'}
          disabled={busy || locating}
          onClick={() => void toggleVoiceRecording()}
          className={`inline-flex h-11 w-11 shrink-0 items-center justify-center rounded-lg border disabled:opacity-50 ${
            recording
              ? 'border-[var(--ls-danger-border)] bg-[var(--ls-danger-bg)] text-[var(--ls-danger-fg)]'
              : 'border-[var(--ls-divider)] bg-white text-[var(--ls-ink)]'
          }`}
        >
          {recording ? <Square className="h-4 w-4" strokeWidth={1.5} /> : <Mic className="h-4 w-4" strokeWidth={1.5} />}
        </button>
        <input
          type="text"
          placeholder={s.sahayakPlaceholder}
          value={input}
          onChange={(e) => setInput(e.target.value)}
          disabled={recording}
          className="h-11 min-w-0 flex-1 rounded-lg border border-[var(--ls-divider)] bg-white px-3 text-sm disabled:opacity-50"
        />
        <button
          type="submit"
          disabled={busy || recording || !input.trim()}
          aria-label={s.send}
          className="inline-flex h-11 w-11 shrink-0 items-center justify-center rounded-lg bg-[var(--ls-brand)] text-white disabled:opacity-50"
        >
          <Send className="h-4 w-4" strokeWidth={1.5} />
        </button>
      </form>
    </div>
  )
}
