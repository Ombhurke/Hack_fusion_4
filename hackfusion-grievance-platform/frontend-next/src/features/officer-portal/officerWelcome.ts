import type { Translator } from '../../i18n/i18n'

const WELCOME_STORAGE_PREFIX = 'loksuno_officer_welcome_v1:'
export const OFFICER_WELCOME_SESSION_KEY = 'loksuno_officer_welcome_session_seen'

export const OFFICER_WELCOME_TEMPLATES: ReadonlyArray<(name: string) => string> = [
  (name) => `Welcome back, ${name}. Ready to keep today's grievances moving.`,
  (name) => `Good to see you, ${name}. Your department queue and SLA desk await.`,
  (name) => `Hello, ${name}! Let's review urgent cases and keep field work on track.`,
  (name) => `Welcome for this shift, ${name}. Everything for your desk is lined up below.`,
  (name) => `Glad to have you on duty, ${name}. Here is your live command snapshot.`,
]

interface StoredWelcomeState {
  index: number
  lastLoginMarker: string
}

/**
 * Resolve a clean display name for the signed-in officer from profile data,
 * OAuth metadata, or email fallback.
 */
export function resolveOfficerDisplayName(params: {
  actorDisplayName?: string | null
  suggestedDisplayName?: string | null
  email?: string | null
}): string {
  const fromProfile = params.actorDisplayName?.trim()
  if (fromProfile) return fromProfile

  const fromOAuth = params.suggestedDisplayName?.trim()
  if (fromOAuth) return fromOAuth

  const rawEmail = params.email?.trim()
  if (rawEmail && rawEmail.includes('@')) {
    const local = rawEmail.split('@')[0]?.trim() || ''
    if (local) {
      const words = local
        .split(/[._-]+/)
        .map((part) => part.trim())
        .filter(Boolean)
        .map((part) => part.charAt(0).toUpperCase() + part.slice(1))
      if (words.length > 0) return words.join(' ')
    }
  }

  return 'Officer'
}

/**
 * Pick a stable welcoming greeting within the current login session and advance
 * across the 5 templates whenever a new login occurs.
 */
export function selectOfficerWelcomeIndex(params: {
  userId?: string | null
  lastSignInAt?: string | null
}): number {
  const count = OFFICER_WELCOME_TEMPLATES.length
  if (typeof window === 'undefined') return 0

  const uid = (params.userId ?? '').trim() || 'default'
  const storageKey = `${WELCOME_STORAGE_PREFIX}${uid}`
  const signInMarker = (params.lastSignInAt ?? '').trim()

  try {
    const sessionSeenRaw = window.sessionStorage.getItem(OFFICER_WELCOME_SESSION_KEY)
    const rawStored = window.localStorage.getItem(storageKey)
    const parsed: StoredWelcomeState | null = rawStored
      ? (JSON.parse(rawStored) as StoredWelcomeState)
      : null
    const validStoredIndex =
      parsed && typeof parsed.index === 'number' && Number.isInteger(parsed.index)
        ? ((parsed.index % count) + count) % count
        : null

    if (validStoredIndex !== null && sessionSeenRaw === `${uid}:${signInMarker}`) {
      return validStoredIndex
    }

    const nextIndex =
      validStoredIndex === null
        ? 0
        : signInMarker &&
            parsed?.lastLoginMarker &&
            parsed.lastLoginMarker === signInMarker &&
            sessionSeenRaw?.startsWith(`${uid}:`)
          ? validStoredIndex
          : (validStoredIndex + 1) % count

    window.localStorage.setItem(
      storageKey,
      JSON.stringify({
        index: nextIndex,
        lastLoginMarker: signInMarker || parsed?.lastLoginMarker || 'session',
      } satisfies StoredWelcomeState),
    )
    window.sessionStorage.setItem(OFFICER_WELCOME_SESSION_KEY, `${uid}:${signInMarker}`)
    return nextIndex
  } catch {
    return 0
  }
}

export function formatOfficerWelcomeMessage(params: {
  userId?: string | null
  actorDisplayName?: string | null
  suggestedDisplayName?: string | null
  email?: string | null
  lastSignInAt?: string | null
  t?: Translator['tDynamic']
}): string {
  const rawName = resolveOfficerDisplayName(params)
  const name =
    rawName === 'Officer' && params.t
      ? params.t('officerWelcome.defaultOfficer', undefined, 'Officer')
      : rawName
  const index = selectOfficerWelcomeIndex({
    userId: params.userId,
    lastSignInAt: params.lastSignInAt,
  })
  const fallback = OFFICER_WELCOME_TEMPLATES[index](name)
  return params.t ? params.t(`officerWelcome.template${index}`, { name }, fallback) : fallback
}
