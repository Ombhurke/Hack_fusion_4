import {
  computeFileFingerprint,
  hasMeaningfulDraftContent,
  isDraftExpired,
  MAX_OFFLINE_ATTACHMENT_BYTES,
  MAX_OFFLINE_ATTACHMENTS,
  MAX_OFFLINE_TOTAL_ATTACHMENT_BYTES,
  OFFLINE_DRAFT_SCHEMA_VERSION,
  OFFLINE_DRAFT_TTL_MS,
  OFFLINE_DRAFT_UPDATED_EVENT,
  sanitizeDraftFields,
  validateDraftRecord,
  type OfflineAttachmentMeta,
  type OfflineDraftFields,
  type OfflineDraftSource,
  type OfflineDraftStorage,
  type OfflineGrievanceDraft,
  type OfflineStoredAttachmentRecord,
  type SaveAttachmentsResult,
} from './offlineDraftTypes'

export const OFFLINE_DRAFT_DB_NAME = 'loksuno_offline_drafts'
export const OFFLINE_DRAFT_DB_VERSION = 2
export const OFFLINE_DRAFT_STORE_NAME = 'grievance_drafts'
export const OFFLINE_DRAFT_ATTACHMENT_STORE_NAME = 'grievance_draft_attachments'
const FALLBACK_STORAGE_PREFIX = 'loksuno_offline_draft_fallback_v1:'

interface StoredAttachmentEnvelope {
  userId: string
  savedAt: string
  expiresAt: string
  files: OfflineStoredAttachmentRecord[]
}

let draftChannel: BroadcastChannel | null = null

function getDraftBroadcastChannel(): BroadcastChannel | null {
  if (typeof window === 'undefined' || typeof BroadcastChannel === 'undefined') {
    return null
  }
  if (!draftChannel) {
    try {
      draftChannel = new BroadcastChannel('loksuno_offline_drafts_channel')
    } catch {
      return null
    }
  }
  return draftChannel
}

export function notifyOfflineDraftChanged(userId: string, broadcast = true): void {
  if (typeof window === 'undefined') return
  window.dispatchEvent(
    new CustomEvent(OFFLINE_DRAFT_UPDATED_EVENT, { detail: { userId } }),
  )
  if (broadcast) {
    try {
      getDraftBroadcastChannel()?.postMessage({ userId, at: Date.now() })
    } catch {
      // Ignore closed/blocked BroadcastChannel
    }
  }
}

function getFallbackStorageKey(userId: string): string {
  return `${FALLBACK_STORAGE_PREFIX}${userId}`
}

function writeFallbackDraft(record: OfflineGrievanceDraft): boolean {
  if (typeof window === 'undefined' || !window.localStorage) return false
  try {
    window.localStorage.setItem(getFallbackStorageKey(record.userId), JSON.stringify(record))
    return true
  } catch {
    return false
  }
}

function readFallbackDraft(userId: string, nowMs: number): OfflineGrievanceDraft | null {
  if (typeof window === 'undefined' || !window.localStorage) return null
  try {
    const raw = window.localStorage.getItem(getFallbackStorageKey(userId))
    if (!raw) return null
    const parsed = JSON.parse(raw) as unknown
    const valid = validateDraftRecord(parsed, userId, nowMs)
    if (!valid) {
      window.localStorage.removeItem(getFallbackStorageKey(userId))
      return null
    }
    return valid
  } catch {
    return null
  }
}

function clearFallbackDraft(userId: string): void {
  if (typeof window === 'undefined' || !window.localStorage) return
  try {
    window.localStorage.removeItem(getFallbackStorageKey(userId))
  } catch {
    // ignore
  }
}

