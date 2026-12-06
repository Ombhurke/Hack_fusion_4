import { createWebCryptoProvider, type EncryptedEnvelope, type FieldCaptureCryptoProvider } from './fieldCaptureCrypto'
import {
  FIELD_CAPTURE_SCHEMA_VERSION,
  isUnsynchronisedStatus,
  MAX_FIELD_CAPTURE_QUEUE_BYTES,
  MAX_FIELD_CAPTURE_QUEUE_ITEMS,
  type FieldCaptureDraftItem,
} from './fieldCaptureTypes'

export const FIELD_CAPTURE_DB_NAME = 'loksuno_field_capture_v1'
export const FIELD_CAPTURE_DB_VERSION = 2
export const FIELD_CAPTURE_STORE_NAME = 'field_capture_outbox'
export const FIELD_CAPTURE_KEY_STORE_NAME = 'field_capture_keys'

interface StoredOutboxRecord {
  idempotencyKey: string
  actorUserId: string
  schemaVersion: number
  updatedAt: string
  encrypted: boolean
  envelope?: EncryptedEnvelope
  plaintext?: FieldCaptureDraftItem
}

export class FieldCaptureStorageError extends Error {
  code: 'UNAVAILABLE' | 'QUOTA_EXCEEDED' | 'CORRUPT_OR_UNREADABLE'

  constructor(code: 'UNAVAILABLE' | 'QUOTA_EXCEEDED' | 'CORRUPT_OR_UNREADABLE', message: string) {
    super(message)
    this.name = 'FieldCaptureStorageError'
    this.code = code
  }
}

export interface FieldCaptureStorage {
  isAvailable: () => boolean
  listItems: (actorUserId: string) => Promise<FieldCaptureDraftItem[]>
  saveItem: (item: FieldCaptureDraftItem) => Promise<FieldCaptureDraftItem>
  deleteItem: (actorUserId: string, idempotencyKey: string) => Promise<void>
  clearActorItems: (actorUserId: string) => Promise<number>
  countUnsynchronised: (actorUserId: string) => Promise<number>
}

function openOutboxDatabase(factory: IDBFactory): Promise<IDBDatabase> {
  return new Promise((resolve, reject) => {
    let request: IDBOpenDBRequest
    try {
      request = factory.open(FIELD_CAPTURE_DB_NAME, FIELD_CAPTURE_DB_VERSION)
    } catch (err) {
      reject(
        new FieldCaptureStorageError(
          'UNAVAILABLE',
          err instanceof Error ? err.message : 'Unable to open IndexedDB.',
        ),
      )
      return
    }

    request.onupgradeneeded = () => {
      const db = request.result
      if (!db.objectStoreNames.contains(FIELD_CAPTURE_STORE_NAME)) {
        const store = db.createObjectStore(FIELD_CAPTURE_STORE_NAME, {
          keyPath: 'idempotencyKey',
        })
        store.createIndex('actorUserId', 'actorUserId', { unique: false })
      }
      if (!db.objectStoreNames.contains(FIELD_CAPTURE_KEY_STORE_NAME)) {
        db.createObjectStore(FIELD_CAPTURE_KEY_STORE_NAME, { keyPath: 'keyId' })
      }
    }

    request.onsuccess = () => resolve(request.result)
    request.onerror = () =>
      reject(
        new FieldCaptureStorageError(
          'UNAVAILABLE',
          request.error?.message ?? 'Failed to open IndexedDB outbox.',
        ),
      )
  })
}

function runRequest<T>(request: IDBRequest<T>): Promise<T> {
  return new Promise((resolve, reject) => {
    request.onsuccess = () => resolve(request.result)
    request.onerror = () => {
      const err = request.error
      if (err?.name === 'QuotaExceededError') {
        reject(new FieldCaptureStorageError('QUOTA_EXCEEDED', 'Local browser storage quota exceeded.'))
        return
      }
      reject(
        new FieldCaptureStorageError(
          'UNAVAILABLE',
          err?.message ?? 'IndexedDB request failed.',
        ),
      )
    }
  })
}

