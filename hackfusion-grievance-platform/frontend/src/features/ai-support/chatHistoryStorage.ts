import type { ChatEntry } from './supportCompanionTypes'

export interface SavedSahayakConversation {
  id: string
  sessionId: string | null
  title: string
  activeDraftId?: string | null
  draftVersion?: number | null
  messageCount?: number
  messages: ChatEntry[]
  updatedAt: number
  expiresAt: number
}

const HISTORY_PREFIX = 'loksuno_sahayak_history_v2:'
const LEGACY_HISTORY_PREFIX = 'loksuno_sahayak_history:'
const MAX_SAVED_CONVERSATIONS = 20
const MAX_CACHED_MESSAGES = 20
const MAX_CACHED_CONTENT_CHARS = 240
export const CHAT_CACHE_TTL_MS = 24 * 60 * 60 * 1000 // 24 hours

const _COORDS_RE = /[-+]?\d{1,2}\.\d{4,}\s*,\s*[-+]?\d{1,3}\.\d{4,}/g

function getKey(userId?: string | null): string {
  const clean = userId?.trim()
  return `${HISTORY_PREFIX}${clean ? `user:${clean}` : 'anon'}`
}

function scrubPreviewText(text: string): string {
  const scrubbed = text
    .replace(_COORDS_RE, '[location redacted]')
    .replace(/\s+/g, ' ')
    .trim()
  return scrubbed.length > MAX_CACHED_CONTENT_CHARS
    ? `${scrubbed.slice(0, MAX_CACHED_CONTENT_CHARS)}…`
    : scrubbed
}

function sanitizeCachedEntry(entry: ChatEntry): ChatEntry {
  // Keep only lightweight non-sensitive preview metadata; backend DB is canonical.
  // Never persist raw high-precision GPS coordinates or long transcripts in localStorage.
  const draft = entry.grievanceDraft
    ? {
        ...entry.grievanceDraft,
        description: scrubPreviewText(entry.grievanceDraft.description),
      }
    : undefined
  return {
    id: entry.id,
    role: entry.role,
    content: scrubPreviewText(entry.content),
    intent: entry.intent,
    grievanceDraft: draft,
    draftPromptKind: entry.draftPromptKind,
    draftActiveQa: entry.draftActiveQa,
    suggestedActions: entry.suggestedActions,
  }
}

const _GENERIC_MESSAGE_RE =
  /^(hi|hello|hey|namaste|ok|okay|yes|no|sure|thanks|thank you|use my live gps location:|2–3 days|today|this week|more than 2 weeks)/i

function isMeaningfulProblemText(text: string): boolean {
  const clean = text.replace(/\s+/g, ' ').trim()
  if (clean.length < 4) return false
  if (_GENERIC_MESSAGE_RE.test(clean)) return false
  return true
}

export function deriveConversationTitle(messages: ChatEntry[]): string {
  for (let i = messages.length - 1; i >= 0; i -= 1) {
    const draft = messages[i]?.grievanceDraft
    const draftTitle = draft?.title?.trim()
    if (draftTitle && draftTitle.toLowerCase() !== 'untitled grievance') {
      return draftTitle.length > 52 ? `${draftTitle.slice(0, 52)}…` : draftTitle
    }
    const category = (draft?.category_name || draft?.category_hint || '').trim()
    if (category) {
      return category.length > 52 ? `${category.slice(0, 52)}…` : category
    }
  }
  const meaningfulUser = messages.find(
    (m) => m.role === 'citizen' && isMeaningfulProblemText(m.content),
  )
  if (meaningfulUser) {
    const clean = meaningfulUser.content.replace(/\s+/g, ' ').trim()
    return clean.length > 52 ? `${clean.slice(0, 52)}…` : clean
  }
  const firstUser = messages.find((m) => m.role === 'citizen' && m.content.trim())
  if (firstUser) {
    const clean = firstUser.content.replace(/\s+/g, ' ').trim()
    return clean.length > 52 ? `${clean.slice(0, 52)}…` : clean
  }
  const firstAssistant = messages.find((m) => m.role === 'assistant' && m.content.trim())
  if (firstAssistant) {
    const clean = firstAssistant.content.replace(/\s+/g, ' ').trim()
    return clean.length > 52 ? `${clean.slice(0, 52)}…` : clean
  }
  return 'New conversation'
}