function openDraftDatabase(factory: IDBFactory): Promise<IDBDatabase> {
  return new Promise((resolve, reject) => {
    let request: IDBOpenDBRequest
    try {
      request = factory.open(OFFLINE_DRAFT_DB_NAME, OFFLINE_DRAFT_DB_VERSION)
    } catch (err) {
      reject(err instanceof Error ? err : new Error('Unable to open IndexedDB.'))
      return
    }

    request.onupgradeneeded = () => {
      const db = request.result
      if (!db.objectStoreNames.contains(OFFLINE_DRAFT_STORE_NAME)) {
        db.createObjectStore(OFFLINE_DRAFT_STORE_NAME, { keyPath: 'userId' })
      }
      if (!db.objectStoreNames.contains(OFFLINE_DRAFT_ATTACHMENT_STORE_NAME)) {
        db.createObjectStore(OFFLINE_DRAFT_ATTACHMENT_STORE_NAME, { keyPath: 'userId' })
      }
    }

    request.onsuccess = () => {
      resolve(request.result)
    }

    request.onerror = () => {
      reject(request.error ?? new Error('Failed to open IndexedDB draft database.'))
    }

    request.onblocked = () => {
      reject(new Error('IndexedDB draft database upgrade was blocked.'))
    }
  })
}

function runStoreRequest<T>(request: IDBRequest<T>): Promise<T> {
  return new Promise((resolve, reject) => {
    request.onsuccess = () => resolve(request.result)
    request.onerror = () => reject(request.error ?? new Error('IndexedDB request failed.'))
  })
}

function awaitTransaction(tx: IDBTransaction): Promise<void> {
  return new Promise((resolve, reject) => {
    tx.oncomplete = () => resolve()
    tx.onerror = () => reject(tx.error ?? new Error('IndexedDB transaction failed.'))
    tx.onabort = () => reject(tx.error ?? new Error('IndexedDB transaction aborted.'))
  })
}

async function readFileAsArrayBuffer(file: File): Promise<ArrayBuffer> {
  if (typeof file.arrayBuffer === 'function') {
    return file.arrayBuffer()
  }
  return new Promise<ArrayBuffer>((resolve, reject) => {
    const reader = new FileReader()
    reader.onload = () => resolve(reader.result as ArrayBuffer)
    reader.onerror = () => reject(new Error('Failed reading file bytes.'))
    reader.readAsArrayBuffer(file)
  })
}

