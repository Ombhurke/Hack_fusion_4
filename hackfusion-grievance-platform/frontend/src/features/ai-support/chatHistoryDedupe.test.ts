import { beforeEach, describe, expect, it } from 'vitest'
import {
  CHAT_CACHE_TTL_MS,
  deleteSavedConversation,
  deriveConversationTitle,
  loadSavedConversations,
  upsertSavedConversation,
} from './chatHistoryStorage'

describe('Sahayak chat history single-entry deduplication', () => {
  beforeEach(() => {
    window.localStorage.clear()
  })

  it('collapses existing duplicate entries sharing the same sessionId into one canonical record', () => {
    const now = Date.now()
    const key = 'loksuno_sahayak_history_v2:user:cit-1'
    window.localStorage.setItem(
      key,
      JSON.stringify([
        {
          id: 'chat-1001',
          sessionId: 'sess-abc',
          title: 'New grievance draft',
          messageCount: 6,
          messages: [{ id: 'm1', role: 'citizen', content: 'Water pipeline leakage near Waghala' }],
          updatedAt: now - 1000,
          expiresAt: now + CHAT_CACHE_TTL_MS,
        },
        {
          id: 'chat-1002',
          sessionId: 'sess-abc',
          title: 'New grievance draft',
          messageCount: 6,
          messages: [{ id: 'm1', role: 'citizen', content: 'Water pipeline leakage near Waghala' }],
          updatedAt: now,
          expiresAt: now + CHAT_CACHE_TTL_MS,
        },
        {
          id: 'srv-sess-abc',
          sessionId: 'sess-abc',
          title: 'Water pipeline leakage near Waghala',
          messageCount: 6,
          messages: [],
          updatedAt: now - 500,
          expiresAt: now + CHAT_CACHE_TTL_MS,
        },
        {
          id: 'srv-sess-xyz',
          sessionId: 'sess-xyz',
          title: 'Road pothole near Station Road',
          messageCount: 2,
          messages: [{ id: 'm2', role: 'citizen', content: 'Road pothole near Station Road' }],
          updatedAt: now - 2000,
          expiresAt: now + CHAT_CACHE_TTL_MS,
        },
      ]),
    )

    const loaded = loadSavedConversations('cit-1')
    expect(loaded).toHaveLength(2)
    expect(loaded.map((c) => c.id)).toEqual(['srv-sess-abc', 'srv-sess-xyz'])
    expect(loaded[0].title).toBe('Water pipeline leakage near Waghala')
    expect(loaded[0].messages).toHaveLength(1)

    const persisted = JSON.parse(window.localStorage.getItem(key) || '[]')
    expect(persisted).toHaveLength(2)
  })

  it('never creates duplicates when upsertSavedConversation is called with a new local id for the same sessionId', () => {
    const first = upsertSavedConversation('cit-2', {
      id: 'chat-refresh-1',
      sessionId: 'sess-123',
      messages: [{ id: 'm1', role: 'citizen', content: 'Streetlight broken near school' }],
    })
    expect(first).toHaveLength(1)
    expect(first[0].id).toBe('srv-sess-123')

    const second = upsertSavedConversation('cit-2', {
      id: 'chat-refresh-2',
      sessionId: 'sess-123',
      messages: [
        { id: 'm1', role: 'citizen', content: 'Streetlight broken near school' },
        { id: 'm2', role: 'assistant', content: 'Where is the school located?' },
      ],
    })
    expect(second).toHaveLength(1)
    expect(second[0].id).toBe('srv-sess-123')
    expect(second[0].messageCount).toBe(2)

    const remaining = deleteSavedConversation('cit-2', 'chat-refresh-1', 'sess-123')
    expect(remaining).toHaveLength(0)
  })

  it('skips New grievance draft when deriving conversation titles', () => {
    const title = deriveConversationTitle([
      {
        id: 'm1',
        role: 'citizen',
        content: 'Garbage dump overflowing in Vazirabad market',
      },
      {
        id: 'm2',
        role: 'assistant',
        content: 'Draft ready',
        grievanceDraft: {
          title: 'New grievance draft',
          description: 'Garbage dump overflowing',
          ready_to_prefill: true,
        },
      },
    ])
    expect(title).toBe('Garbage dump overflowing in Vazirabad market')
  })
})
