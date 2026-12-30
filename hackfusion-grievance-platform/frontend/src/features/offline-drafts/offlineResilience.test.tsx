import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import axe from 'axe-core'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { LocaleProvider } from '../../i18n/LocaleContext'
import { setAuthClientForTests } from '../../services/authService'
import {
  cleanCitizenIssueStatement,
  extractCitizenIssueText,
  sanitizeLocalityText,
} from '../ai-support/agentDraftEngine'
import {
  clearOfflineSessionSnapshot,
  dismissOfflinePopup,
  getConnectivitySnapshot,
  isLikelyNetworkError,
  loadOfflineCatalogCache,
  loadOfflineSessionSnapshot,
  OfflineDraftBanner,
  OfflineStatusNotice,
  reportNetworkFailure,
  reportNetworkSuccess,
  resetConnectivityForTests,
  saveOfflineCatalogCache,
  saveOfflineSessionSnapshot,
  createIndexedDbDraftStorage,
  createMemoryDraftStorage,
  mergeOfflineDraftUpdate,
  OFFLINE_DRAFT_SCHEMA_VERSION,
  OFFLINE_DRAFT_TTL_MS,
  syncQueuedOfflineDraft,
  type OfflineGrievanceDraft,
} from './index'

function createFakeIdbV2Factory(failWrites = false): IDBFactory {
  const stores = new Map<string, Map<string, unknown>>()

  const makeReq = <T,>(exec: () => T) => {
    const req: {
      result: T | undefined
      error: DOMException | null
      onsuccess: ((ev: Event) => void) | null
      onerror: ((ev: Event) => void) | null
    } = {
      result: undefined,
      error: null,
      onsuccess: null,
      onerror: null,
    }
    queueMicrotask(() => {
      try {
        req.result = exec()
        req.onsuccess?.(new Event('success'))
      } catch (err) {
        req.error = err as DOMException
        req.onerror?.(new Event('error'))
      }
    })
    return req as unknown as IDBRequest<T>
  }

  return {
    open(name: string) {
      const openReq: {
        result: IDBDatabase | undefined
        error: DOMException | null
        onupgradeneeded: ((ev: IDBVersionChangeEvent) => void) | null
        onsuccess: ((ev: Event) => void) | null
        onerror: ((ev: Event) => void) | null
        onblocked: ((ev: Event) => void) | null
      } = {
        result: undefined,
        error: null,
        onupgradeneeded: null,
        onsuccess: null,
        onerror: null,
        onblocked: null,
      }

      const db = {
        objectStoreNames: {
          contains: (storeName: string) => stores.has(`${name}:${storeName}`),
        },
        createObjectStore: (storeName: string) => {
          const key = `${name}:${storeName}`
          if (!stores.has(key)) {
            stores.set(key, new Map())
          }
          return {} as IDBObjectStore
        },
        transaction: (storeName: string) => {
          const map = stores.get(`${name}:${storeName}`) ?? new Map<string, unknown>()
          stores.set(`${name}:${storeName}`, map)
          const tx: {
            error: DOMException | null
            oncomplete: ((ev: Event) => void) | null
            onerror: ((ev: Event) => void) | null
            onabort: ((ev: Event) => void) | null
            objectStore: () => unknown
          } = {
            error: null,
            oncomplete: null,
            onerror: null,
            onabort: null,
            objectStore: () => ({
              get: (key: string) => makeReq(() => map.get(key)),
              getAll: () => makeReq(() => Array.from(map.values())),
              put: (val: { userId: string }) =>
                makeReq(() => {
                  if (failWrites) {
                    throw new Error('QuotaExceededError')
                  }
                  map.set(val.userId, val)
                  return val.userId
                }),
              delete: (key: string) =>
                makeReq(() => {
                  map.delete(key)
                  return undefined
                }),
            }),
          }
          setTimeout(() => {
            if (failWrites && tx.onerror === null) {
              tx.oncomplete?.(new Event('complete'))
              return
            }
            if (failWrites) {
              tx.error = new DOMException('QuotaExceededError')
              tx.onerror?.(new Event('error'))
            } else {
              tx.oncomplete?.(new Event('complete'))
            }
          }, 0)
          return tx as unknown as IDBTransaction
        },
        close: () => undefined,
      } as unknown as IDBDatabase

      queueMicrotask(() => {
        openReq.result = db
        for (const s of ['grievance_drafts', 'grievance_draft_attachments']) {
          if (!stores.has(`${name}:${s}`)) {
            openReq.onupgradeneeded?.(new Event('upgradeneeded') as IDBVersionChangeEvent)
          }
        }
        openReq.onsuccess?.(new Event('success'))
      })

      return openReq as unknown as IDBOpenDBRequest
    },
  } as unknown as IDBFactory
}