export function createIndexedDbDraftStorage(
  rawIdbFactory?: IDBFactory | null,
): OfflineDraftStorage {
  const idbFactory: IDBFactory | null =
    rawIdbFactory === undefined
      ? typeof window !== 'undefined' && 'indexedDB' in window
        ? window.indexedDB
        : null
      : rawIdbFactory
  const canUseFallback = () =>
    typeof window !== 'undefined' && Boolean(window.localStorage)

  const isAvailable = () => Boolean(idbFactory) || (idbFactory !== null && canUseFallback())

  const withDb = async <T>(fn: (db: IDBDatabase) => Promise<T>): Promise<T> => {
    if (!idbFactory) {
      throw new Error('IndexedDB is unavailable in this browser environment.')
    }
    const db = await openDraftDatabase(idbFactory)
    try {
      return await fn(db)
    } finally {
      db.close()
    }
  }

  const clearDraftAttachments = async (userId: string): Promise<void> => {
    if (!userId || !idbFactory) return
    try {
      await withDb(async (db) => {
        if (!db.objectStoreNames.contains(OFFLINE_DRAFT_ATTACHMENT_STORE_NAME)) return
        const tx = db.transaction(OFFLINE_DRAFT_ATTACHMENT_STORE_NAME, 'readwrite')
        tx.objectStore(OFFLINE_DRAFT_ATTACHMENT_STORE_NAME).delete(userId)
        await awaitTransaction(tx)
      })
    } catch {
      // Best-effort cleanup
    }
  }

  const saveDraftAttachments = async (
    userId: string,
    files: File[],
  ): Promise<SaveAttachmentsResult> => {
    if (!userId || files.length === 0) {
      if (userId) await clearDraftAttachments(userId)
      return { persistedCount: 0, metas: [], skippedReasons: [], backend: idbFactory ? 'indexeddb' : 'unavailable' }
    }
    if (!idbFactory) {
      return {
        persistedCount: 0,
        metas: [],
        skippedReasons: ['IndexedDB is unavailable; attachments could not be saved offline.'],
        backend: 'unavailable',
      }
    }

    const skippedReasons: string[] = []
    const accepted: File[] = []
    let totalBytes = 0
    for (const file of files) {
      if (accepted.length >= MAX_OFFLINE_ATTACHMENTS) {
        skippedReasons.push(`${file.name}: max ${MAX_OFFLINE_ATTACHMENTS} files per offline draft`)
        continue
      }
      if (file.size > MAX_OFFLINE_ATTACHMENT_BYTES) {
        skippedReasons.push(`${file.name}: exceeds 10 MB offline limit`)
        continue
      }
      if (totalBytes + file.size > MAX_OFFLINE_TOTAL_ATTACHMENT_BYTES) {
        skippedReasons.push(`${file.name}: exceeds 25 MB total offline draft storage limit`)
        continue
      }
      totalBytes += file.size
      accepted.push(file)
    }

    const storedEntries: OfflineStoredAttachmentRecord[] = []
    const metas: OfflineAttachmentMeta[] = []
    for (const file of accepted) {
      try {
        const buffer = await readFileAsArrayBuffer(file)
        const fingerprint = computeFileFingerprint(file)
        const meta: OfflineAttachmentMeta = {
          id: fingerprint,
          name: file.name,
          type: file.type || 'application/octet-stream',
          size: file.size,
          lastModified: file.lastModified || Date.now(),
          fingerprint,
        }
        metas.push(meta)
        storedEntries.push({ ...meta, buffer })
      } catch {
        skippedReasons.push(`${file.name}: could not read file bytes`)
      }
    }

    if (storedEntries.length === 0) {
      await clearDraftAttachments(userId)
      return { persistedCount: 0, metas: [], skippedReasons, backend: 'indexeddb' }
    }

    try {
      await withDb(async (db) => {
        if (!db.objectStoreNames.contains(OFFLINE_DRAFT_ATTACHMENT_STORE_NAME)) {
          throw new Error('Attachment store unavailable in current database schema.')
        }
        const nowMs = Date.now()
        const envelope: StoredAttachmentEnvelope = {
          userId,
          savedAt: new Date(nowMs).toISOString(),
          expiresAt: new Date(nowMs + OFFLINE_DRAFT_TTL_MS).toISOString(),
          files: storedEntries,
        }
        const tx = db.transaction(OFFLINE_DRAFT_ATTACHMENT_STORE_NAME, 'readwrite')
        tx.objectStore(OFFLINE_DRAFT_ATTACHMENT_STORE_NAME).put(envelope)
        await awaitTransaction(tx)
      })
      return {
        persistedCount: storedEntries.length,
        metas,
        skippedReasons,
        backend: 'indexeddb',
      }
    } catch (err) {
      const reason = err instanceof Error ? err.message : 'IndexedDB quota or write error'
      return {
        persistedCount: 0,
        metas: [],
        skippedReasons: [...skippedReasons, `Offline attachment save failed (${reason}).`],
        backend: 'unavailable',
      }
    }
  }

  const loadDraftAttachments = async (userId: string): Promise<File[]> => {
    if (!userId || !idbFactory) return []
    try {
      return await withDb(async (db) => {
        if (!db.objectStoreNames.contains(OFFLINE_DRAFT_ATTACHMENT_STORE_NAME)) return []
        const tx = db.transaction(OFFLINE_DRAFT_ATTACHMENT_STORE_NAME, 'readonly')
        const raw = await runStoreRequest<StoredAttachmentEnvelope | undefined>(
          tx.objectStore(OFFLINE_DRAFT_ATTACHMENT_STORE_NAME).get(userId),
        )
        await awaitTransaction(tx)
        if (!raw || !Array.isArray(raw.files)) return []
        if (isDraftExpired({ expiresAt: raw.expiresAt })) {
          await clearDraftAttachments(userId)
          return []
        }
        return raw.files.map(
          (entry) =>
            new File([entry.buffer], entry.name, {
              type: entry.type || 'application/octet-stream',
              lastModified: entry.lastModified || Date.now(),
            }),
        )
      })
    } catch {
      return []
    }
  }

  const clearDraft = async (userId: string): Promise<void> => {
    if (!userId) return
    clearFallbackDraft(userId)
    if (idbFactory) {
      try {
        await withDb(async (db) => {
          const tx = db.transaction(OFFLINE_DRAFT_STORE_NAME, 'readwrite')
          tx.objectStore(OFFLINE_DRAFT_STORE_NAME).delete(userId)
          await awaitTransaction(tx)
        })
      } catch {
        // Best-effort clear
      }
      await clearDraftAttachments(userId)
    }
    notifyOfflineDraftChanged(userId)
  }

  const loadDraft = async (
    userId: string,
    nowMs = Date.now(),
  ): Promise<OfflineGrievanceDraft | null> => {
    if (!userId) return null
    let idbDraft: OfflineGrievanceDraft | null = null
    if (idbFactory) {
      try {
        idbDraft = await withDb(async (db) => {
          const tx = db.transaction(OFFLINE_DRAFT_STORE_NAME, 'readonly')
          const store = tx.objectStore(OFFLINE_DRAFT_STORE_NAME)
          const raw = await runStoreRequest<unknown>(store.get(userId))
          await awaitTransaction(tx)

          if (raw === undefined || raw === null) {
            return null
          }

          const validated = validateDraftRecord(raw, userId, nowMs)
          if (!validated) {
            const cleanupTx = db.transaction(OFFLINE_DRAFT_STORE_NAME, 'readwrite')
            cleanupTx.objectStore(OFFLINE_DRAFT_STORE_NAME).delete(userId)
            await awaitTransaction(cleanupTx)
            return null
          }

          return validated
        })
      } catch {
        idbDraft = null
      }
    }

    const fallbackDraft = idbFactory === null ? null : readFallbackDraft(userId, nowMs)
    if (idbDraft && fallbackDraft) {
      return Date.parse(fallbackDraft.savedAt) > Date.parse(idbDraft.savedAt)
        ? fallbackDraft
        : idbDraft
    }
    return idbDraft ?? fallbackDraft
  }

  const saveDraft = async (
    userId: string,
    fields: OfflineDraftFields,
    nowMs = Date.now(),
  ): Promise<OfflineGrievanceDraft | null> => {
    if (!userId) return null
    const sanitized = sanitizeDraftFields(fields)
    if (!hasMeaningfulDraftContent(sanitized)) {
      await clearDraft(userId)
      return null
    }
    if (!idbFactory) {
      throw new Error('IndexedDB is unavailable in this browser environment.')
    }

    const record: OfflineGrievanceDraft = {
      schemaVersion: OFFLINE_DRAFT_SCHEMA_VERSION,
      userId,
      status: 'LOCAL_DRAFT',
      ...sanitized,
      storageBackend: 'indexeddb',
      savedAt: new Date(nowMs).toISOString(),
      expiresAt: new Date(nowMs + OFFLINE_DRAFT_TTL_MS).toISOString(),
    }

    try {
      await withDb(async (db) => {
        const tx = db.transaction(OFFLINE_DRAFT_STORE_NAME, 'readwrite')
        tx.objectStore(OFFLINE_DRAFT_STORE_NAME).put(record)
        await awaitTransaction(tx)
      })
      clearFallbackDraft(userId)
      notifyOfflineDraftChanged(userId)
      return record
    } catch (err) {
      // Degrade cleanly to localStorage for text fields if IDB write fails (e.g. quota/private mode).
      const fallbackRecord: OfflineGrievanceDraft = {
        ...record,
        storageBackend: 'localstorage_fallback',
        attachmentsPersisted: false,
      }
      if (writeFallbackDraft(fallbackRecord)) {
        notifyOfflineDraftChanged(userId)
        return fallbackRecord
      }
      throw err
    }
  }

  const purgeExpiredDrafts = async (nowMs = Date.now()): Promise<number> => {
    let removed = 0
    if (typeof window !== 'undefined' && window.localStorage) {
      try {
        const keysToRemove: string[] = []
        for (let i = 0; i < window.localStorage.length; i += 1) {
          const key = window.localStorage.key(i)
          if (!key || !key.startsWith(FALLBACK_STORAGE_PREFIX)) continue
          const raw = window.localStorage.getItem(key)
          if (!raw) {
            keysToRemove.push(key)
            continue
          }
          try {
            const parsed = JSON.parse(raw) as Partial<OfflineGrievanceDraft>
            if (!parsed.expiresAt || isDraftExpired({ expiresAt: parsed.expiresAt }, nowMs)) {
              keysToRemove.push(key)
            }
          } catch {
            keysToRemove.push(key)
          }
        }
        keysToRemove.forEach((k) => {
          window.localStorage.removeItem(k)
          removed += 1
        })
      } catch {
        // ignore
      }
    }
    if (!idbFactory) return removed
    removed += await withDb(async (db) => {
      let count = 0
      const tx = db.transaction(OFFLINE_DRAFT_STORE_NAME, 'readwrite')
      const store = tx.objectStore(OFFLINE_DRAFT_STORE_NAME)
      const all = await runStoreRequest<unknown[]>(store.getAll())
      for (const entry of all) {
        if (!entry || typeof entry !== 'object') continue
        const rec = entry as Partial<OfflineGrievanceDraft>
        if (
          typeof rec.userId === 'string' &&
          (rec.schemaVersion !== OFFLINE_DRAFT_SCHEMA_VERSION ||
            typeof rec.expiresAt !== 'string' ||
            isDraftExpired({ expiresAt: rec.expiresAt }, nowMs))
        ) {
          store.delete(rec.userId)
          count += 1
        }
      }
      await awaitTransaction(tx)
      return count
    })
    return removed
  }

  return {
    isAvailable,
    loadDraft,
    saveDraft,
    clearDraft,
    purgeExpiredDrafts,
    saveDraftAttachments,
    loadDraftAttachments,
    clearDraftAttachments,
  }
}