function awaitTx(tx: IDBTransaction): Promise<void> {
  return new Promise((resolve, reject) => {
    tx.oncomplete = () => resolve()
    tx.onerror = () => {
      const err = tx.error
      if (err?.name === 'QuotaExceededError') {
        reject(new FieldCaptureStorageError('QUOTA_EXCEEDED', 'Local browser storage quota exceeded.'))
        return
      }
      reject(
        new FieldCaptureStorageError('UNAVAILABLE', err?.message ?? 'IndexedDB transaction failed.'),
      )
    }
    tx.onabort = () =>
      reject(
        new FieldCaptureStorageError('UNAVAILABLE', tx.error?.message ?? 'IndexedDB transaction aborted.'),
      )
  })
}

export function createFieldCaptureStorage(options?: {
  idbFactory?: IDBFactory | null
  cryptoProvider?: FieldCaptureCryptoProvider
}): FieldCaptureStorage {
  const idbFactory =
    options?.idbFactory !== undefined
      ? options.idbFactory
      : typeof window !== 'undefined' && 'indexedDB' in window
        ? window.indexedDB
        : null
  const withDb = async <T>(fn: (db: IDBDatabase) => Promise<T>): Promise<T> => {
    if (!idbFactory) {
      throw new FieldCaptureStorageError('UNAVAILABLE', 'IndexedDB is unavailable in this browser.')
    }
    const db = await openOutboxDatabase(idbFactory)
    try {
      return await fn(db)
    } finally {
      db.close()
    }
  }

  const cryptoProvider =
    options?.cryptoProvider ??
    createWebCryptoProvider(
      idbFactory
        ? {
            loadKey: async (keyId: string) =>
              withDb(async (db) => {
                if (!db.objectStoreNames.contains(FIELD_CAPTURE_KEY_STORE_NAME)) return null
                const tx = db.transaction(FIELD_CAPTURE_KEY_STORE_NAME, 'readonly')
                const store = tx.objectStore(FIELD_CAPTURE_KEY_STORE_NAME)
                const entry = await runRequest<{ keyId: string; key: CryptoKey } | undefined>(
                  store.get(keyId),
                )
                await awaitTx(tx)
                return entry?.key ?? null
              }),
            saveKey: async (keyId: string, key: CryptoKey) =>
              withDb(async (db) => {
                if (!db.objectStoreNames.contains(FIELD_CAPTURE_KEY_STORE_NAME)) return
                const tx = db.transaction(FIELD_CAPTURE_KEY_STORE_NAME, 'readwrite')
                const store = tx.objectStore(FIELD_CAPTURE_KEY_STORE_NAME)
                await runRequest(store.put({ keyId, key }))
                await awaitTx(tx)
              }),
          }
        : undefined,
    )

  const isAvailable = () => Boolean(idbFactory)

  const decodeRecord = async (
    raw: StoredOutboxRecord,
    expectedActorId: string,
  ): Promise<FieldCaptureDraftItem | null> => {
    if (
      !raw ||
      raw.actorUserId !== expectedActorId ||
      raw.schemaVersion !== FIELD_CAPTURE_SCHEMA_VERSION
    ) {
      return null
    }
    if (raw.encrypted && raw.envelope) {
      return cryptoProvider.decryptJson<FieldCaptureDraftItem>(raw.envelope, expectedActorId)
    }
    return raw.plaintext ?? null
  }

  const listItems = async (actorUserId: string): Promise<FieldCaptureDraftItem[]> => {
    if (!actorUserId) return []
    const records = await withDb(async (db) => {
      const tx = db.transaction(FIELD_CAPTURE_STORE_NAME, 'readonly')
      const store = tx.objectStore(FIELD_CAPTURE_STORE_NAME)
      const all = await runRequest<StoredOutboxRecord[]>(store.getAll())
      await awaitTx(tx)
      return all
    })

    const decoded: FieldCaptureDraftItem[] = []
    for (const rec of records) {
      try {
        const item = await decodeRecord(rec, actorUserId)
        if (item) decoded.push(item)
      } catch {
        // Isolate individual unreadable/corrupt drafts so the remaining valid queue stays accessible
      }
    }
    return decoded.sort((a, b) => b.updatedAt.localeCompare(a.updatedAt))
  }

  const saveItem = async (item: FieldCaptureDraftItem): Promise<FieldCaptureDraftItem> => {
    const serializedBytes = new TextEncoder().encode(JSON.stringify(item)).byteLength
    if (serializedBytes > MAX_FIELD_CAPTURE_QUEUE_BYTES) {
      throw new FieldCaptureStorageError(
        'QUOTA_EXCEEDED',
        'Capture payload exceeds maximum bounded local storage size.',
      )
    }

    const existing = await listItems(item.actorUserId)
    const isUpdate = existing.some((e) => e.idempotencyKey === item.idempotencyKey)
    if (!isUpdate && existing.length >= MAX_FIELD_CAPTURE_QUEUE_ITEMS) {
      throw new FieldCaptureStorageError(
        'QUOTA_EXCEEDED',
        `Local capture queue limit (${MAX_FIELD_CAPTURE_QUEUE_ITEMS} items) reached. Sync or clear old items first.`,
      )
    }

    const totalBytes =
      existing
        .filter((e) => e.idempotencyKey !== item.idempotencyKey)
        .reduce((sum, e) => sum + new TextEncoder().encode(JSON.stringify(e)).byteLength, 0) +
      serializedBytes
    if (totalBytes > MAX_FIELD_CAPTURE_QUEUE_BYTES) {
      throw new FieldCaptureStorageError(
        'QUOTA_EXCEEDED',
        'Local capture queue byte budget exceeded.',
      )
    }

    const envelope = await cryptoProvider.encryptJson(item, item.actorUserId)
    const record: StoredOutboxRecord = envelope
      ? {
          idempotencyKey: item.idempotencyKey,
          actorUserId: item.actorUserId,
          schemaVersion: FIELD_CAPTURE_SCHEMA_VERSION,
          updatedAt: item.updatedAt,
          encrypted: true,
          envelope,
        }
      : {
          idempotencyKey: item.idempotencyKey,
          actorUserId: item.actorUserId,
          schemaVersion: FIELD_CAPTURE_SCHEMA_VERSION,
          updatedAt: item.updatedAt,
          encrypted: false,
          plaintext: item,
        }

    await withDb(async (db) => {
      const tx = db.transaction(FIELD_CAPTURE_STORE_NAME, 'readwrite')
      const store = tx.objectStore(FIELD_CAPTURE_STORE_NAME)
      await runRequest(store.put(record))
      await awaitTx(tx)
    })

    return item
  }

  const deleteItem = async (actorUserId: string, idempotencyKey: string): Promise<void> => {
    const items = await listItems(actorUserId)
    if (!items.some((i) => i.idempotencyKey === idempotencyKey)) return
    await withDb(async (db) => {
      const tx = db.transaction(FIELD_CAPTURE_STORE_NAME, 'readwrite')
      const store = tx.objectStore(FIELD_CAPTURE_STORE_NAME)
      await runRequest(store.delete(idempotencyKey))
      await awaitTx(tx)
    })
  }

  const clearActorItems = async (actorUserId: string): Promise<number> => {
    const items = await listItems(actorUserId)
    if (items.length === 0) return 0
    await withDb(async (db) => {
      const tx = db.transaction(FIELD_CAPTURE_STORE_NAME, 'readwrite')
      const store = tx.objectStore(FIELD_CAPTURE_STORE_NAME)
      for (const item of items) {
        store.delete(item.idempotencyKey)
      }
      await awaitTx(tx)
    })
    return items.length
  }

  const countUnsynchronised = async (actorUserId: string): Promise<number> => {
    const items = await listItems(actorUserId)
    return items.filter((item) => isUnsynchronisedStatus(item.status)).length
  }

  return {
    isAvailable,
    listItems,
    saveItem,
    deleteItem,
    clearActorItems,
    countUnsynchronised,
  }
}
