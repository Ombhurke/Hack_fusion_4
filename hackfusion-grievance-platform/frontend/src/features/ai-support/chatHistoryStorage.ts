import type { ChatEntry } from './supportCompanionTypes'

export interface SavedSahayakConversation {
  id: string
  sessionId: string | null
  title: string
  messages: ChatEntry[]
  updatedAt: number
}

const HISTORY_PREFIX = 'loksuno_sahayak_history:'
const MAX_SAVED_CONVERSATIONS = 25

function getKey(userId?: string | null): string {
  return `${HISTORY_PREFIX}${userId && userId.trim() ? userId.trim() : 'anon'}`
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
  // Prefer structured grievance draft title or category from the assistant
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
    const raw = window.localStorage.getItem(getKey(userId))
    if (!raw) return []
    const parsed = JSON.parse(raw) as unknown
    if (!Array.isArray(parsed)) return []
    return parsed.filter(
      (item): item is SavedSahayakConversation =>
        Boolean(item && typeof item === 'object' && typeof (item as SavedSahayakConversation).id === 'string' && Array.isArray((item as SavedSahayakConversation).messages)),
    )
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
  },
): SavedSahayakConversation[] {
  if (typeof window === 'undefined' || entry.messages.length === 0) {
    return loadSavedConversations(userId)
  }
  const existing = loadSavedConversations(userId)
  const record: SavedSahayakConversation = {
    id: entry.id,
    sessionId: entry.sessionId,
    title: deriveConversationTitle(entry.messages),
    messages: entry.messages.slice(-60),
    updatedAt: Date.now(),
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
