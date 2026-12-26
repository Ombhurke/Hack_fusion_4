import { getSupabaseClient } from '../lib/supabaseClient'

const LEGACY_AVATAR_STORAGE_KEY = 'loksuno_profile_avatar'
const AVATAR_KEY_PREFIX = 'loksuno_profile_avatar:'
const AVATAR_EVENT = 'loksuno:avatar-updated'

function readActiveSupabaseSession(): { userId: string; avatarUrl: string | null } | null {
  if (typeof window === 'undefined') return null
  try {
    for (let i = 0; i < window.localStorage.length; i += 1) {
      const key = window.localStorage.key(i)
      if (!key || !key.startsWith('sb-') || !key.endsWith('-auth-token')) continue
      const raw = window.localStorage.getItem(key)
      if (!raw) continue
      const parsed = JSON.parse(raw) as {
        user?: { id?: string; user_metadata?: { avatar_url?: unknown } }
      }
      const userId = parsed?.user?.id
      if (typeof userId === 'string' && userId.trim()) {
        const metaAvatar = parsed.user?.user_metadata?.avatar_url
        const validMeta =
          typeof metaAvatar === 'string' && metaAvatar.startsWith('data:image/') ? metaAvatar : null
        return { userId: userId.trim(), avatarUrl: validMeta }
      }
    }
  } catch {
    // ignore malformed storage
  }
  return null
}

function getScopedStorageKey(userId: string): string {
  return `${AVATAR_KEY_PREFIX}${userId}`
}

export function getStoredAvatar(): string | null {
  if (typeof window === 'undefined') return null
  try {
    // Clear legacy unscoped key so one user's avatar never leaks to another account
    if (window.localStorage.getItem(LEGACY_AVATAR_STORAGE_KEY) !== null) {
      window.localStorage.removeItem(LEGACY_AVATAR_STORAGE_KEY)
    }
    const session = readActiveSupabaseSession()
    if (!session) return null

    const scopedVal = window.localStorage.getItem(getScopedStorageKey(session.userId))
    if (scopedVal && scopedVal.startsWith('data:image/')) {
      return scopedVal
    }
    return session.avatarUrl
  } catch {
    return null
  }
}

export async function saveStoredAvatar(dataUrl: string): Promise<void> {
  if (typeof window !== 'undefined') {
    try {
      window.localStorage.removeItem(LEGACY_AVATAR_STORAGE_KEY)
      const session = readActiveSupabaseSession()
      if (session) {
        window.localStorage.setItem(getScopedStorageKey(session.userId), dataUrl)
      }
    } catch {
      // ignore storage quota errors
    }
    window.dispatchEvent(new CustomEvent(AVATAR_EVENT, { detail: dataUrl }))
  }

  try {
    const client = getSupabaseClient()
    if (client) {
      await client.auth.updateUser({ data: { avatar_url: dataUrl } })
    }
  } catch {
    // Best-effort metadata sync; local storage already updated.
  }
}

export async function removeStoredAvatar(): Promise<void> {
  if (typeof window !== 'undefined') {
    try {
      window.localStorage.removeItem(LEGACY_AVATAR_STORAGE_KEY)
      const session = readActiveSupabaseSession()
      if (session) {
        window.localStorage.removeItem(getScopedStorageKey(session.userId))
      }
    } catch {
      // ignore storage errors
    }
    window.dispatchEvent(new CustomEvent(AVATAR_EVENT, { detail: null }))
  }

  try {
    const client = getSupabaseClient()
    if (client) {
      await client.auth.updateUser({ data: { avatar_url: null } })
    }
  } catch {
    // Best-effort metadata sync.
  }
}

export function subscribeAvatarUpdates(callback: (avatarUrl: string | null) => void): () => void {
  if (typeof window === 'undefined') return () => {}

  const handleCustomEvent = (event: Event) => {
    const customEvent = event as CustomEvent<string | null>
    callback(customEvent.detail ?? getStoredAvatar())
  }
  const handleStorageEvent = (event: StorageEvent) => {
    if (event.key && event.key.startsWith(AVATAR_KEY_PREFIX)) {
      callback(getStoredAvatar())
    }
  }

  window.addEventListener(AVATAR_EVENT, handleCustomEvent)
  window.addEventListener('storage', handleStorageEvent)

  const client = getSupabaseClient()
  const authSub = client?.auth.onAuthStateChange((_event, session) => {
    if (!session?.user) {
      callback(null)
      return
    }
    callback(getStoredAvatar())
  })

  return () => {
    window.removeEventListener(AVATAR_EVENT, handleCustomEvent)
    window.removeEventListener('storage', handleStorageEvent)
    authSub?.data.subscription.unsubscribe()
  }
}
