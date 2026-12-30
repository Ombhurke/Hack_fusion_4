/**
 * Citizen portal browser voice controller reusing the same ElevenLabs WebSocket contract
 * as `loksuno-voice/browser-voice.js`.
 *
 * Security invariants:
 * - Microphone requested ONLY after explicit click and consent checkbox.
 * - Uses `connectionType: "websocket"` with server-minted short-lived signed URL.
 * - Never displays, logs, or persists signedUrl or capability secrets.
 * - Releases mic tracks and revokes server session even if cancelled during startup.
 */

export const ELEVENLABS_CLIENT_ESM_URL =
  'https://cdn.jsdelivr.net/npm/@elevenlabs/client@1.45.0/+esm'

export type BrowserVoiceState =
  | 'idle'
  | 'connecting'
  | 'listening'
  | 'speaking'
  | 'ending'
  | 'ended'
  | 'error'

export interface BrowserVoiceTranscriptItem {
  role: 'user' | 'assistant'
  text: string
  at: string
}

export interface BrowserVoiceSnapshot {
  state: BrowserVoiceState
  detail: string
  active: boolean
  conversationId: string | null
  transcript: BrowserVoiceTranscriptItem[]
}

interface ElevenLabsConversationHandle {
  endSession?: () => Promise<void> | void
}

function stopTracks(stream: MediaStream | null): void {
  if (!stream) return
  for (const track of stream.getTracks()) {
    try {
      track.stop()
    } catch {
      // Best-effort hardware release
    }
  }
}

export interface BrowserVoiceController {
  start: (params: {
    signedUrl: string
    sessionId: string
    dynamicVariables: Record<string, string>
  }) => Promise<boolean>
  end: () => Promise<void>
}

export function createCitizenBrowserVoiceController(opts: {
  onSnapshot: (snap: BrowserVoiceSnapshot) => void
  onBindConversation: (sessionId: string, conversationId: string) => Promise<void>
  onEndSession: (sessionId: string) => Promise<void>
  getUserMedia?: (constraints: MediaStreamConstraints) => Promise<MediaStream>
  loadSdk?: () => Promise<{
    Conversation?: {
      startSession?: (cfg: Record<string, unknown>) => Promise<ElevenLabsConversationHandle>
    }
  }>
}): BrowserVoiceController {
  let state: BrowserVoiceState = 'idle'
  let stream: MediaStream | null = null
  let conv: ElevenLabsConversationHandle | null = null
  let activeSessionId: string | null = null
  let conversationId: string | null = null
  let transcript: BrowserVoiceTranscriptItem[] = []
  let cancelled = false
  let endedNotified = false
  let generation = 0

  const emit = (next: BrowserVoiceState, detail: string) => {
    state = next
    opts.onSnapshot({
      state,
      detail,
      active: next === 'connecting' || next === 'listening' || next === 'speaking',
      conversationId,
      transcript: [...transcript],
    })
  }

  const notifyEnd = async (sid: string | null) => {
    if (!sid || endedNotified) return
    endedNotified = true
    try {
      await opts.onEndSession(sid)
    } catch {
      // Server TTL also revokes capability if connection drops abruptly
    }
  }

  const cleanup = async (next: BrowserVoiceState, detail: string) => {
    const c = conv
    const s = stream
    const sid = activeSessionId
    conv = null
    stream = null
    activeSessionId = null
    conversationId = null
    stopTracks(s)
    if (c?.endSession) {
      try {
        await c.endSession()
      } catch {
        // Continue revoking server session
      }
    }
    await notifyEnd(sid)
    emit(next, detail)
  }

  return {
    async start({ signedUrl, sessionId, dynamicVariables }) {
      if (!signedUrl.startsWith('wss://')) {
        emit('error', 'Server returned an invalid voice session URL.')
        return false
      }
      const myGen = ++generation
      cancelled = false
      endedNotified = false
      activeSessionId = sessionId
      conversationId = null
      transcript = []
      emit('connecting', 'Requesting microphone permission...')

      const gum =
        opts.getUserMedia ??
        ((constraints: MediaStreamConstraints) => navigator.mediaDevices.getUserMedia(constraints))
      try {
        stream = await gum({ audio: true })
      } catch {
        await notifyEnd(sessionId)
        activeSessionId = null
        emit('error', 'Microphone permission denied or unavailable.')
        return false
      }

      if (cancelled || myGen !== generation) {
        await cleanup('ended', 'Voice session cancelled.')
        return false
      }

      try {
        emit('connecting', 'Connecting to Sahayak voice...')
        const loader =
          opts.loadSdk ??
          (() => import(/* @vite-ignore */ ELEVENLABS_CLIENT_ESM_URL))
        const sdk = await loader()
        if (cancelled || myGen !== generation) {
          await cleanup('ended', 'Voice session cancelled.')
          return false
        }
        const startSession = sdk?.Conversation?.startSession
        if (typeof startSession !== 'function') {
          throw new Error('ElevenLabs browser SDK unavailable.')
        }
        const dynPayload = { ...dynamicVariables }
        const handle = await startSession({
          signedUrl,
          connectionType: 'websocket',
          dynamicVariables: dynPayload,
          onConnect: (info: { conversationId?: string }) => {
            if (cancelled || myGen !== generation) return
            if (info && typeof info.conversationId === 'string') {
              conversationId = info.conversationId
              void opts.onBindConversation(sessionId, info.conversationId).catch(() => {})
            }
            emit('listening', 'Connected. Speak when ready.')
          },
          onModeChange: (m: { mode?: string } | string) => {
            if (cancelled || myGen !== generation) return
            const mode = typeof m === 'string' ? m : m?.mode
            if (mode === 'speaking') emit('speaking', 'Assistant is speaking.')
            else if (mode === 'listening') {
              emit('listening', state === 'speaking' ? 'Interrupted — listening...' : 'Listening...')
            }
          },
          onMessage: (msg: { source?: string; role?: string; message?: string; text?: string }) => {
            if (cancelled || myGen !== generation) return
            const body = (msg?.message ?? msg?.text ?? '').trim()
            if (!body) return
            const speaker: 'user' | 'assistant' =
              msg?.source === 'user' || msg?.role === 'user' ? 'user' : 'assistant'
            transcript = [...transcript.slice(-29), { role: speaker, text: body, at: new Date().toISOString() }]
            emit(state, speaker === 'user' ? 'Captured your reply.' : 'Assistant replied.')
          },
          onDisconnect: () => {
            if (myGen === generation) {
              void cleanup('ended', 'Call ended. Final outcome will be recorded by callback.')
            }
          },
          onError: () => {
            if (myGen === generation) {
              void cleanup('error', 'Voice connection error. Microphone released.')
            }
          },
        })
        if (cancelled || myGen !== generation) {
          if (handle?.endSession) {
            try {
              await handle.endSession()
            } catch {
              // Ignore teardown error
            }
          }
          await cleanup('ended', 'Voice session cancelled.')
          return false
        }
        conv = handle
        if (state === 'connecting') {
          emit('listening', 'Connected. Listening...')
        }
        return true
      } catch (err) {
        await cleanup(
          'error',
          err instanceof Error ? err.message : 'Unable to connect browser voice session.',
        )
        return false
      }
    },
    async end() {
      cancelled = true
      await cleanup('ending', 'Closing voice session...')
      emit('ended', 'Voice session ended.')
    },
  }
}
