import { getSupabaseClient } from '../lib/supabaseClient'

const AVATAR_STORAGE_KEY = 'loksuno_profile_avatar'
const AVATAR_EVENT = 'loksuno:avatar-updated'

export function getStoredAvatar(): string | null {
  if (typeof window === 'undefined') return null
  try {
    const val = window.localStorage.getItem(AVATAR_STORAGE_KEY)
    return val && val.startsWith('data:image/') ? val : null
  } catch {
    return null
  }
}

export async function saveStoredAvatar(dataUrl: string): Promise<void> {
  if (typeof window !== 'undefined') {
    try {
      window.localStorage.setItem(AVATAR_STORAGE_KEY, dataUrl)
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
      window.localStorage.removeItem(AVATAR_STORAGE_KEY)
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
    if (event.key === AVATAR_STORAGE_KEY) {
      callback(getStoredAvatar())
    }
  }

  window.addEventListener(AVATAR_EVENT, handleCustomEvent)
  window.addEventListener('storage', handleStorageEvent)
  return () => {
    window.removeEventListener(AVATAR_EVENT, handleCustomEvent)
    window.removeEventListener('storage', handleStorageEvent)
  }
}