export function createMemoryDraftStorage(
  initialDrafts: OfflineGrievanceDraft[] = [],
): OfflineDraftStorage {
  const store = new Map<string, OfflineGrievanceDraft>()
  const attachmentsStore = new Map<string, File[]>()
  for (const draft of initialDrafts) {
    store.set(draft.userId, draft)
  }

  return {
    isAvailable: () => true,
    async loadDraft(userId, nowMs = Date.now()) {
      if (!userId) return null
      const raw = store.get(userId)
      if (!raw) return null
      const valid = validateDraftRecord(raw, userId, nowMs)
      if (!valid) {
        store.delete(userId)
        return null
      }
      return valid
    },
    async saveDraft(userId, fields, nowMs = Date.now()) {
      if (!userId) return null
      const sanitized = sanitizeDraftFields(fields)
      if (!hasMeaningfulDraftContent(sanitized)) {
        store.delete(userId)
        return null
      }
      const record: OfflineGrievanceDraft = {
        schemaVersion: OFFLINE_DRAFT_SCHEMA_VERSION,
        userId,
        status: 'LOCAL_DRAFT',
        ...sanitized,
        storageBackend: sanitized.storageBackend ?? 'indexeddb',
        savedAt: new Date(nowMs).toISOString(),
        expiresAt: new Date(nowMs + OFFLINE_DRAFT_TTL_MS).toISOString(),
      }
      store.set(userId, record)
      notifyOfflineDraftChanged(userId, false)
      return record
    },
    async clearDraft(userId) {
      if (!userId) return
      store.delete(userId)
      attachmentsStore.delete(userId)
      notifyOfflineDraftChanged(userId, false)
    },
    async purgeExpiredDrafts(nowMs = Date.now()) {
      let removed = 0
      for (const [key, value] of store.entries()) {
        if (isDraftExpired(value, nowMs)) {
          store.delete(key)
          removed += 1
        }
      }
      return removed
    },
    async saveDraftAttachments(userId, files) {
      if (!userId) {
        return { persistedCount: 0, metas: [], skippedReasons: [], backend: 'indexeddb' }
      }
      const accepted = files.slice(0, MAX_OFFLINE_ATTACHMENTS)
      attachmentsStore.set(userId, [...accepted])
      const metas = accepted.map((file) => {
        const fingerprint = computeFileFingerprint(file)
        return {
          id: fingerprint,
          name: file.name,
          type: file.type || 'application/octet-stream',
          size: file.size,
          lastModified: file.lastModified || Date.now(),
          fingerprint,
        }
      })
      return {
        persistedCount: accepted.length,
        metas,
        skippedReasons:
          files.length > MAX_OFFLINE_ATTACHMENTS
            ? [`Only first ${MAX_OFFLINE_ATTACHMENTS} files saved offline.`]
            : [],
        backend: 'indexeddb',
      }
    },
    async loadDraftAttachments(userId) {
      return [...(attachmentsStore.get(userId) ?? [])]
    },
    async clearDraftAttachments(userId) {
      attachmentsStore.delete(userId)
    },
  }
}