export function loadSavedConversations(userId?: string | null): SavedSahayakConversation[] {
  if (typeof window === 'undefined') return []
  try {
    // Strictly remove any un-expiring legacy v1 cache for this user so sensitive transcripts are purged.
    const clean = userId?.trim()
    window.localStorage.removeItem(`${LEGACY_HISTORY_PREFIX}${clean || 'anon'}`)

    const raw = window.localStorage.getItem(getKey(userId))
    if (!raw) return []
    const parsed = JSON.parse(raw) as unknown
    if (!Array.isArray(parsed)) return []
    const now = Date.now()
    const valid = parsed.filter(
      (item): item is SavedSahayakConversation =>
        Boolean(
          item &&
            typeof item === 'object' &&
            typeof (item as SavedSahayakConversation).id === 'string' &&
            Array.isArray((item as SavedSahayakConversation).messages) &&
            typeof (item as SavedSahayakConversation).expiresAt === 'number' &&
            (item as SavedSahayakConversation).expiresAt > now,
        ),
    )
    if (valid.length !== parsed.length) {
      window.localStorage.setItem(getKey(userId), JSON.stringify(valid))
    }
    return valid
  } catch {
    return []
  }
}

export function upsertSavedConversation(
  userId: string | null | undefined,
  entry: {
    id: string
    sessionId: string | null
    messages: ChatEntry[]
    activeDraftId?: string | null
    draftVersion?: number | null
    titleOverride?: string
  },
): SavedSahayakConversation[] {
  if (typeof window === 'undefined' || entry.messages.length === 0) {
    return loadSavedConversations(userId)
  }
  const existing = loadSavedConversations(userId)
  const now = Date.now()
  const record: SavedSahayakConversation = {
    id: entry.id,
    sessionId: entry.sessionId,
    title: entry.titleOverride?.trim() || deriveConversationTitle(entry.messages),
    activeDraftId: entry.activeDraftId ?? null,
    draftVersion: entry.draftVersion ?? null,
    messageCount: entry.messages.length,
    messages: entry.messages.slice(-MAX_CACHED_MESSAGES).map(sanitizeCachedEntry),
    updatedAt: now,
    expiresAt: now + CHAT_CACHE_TTL_MS,
  }
  const next = [record, ...existing.filter((item) => item.id !== entry.id)].slice(
    0,
    MAX_SAVED_CONVERSATIONS,
  )
  try {
    window.localStorage.setItem(getKey(userId), JSON.stringify(next))
  } catch {
    // ignore storage quota errors
  }
  return next
}

export function deleteSavedConversation(
  userId: string | null | undefined,
  conversationId: string,
): SavedSahayakConversation[] {
  const next = loadSavedConversations(userId).filter((item) => item.id !== conversationId)
  if (typeof window !== 'undefined') {
    try {
      window.localStorage.setItem(getKey(userId), JSON.stringify(next))
    } catch {
      // ignore
    }
  }
  return next
}

export function purgeUserChatHistory(userId?: string | null): void {
  if (typeof window === 'undefined') return
  try {
    const clean = userId?.trim()
    window.localStorage.removeItem(getKey(userId))
    window.localStorage.removeItem(`${LEGACY_HISTORY_PREFIX}${clean || 'anon'}`)
  } catch {
    // ignore
  }
}

export function purgeAllChatHistory(): void {
  if (typeof window === 'undefined') return
  try {
    const keys: string[] = []
    for (let i = 0; i < window.localStorage.length; i += 1) {
      const k = window.localStorage.key(i)
      if (k && (k.startsWith(HISTORY_PREFIX) || k.startsWith(LEGACY_HISTORY_PREFIX))) {
        keys.push(k)
      }
    }
    keys.forEach((k) => window.localStorage.removeItem(k))
  } catch {
    // ignore
  }
}
