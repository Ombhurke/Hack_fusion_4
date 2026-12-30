export type VoiceStatusKind = 'idle' | 'initializing' | 'listening' | 'speaking'

export interface AttemptAudioPlayOptions {
  element: Pick<HTMLAudioElement, 'play'>
  onStarted: () => void
  onAutoplayBlocked: (error: unknown) => void
  onPlaybackError: (error: unknown) => void
}

export function isAutoplayNotAllowedError(error: unknown): boolean {
  if (!error || typeof error !== 'object') return false
  const name = (error as { name?: unknown }).name
  return name === 'NotAllowedError'
}

/**
 * Starts HTMLAudioElement playback and never silently swallows rejections.
 * Separates browser autoplay blocking (`NotAllowedError`) from decode/codec errors
 * so the UI can surface an explicit one-click unlock or fall back to speechSynthesis.
 */
export async function attemptAssistantAudioPlay(
  options: AttemptAudioPlayOptions,
): Promise<'playing' | 'autoplay_blocked' | 'error'> {
  try {
    const result = options.element.play?.()
    if (result && typeof (result as Promise<void>).then === 'function') {
      await result
    }
    options.onStarted()
    return 'playing'
  } catch (err) {
    if (isAutoplayNotAllowedError(err)) {
      options.onAutoplayBlocked(err)
      return 'autoplay_blocked'
    }
    options.onPlaybackError(err)
    return 'error'
  }
}

export function describeVoiceStatusText(params: {
  voiceStatus: VoiceStatusKind
  assistantSpeaking: boolean
  autoplayBlocked: boolean
}): string | null {
  if (params.autoplayBlocked) {
    return 'Voice playback was blocked by the browser. Select Enable voice playback to listen.'
  }
  if (params.assistantSpeaking) {
    return 'Assistant speaking (mic paused to avoid echo).'
  }
  if (params.voiceStatus === 'initializing') {
    return 'Loading human-voice noise filter...'
  }
  if (params.voiceStatus === 'speaking') {
    return 'Human voice detected — listening...'
  }
  if (params.voiceStatus === 'listening') {
    return 'Hands-free Voice Agent active (listening for human voice)...'
  }
  return null
}