export async function mergeOfflineDraftUpdate(
  userId: string,
  patch: Partial<OfflineDraftFields>,
  source: OfflineDraftSource,
  files?: File[],
  storage: OfflineDraftStorage = getDefaultOfflineDraftStorage(),
): Promise<OfflineGrievanceDraft | null> {
  if (!userId) return null
  const existing = await storage.loadDraft(userId).catch(() => null)
  const mergedSource: OfflineDraftSource =
    existing?.draftSource && existing.draftSource !== source ? 'chat+form' : source

  const mergedPending = (() => {
    const prev = existing?.pendingChatMessages ?? []
    const next = patch.pendingChatMessages ?? []
    if (prev.length === 0 && next.length === 0) return undefined
    const seen = new Set(prev.map((m) => m.id))
    const combined = [...prev]
    for (const msg of next) {
      if (!seen.has(msg.id)) {
        seen.add(msg.id)
        combined.push(msg)
      }
    }
    return combined
  })()

  let attachmentMetas = existing?.attachmentMetas
  let attachmentsPersisted = existing?.attachmentsPersisted
  if (files && files.length > 0 && storage.saveDraftAttachments) {
    const res = await storage.saveDraftAttachments(userId, files)
    if (res.metas.length > 0) {
      attachmentMetas = res.metas
      attachmentsPersisted = res.backend === 'indexeddb'
    } else if (res.backend === 'unavailable') {
      attachmentsPersisted = false
    }
  }

  const pickNonEmpty = (nextVal: string | undefined, prevVal: string | undefined): string =>
    nextVal && nextVal.trim() ? nextVal : (prevVal ?? '')

  const mergedFields: OfflineDraftFields = {
    title: pickNonEmpty(patch.title, existing?.title),
    categoryName: pickNonEmpty(patch.categoryName, existing?.categoryName),
    categoryId: pickNonEmpty(patch.categoryId, existing?.categoryId),
    description: pickNonEmpty(patch.description, existing?.description),
    jurisdictionId: pickNonEmpty(patch.jurisdictionId, existing?.jurisdictionId),
    locality: pickNonEmpty(patch.locality, existing?.locality),
    incidentDate: pickNonEmpty(patch.incidentDate, existing?.incidentDate),
    incidentDuration: (patch.incidentDuration || existing?.incidentDuration || '') as OfflineDraftFields['incidentDuration'],
    referenceNumber: pickNonEmpty(patch.referenceNumber, existing?.referenceNumber),
    desiredOutcome: pickNonEmpty(patch.desiredOutcome, existing?.desiredOutcome),
    draftSource: mergedSource,
    offlineState: patch.offlineState ?? 'incomplete_offline',
    idempotencyKey: patch.idempotencyKey ?? existing?.idempotencyKey,
    lastError: patch.lastError !== undefined ? patch.lastError : existing?.lastError,
    retryCount: patch.retryCount ?? existing?.retryCount,
    pendingChatMessages: mergedPending,
    locationPin: patch.locationPin !== undefined ? patch.locationPin : existing?.locationPin,
    confirmedRouting: patch.confirmedRouting ?? existing?.confirmedRouting ?? false,
    attachmentMetas,
    attachmentsPersisted,
  }

  return storage.saveDraft(userId, mergedFields)
}

let defaultStorageInstance: OfflineDraftStorage | null = null

export function getDefaultOfflineDraftStorage(): OfflineDraftStorage {
  if (!defaultStorageInstance) {
    defaultStorageInstance = createIndexedDbDraftStorage()
  }
  return defaultStorageInstance
}