function mockSignedInAuth() {
  setAuthClientForTests({
    signInWithOtp: vi.fn(),
    getSession: vi.fn().mockResolvedValue({
      data: { session: { access_token: 'tok-123', user: { id: 'user-1' } } },
      error: null,
    }),
    signOut: vi.fn().mockResolvedValue({ error: null }),
    onAuthStateChange: vi.fn().mockReturnValue({
      data: { subscription: { unsubscribe: vi.fn() } },
    }),
    exchangeCodeForSession: vi.fn(),
    verifyOtp: vi.fn(),
  })
}

describe('Offline resilience, mid-chat drafts, and idempotent sync', () => {
  beforeEach(() => {
    window.localStorage.clear()
    resetConnectivityForTests(true)
    vi.restoreAllMocks()
  })

  afterEach(() => {
    cleanup()
    setAuthClientForTests(null)
  })

  it('persists attachment blobs in IndexedDB v2 and enforces count limit', async () => {
    const storage = createIndexedDbDraftStorage(createFakeIdbV2Factory())
    const files = Array.from({ length: 6 }, (_, i) => {
      return new File([`photo-bytes-${i}`], `leak-${i}.jpg`, {
        type: 'image/jpeg',
        lastModified: 1_700_000_000_000 + i,
      })
    })
    const saved = await storage.saveDraftAttachments!('user-1', files)
    expect(saved.backend).toBe('indexeddb')
    expect(saved.persistedCount).toBe(5)
    expect(saved.skippedReasons.length).toBe(1)

    const loaded = await storage.loadDraftAttachments!('user-1')
    expect(loaded.map((f) => f.name)).toEqual([
      'leak-0.jpg',
      'leak-1.jpg',
      'leak-2.jpg',
      'leak-3.jpg',
      'leak-4.jpg',
    ])
  })

  it('falls back to localStorage for text fields when IndexedDB writes fail', async () => {
    const storage = createIndexedDbDraftStorage(createFakeIdbV2Factory(true))
    const saved = await storage.saveDraft('user-1', {
      title: 'Burst pipeline near bus stand',
      categoryName: 'Water Supply',
      categoryId: 'C003',
      description: 'Fresh drinking water leaking continuously since morning.',
      jurisdictionId: 'jur-bhokar',
      locality: 'Bhokar Bus Stand',
      offlineState: 'incomplete_offline',
      draftSource: 'chat',
      pendingChatMessages: [
        { id: 'm1', text: 'Near gate 2', createdAt: new Date().toISOString() },
      ],
    })

    expect(saved?.storageBackend).toBe('localstorage_fallback')
    expect(saved?.attachmentsPersisted).toBe(false)

    const reloaded = await storage.loadDraft('user-1')
    expect(reloaded?.title).toBe('Burst pipeline near bus stand')
    expect(reloaded?.pendingChatMessages?.[0]?.text).toBe('Near gate 2')
    expect(reloaded?.offlineState).toBe('incomplete_offline')
  })

  it('merges mid-chat offline captures with existing form draft without losing fields', async () => {
    const storage = createMemoryDraftStorage()
    await storage.saveDraft('user-1', {
      title: 'Leakage near school',
      categoryName: 'Water Supply',
      categoryId: 'C003',
      description: '',
      jurisdictionId: 'jur-bhokar',
      locality: 'Bhokar',
      draftSource: 'form',
      offlineState: 'incomplete_offline',
    })

    const merged = await mergeOfflineDraftUpdate(
      'user-1',
      {
        description: 'Water wasting outside main gate since 6 AM.',
        pendingChatMessages: [
          { id: 'chat-1', text: 'Outside gate since 6 AM', createdAt: new Date().toISOString() },
          { id: 'chat-1', text: 'Outside gate since 6 AM', createdAt: new Date().toISOString() },
        ],
      },
      'chat',
      undefined,
      storage,
    )

    expect(merged?.draftSource).toBe('chat+form')
    expect(merged?.title).toBe('Leakage near school')
    expect(merged?.description).toBe('Water wasting outside main gate since 6 AM.')
    expect(merged?.pendingChatMessages).toHaveLength(1)
    expect(merged?.offlineState).toBe('incomplete_offline')
  })

  it('manages offline popup episode state and classifies network vs HTTP errors', () => {
    expect(isLikelyNetworkError(new TypeError('Failed to fetch'))).toBe(true)
    expect(isLikelyNetworkError({ status: 0, message: 'down' })).toBe(true)
    expect(isLikelyNetworkError({ status: 503, message: 'Unable to retrieve authentication signing keys.' })).toBe(true)
    expect(isLikelyNetworkError(new Error('Unable to retrieve authentication signing keys.'))).toBe(true)
    expect(isLikelyNetworkError({ status: 401, message: 'Unauthorized' })).toBe(false)

    reportNetworkFailure('navigator_offline')
    expect(getConnectivitySnapshot().isOnline).toBe(false)
    expect(getConnectivitySnapshot().popupDismissedForEpisode).toBe(false)

    dismissOfflinePopup()
    expect(getConnectivitySnapshot().popupDismissedForEpisode).toBe(true)

    reportNetworkSuccess()
    expect(getConnectivitySnapshot().isOnline).toBe(true)
    expect(getConnectivitySnapshot().popupDismissedForEpisode).toBe(false)

    saveOfflineSessionSnapshot(
      { userId: 'user-1', email: 'citizen@example.com' },
      {
        id: 'user-1',
        email: 'citizen@example.com',
        display_name: 'Asha',
        preferred_language: 'en',
        profile_complete: true,
        account_role: 'citizen',
      },
    )
    expect(loadOfflineSessionSnapshot()?.profile?.display_name).toBe('Asha')
    clearOfflineSessionSnapshot()
    expect(loadOfflineSessionSnapshot()).toBeNull()

    saveOfflineCatalogCache(
      [
        {
          category_id: 'C003',
          category_name: 'Water Supply',
          subcategory: 'Pipeline leakage',
          responsible_department_id: 'd2',
          responsible_department_code: 'D002',
          responsible_department_name: 'Water Supply Department',
          sla_days: 1,
          default_priority: 'HIGH',
          sensitive: false,
          identity_hiding: false,
        },
      ],
      [
        {
          id: 'jur-bhokar',
          jurisdiction_code: 'TALUKA-BHOKAR',
          name: 'Bhokar',
          jurisdiction_level: 'TALUKA',
        },
      ],
    )
    expect(loadOfflineCatalogCache()?.jurisdictions[0]?.name).toBe('Bhokar')
  })

  it('never auto-submits incomplete drafts, preserves idempotency key on retry/401, and syncs queued drafts cleanly', async () => {
    mockSignedInAuth()
    const storage = createMemoryDraftStorage()

    // 1. Incomplete draft must NEVER be auto-submitted
    await storage.saveDraft('user-1', {
      title: 'Incomplete leak',
      categoryName: 'Water Supply',
      categoryId: 'C003',
      description: 'Still writing details here.',
      jurisdictionId: 'jur-bhokar',
      locality: 'Bhokar',
      offlineState: 'incomplete_offline',
      confirmedRouting: false,
    })
    const fetchSpy = vi.spyOn(globalThis, 'fetch')
    const skipped = await syncQueuedOfflineDraft({ userId: 'user-1', storage })
    expect(skipped).toEqual({ status: 'skipped', reason: 'not_queued' })
    expect(fetchSpy).not.toHaveBeenCalled()

    // 2. Queued draft hitting network error stays queued with SAME idempotency key
    await storage.saveDraft('user-1', {
      title: 'Main pipe leak near Bhokar',
      categoryName: 'Water Supply',
      categoryId: 'C003',
      description: 'Fresh drinking water leaking continuously from main supply line.',
      jurisdictionId: 'jur-bhokar',
      locality: 'Bhokar Bus Stand',
      offlineState: 'queued_for_sync',
      confirmedRouting: true,
      idempotencyKey: 'idem-fixed-key-1',
    })
    await storage.saveDraftAttachments!('user-1', [
      new File(['img'], 'before.jpg', { type: 'image/jpeg' }),
    ])

    fetchSpy.mockRejectedValueOnce(new TypeError('Failed to fetch'))
    const offRes = await syncQueuedOfflineDraft({ userId: 'user-1', storage })
    expect(offRes.status).toBe('offline')
    expect((await storage.loadDraft('user-1'))?.idempotencyKey).toBe('idem-fixed-key-1')
    expect((await storage.loadDraft('user-1'))?.offlineState).toBe('queued_for_sync')

    // 3. 401 pauses sync WITHOUT deleting draft
    fetchSpy.mockResolvedValueOnce(
      new Response(JSON.stringify({ detail: 'Expired token' }), { status: 401 }),
    )
    const authRes = await syncQueuedOfflineDraft({ userId: 'user-1', storage })
    expect(authRes.status).toBe('auth_required')
    expect((await storage.loadDraft('user-1'))?.idempotencyKey).toBe('idem-fixed-key-1')

    // 4. 422 marks sync_failed with honest error message
    fetchSpy.mockResolvedValueOnce(
      new Response(JSON.stringify({ detail: 'Invalid locality' }), { status: 422 }),
    )
    const failRes = await syncQueuedOfflineDraft({ userId: 'user-1', storage })
    expect(failRes.status).toBe('failed')
    const failedDraft = await storage.loadDraft('user-1')
    expect(failedDraft?.offlineState).toBe('sync_failed')
    expect(failedDraft?.retryCount).toBe(1)
    expect(failedDraft?.lastError).toBe('Invalid locality')

    // 5. Re-queue and succeed -> sends exact Idempotency-Key + uploads attachment + clears draft
    await storage.saveDraft('user-1', { ...failedDraft!, offlineState: 'queued_for_sync' })
    fetchSpy
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            id: 'g-900',
            tracking_ref: 'LS-2026-OFFLINE1',
            title: 'Main pipe leak near Bhokar',
            description: 'Fresh drinking water leaking continuously from main supply line.',
            category_id: 'C003',
            category_name: 'Water Supply',
            subcategory: 'Pipeline leakage',
            department_name: 'Water Supply Department',
            taluka_name: 'Bhokar',
            locality: 'Bhokar Bus Stand',
            canonical_status: 'SUBMITTED',
            status_label: 'Submitted',
            priority: 'HIGH',
            is_sensitive: false,
            identity_hiding: false,
            sla_days: 1,
            sla_due_at: '2026-12-31T10:00:00Z',
            created_at: '2026-12-30T10:00:00Z',
            updated_at: '2026-12-30T10:00:00Z',
            status_history: [],
          }),
          { status: 201 },
        ),
      )
    // XHR upload mock
    const origXhr = globalThis.XMLHttpRequest
    class MockXhr {
      status = 201
      responseText = JSON.stringify({ id: 'att-1', filename: 'before.jpg' })
      upload = { onprogress: null as null | ((ev: ProgressEvent) => void) }
      onload: null | (() => void) = null
      onerror: null | (() => void) = null
      open() {}
      setRequestHeader() {}
      send() {
        setTimeout(() => this.onload?.(), 0)
      }
    }
    vi.stubGlobal('XMLHttpRequest', MockXhr)
    try {
      const okRes = await syncQueuedOfflineDraft({
        userId: 'user-1',
        storage,
        subcategoryLookup: () => 'Pipeline leakage',
      })
      expect(okRes.status).toBe('synced')
      if (okRes.status === 'synced') {
        expect(okRes.created.tracking_ref).toBe('LS-2026-OFFLINE1')
        expect(okRes.uploadedAttachmentCount).toBe(1)
      }
      const createCallHeaders = fetchSpy.mock.calls.at(-1)?.[1]?.headers as Headers
      expect(createCallHeaders.get('Idempotency-Key')).toBe('idem-fixed-key-1')
      expect(await storage.loadDraft('user-1')).toBeNull()
    } finally {
      vi.stubGlobal('XMLHttpRequest', origXhr)
    }
  })

  it('renders accessible unslop OfflineStatusNotice popup and state-specific OfflineDraftBanner', async () => {
    const onDismiss = vi.fn()
    const onOpenForm = vi.fn()
    const { container } = render(
      <LocaleProvider>
        <OfflineStatusNotice
          status="offline"
          isOnline={false}
          popupDismissed={false}
          showManualFormAction={true}
          hasIncompleteDraft={true}
          onDismissPopup={onDismiss}
          onCheckConnection={vi.fn()}
          onOpenManualForm={onOpenForm}
        />
        <OfflineDraftBanner
          variant="dashboard"
          isOnline={false}
          draft={
            {
              schemaVersion: OFFLINE_DRAFT_SCHEMA_VERSION,
              userId: 'user-1',
              status: 'LOCAL_DRAFT',
              offlineState: 'incomplete_offline',
              draftSource: 'chat',
              title: 'Water leak near gate',
              categoryName: 'Water Supply',
              categoryId: 'C003',
              description: 'Pipeline dripping heavily.',
              jurisdictionId: 'jur-bhokar',
              locality: 'Bhokar',
              pendingChatMessages: [
                { id: 'c1', text: 'Near bus stand', createdAt: new Date().toISOString() },
              ],
              attachmentMetas: [
                {
                  id: 'a1',
                  name: 'leak.jpg',
                  type: 'image/jpeg',
                  size: 1200,
                  lastModified: 1,
                  fingerprint: 'leak.jpg:1200:1:image/jpeg',
                },
              ],
              savedAt: new Date().toISOString(),
              expiresAt: new Date(Date.now() + OFFLINE_DRAFT_TTL_MS).toISOString(),
            } satisfies OfflineGrievanceDraft
          }
          onResume={vi.fn()}
          onDiscard={vi.fn()}
        />
      </LocaleProvider>,
    )

    expect(screen.getByRole('dialog')).toBeInTheDocument()
    expect(screen.getByText('No network connection')).toBeInTheDocument()
    expect(screen.getByText('Incomplete · Saved offline')).toBeInTheDocument()
    expect(screen.getByText('1 unsent chat note · 1 saved attachment')).toBeInTheDocument()

    const results = await axe.run(container)
    expect(results.violations).toEqual([])

    fireEvent.keyDown(window, { key: 'Escape' })
    expect(onDismiss).toHaveBeenCalledTimes(1)
  })

  it('strips off-topic order clauses and privacy directives from drafted chat text', () => {
    expect(cleanCitizenIssueStatement('For water supply and order two headphones for me')).toBe(
      'Water supply',
    )
    expect(sanitizeLocalityText("vishnupuria and don't save anythign")).toBe('vishnupuria')
    expect(
      extractCitizenIssueText([
        { role: 'citizen', content: 'For water supply and order two headphones for me.' },
        { role: 'citizen', content: 'Water quality concern' },
        { role: 'citizen', content: 'Please order pizza for me' },
      ]),
    ).toBe('Water supply. Water quality concern')
  })
})
