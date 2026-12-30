import type { IncidentDurationCode } from '../../types/citizen'

export const OFFLINE_DRAFT_SCHEMA_VERSION = 2 as const
export const OFFLINE_DRAFT_TTL_MS = 7 * 24 * 60 * 60 * 1000 // 7 days
export const OFFLINE_DRAFT_UPDATED_EVENT = 'loksuno:offline-draft-updated'

export const MAX_OFFLINE_ATTACHMENTS = 5
export const MAX_OFFLINE_ATTACHMENT_BYTES = 10 * 1024 * 1024 // 10 MB per file
export const MAX_OFFLINE_TOTAL_ATTACHMENT_BYTES = 25 * 1024 * 1024 // 25 MB total
export const MAX_PENDING_CHAT_MESSAGES = 30

const VALID_INCIDENT_DURATIONS = new Set<string>([
  'today_new',
  'days_1_7',
  'weeks_1_4',
  'months_1_6',
  'months_6_plus',
  'ongoing',
  'unknown',
])

export type OfflineDraftState =
  | 'incomplete_offline'
  | 'queued_for_sync'
  | 'syncing'
  | 'sync_failed'

export type OfflineDraftSource = 'form' | 'chat' | 'chat+form'

export interface OfflinePendingChatMessage {
  id: string
  text: string
  createdAt: string
}

export interface OfflineLocationPin {
  lat: number
  lng: number
  accuracyMetres: number | null
  capturedAt: string
  displayAddress?: string | null
}

export interface OfflineAttachmentMeta {
  id: string
  name: string
  type: string
  size: number
  lastModified: number
  fingerprint: string
}

export interface OfflineStoredAttachmentRecord extends OfflineAttachmentMeta {
  buffer: ArrayBuffer
}

export interface OfflineDraftFields {
  title: string
  categoryName: string
  categoryId: string
  description: string
  jurisdictionId: string
  locality: string
  incidentDate?: string
  incidentDuration?: IncidentDurationCode | ''
  referenceNumber?: string
  desiredOutcome?: string
  draftSource?: OfflineDraftSource
  offlineState?: OfflineDraftState
  idempotencyKey?: string
  lastError?: string | null
  retryCount?: number
  pendingChatMessages?: OfflinePendingChatMessage[]
  locationPin?: OfflineLocationPin | null
  confirmedRouting?: boolean
  attachmentMetas?: OfflineAttachmentMeta[]
  storageBackend?: 'indexeddb' | 'localstorage_fallback'
  attachmentsPersisted?: boolean
}

export interface OfflineGrievanceDraft extends OfflineDraftFields {
  schemaVersion: typeof OFFLINE_DRAFT_SCHEMA_VERSION | 1
  userId: string
  status: 'LOCAL_DRAFT'
  savedAt: string
  expiresAt: string
}

export interface SaveAttachmentsResult {
  persistedCount: number
  metas: OfflineAttachmentMeta[]
  skippedReasons: string[]
  backend: 'indexeddb' | 'unavailable'
}

export interface OfflineDraftStorage {
  isAvailable: () => boolean
  loadDraft: (userId: string, nowMs?: number) => Promise<OfflineGrievanceDraft | null>
  saveDraft: (
    userId: string,
    fields: OfflineDraftFields,
    nowMs?: number,
  ) => Promise<OfflineGrievanceDraft | null>
  clearDraft: (userId: string) => Promise<void>
  purgeExpiredDrafts: (nowMs?: number) => Promise<number>
  saveDraftAttachments?: (userId: string, files: File[]) => Promise<SaveAttachmentsResult>
  loadDraftAttachments?: (userId: string) => Promise<File[]>
  clearDraftAttachments?: (userId: string) => Promise<void>
}

export const EMPTY_DRAFT_FIELDS: OfflineDraftFields = {
  title: '',
  categoryName: '',
  categoryId: '',
  description: '',
  jurisdictionId: '',
  locality: '',
  incidentDate: '',
  incidentDuration: '',
  referenceNumber: '',
  desiredOutcome: '',
}

export function generateDraftIdempotencyKey(): string {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
    return crypto.randomUUID()
  }
  return `offline-${Date.now()}-${Math.random().toString(36).slice(2, 12)}`
}

export function computeFileFingerprint(file: Pick<File, 'name' | 'size' | 'lastModified' | 'type'>): string {
  return `${file.name}:${file.size}:${file.lastModified}:${file.type || 'application/octet-stream'}`
}

function stripUnsafeControlChars(raw: string, allowNewlines: boolean): string {
  if (allowNewlines) {
    // Preserve \n and \t for multiline descriptions; strip other ASCII control chars
    // eslint-disable-next-line no-control-regex
    return raw.replace(/[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]/g, '')
  }
  // eslint-disable-next-line no-control-regex
  return raw.replace(/[\x00-\x1f\x7f]/g, '')
}

function sanitizePendingChatMessages(
  raw: unknown,
): OfflinePendingChatMessage[] | undefined {
  if (!Array.isArray(raw) || raw.length === 0) return undefined
  const out: OfflinePendingChatMessage[] = []
  for (const item of raw) {
    if (!item || typeof item !== 'object') continue
    const rec = item as Partial<OfflinePendingChatMessage>
    const text = stripUnsafeControlChars(String(rec.text ?? ''), true).trim().slice(0, 1500)
    if (!text) continue
    out.push({
      id: stripUnsafeControlChars(String(rec.id ?? `msg-${out.length}`), false).slice(0, 80),
      text,
      createdAt:
        typeof rec.createdAt === 'string' && Number.isFinite(Date.parse(rec.createdAt))
          ? rec.createdAt
          : new Date().toISOString(),
    })
  }
  return out.length > 0 ? out.slice(-MAX_PENDING_CHAT_MESSAGES) : undefined
}

function sanitizeLocationPin(raw: unknown): OfflineLocationPin | null | undefined {
  if (raw === undefined) return undefined
  if (raw === null) return null
  if (typeof raw !== 'object') return undefined
  const rec = raw as Partial<OfflineLocationPin>
  const lat = Number(rec.lat)
  const lng = Number(rec.lng)
  if (!Number.isFinite(lat) || !Number.isFinite(lng) || lat < -90 || lat > 90 || lng < -180 || lng > 180) {
    return undefined
  }
  const acc = rec.accuracyMetres === null || rec.accuracyMetres === undefined ? null : Number(rec.accuracyMetres)
  return {
    lat,
    lng,
    accuracyMetres: acc !== null && Number.isFinite(acc) ? acc : null,
    capturedAt:
      typeof rec.capturedAt === 'string' && Number.isFinite(Date.parse(rec.capturedAt))
        ? rec.capturedAt
        : new Date().toISOString(),
    displayAddress:
      typeof rec.displayAddress === 'string' && rec.displayAddress.trim()
        ? stripUnsafeControlChars(rec.displayAddress, false).slice(0, 300)
        : null,
  }
}

function sanitizeAttachmentMetas(raw: unknown): OfflineAttachmentMeta[] | undefined {
  if (!Array.isArray(raw) || raw.length === 0) return undefined
  const out: OfflineAttachmentMeta[] = []
  for (const item of raw) {
    if (!item || typeof item !== 'object') continue
    const rec = item as Partial<OfflineAttachmentMeta>
    const name = stripUnsafeControlChars(String(rec.name ?? ''), false).trim().slice(0, 180)
    const size = Number(rec.size)
    if (!name || !Number.isFinite(size) || size < 0) continue
    out.push({
      id: stripUnsafeControlChars(String(rec.id ?? name), false).slice(0, 120),
      name,
      type: stripUnsafeControlChars(String(rec.type ?? 'application/octet-stream'), false).slice(0, 100),
      size,
      lastModified: Number.isFinite(Number(rec.lastModified)) ? Number(rec.lastModified) : 0,
      fingerprint: stripUnsafeControlChars(String(rec.fingerprint ?? `${name}:${size}`), false).slice(0, 260),
    })
  }
  return out.length > 0 ? out.slice(0, MAX_OFFLINE_ATTACHMENTS) : undefined
}

const VALID_OFFLINE_STATES = new Set<OfflineDraftState>([
  'incomplete_offline',
  'queued_for_sync',
  'syncing',
  'sync_failed',
])

const VALID_DRAFT_SOURCES = new Set<OfflineDraftSource>(['form', 'chat', 'chat+form'])

export function sanitizeDraftFields(fields: Partial<OfflineDraftFields>): OfflineDraftFields {
  const rawDate = stripUnsafeControlChars(String(fields.incidentDate ?? ''), false).trim()
  const incidentDate = /^\d{4}-\d{2}-\d{2}$/.test(rawDate) ? rawDate : ''
  const rawDur = stripUnsafeControlChars(String(fields.incidentDuration ?? ''), false).trim()
  const incidentDuration = VALID_INCIDENT_DURATIONS.has(rawDur)
    ? (rawDur as IncidentDurationCode)
    : ''
  const offlineState =
    fields.offlineState && VALID_OFFLINE_STATES.has(fields.offlineState)
      ? fields.offlineState
      : undefined
  const draftSource =
    fields.draftSource && VALID_DRAFT_SOURCES.has(fields.draftSource)
      ? fields.draftSource
      : undefined
  const pendingChatMessages = sanitizePendingChatMessages(fields.pendingChatMessages)
  const locationPin = sanitizeLocationPin(fields.locationPin)
  const attachmentMetas = sanitizeAttachmentMetas(fields.attachmentMetas)
  const idempotencyKey =
    typeof fields.idempotencyKey === 'string' && fields.idempotencyKey.trim()
      ? stripUnsafeControlChars(fields.idempotencyKey.trim(), false).slice(0, 120)
      : undefined
  const lastError =
    fields.lastError === null
      ? null
      : typeof fields.lastError === 'string' && fields.lastError.trim()
        ? stripUnsafeControlChars(fields.lastError.trim(), false).slice(0, 400)
        : undefined
  const retryCount =
    typeof fields.retryCount === 'number' && Number.isFinite(fields.retryCount) && fields.retryCount >= 0
      ? Math.min(20, Math.floor(fields.retryCount))
      : undefined

  return {
    title: stripUnsafeControlChars(String(fields.title ?? ''), false).slice(0, 200),
    categoryName: stripUnsafeControlChars(String(fields.categoryName ?? ''), false).slice(0, 160),
    categoryId: stripUnsafeControlChars(String(fields.categoryId ?? ''), false).slice(0, 32),
    description: stripUnsafeControlChars(String(fields.description ?? ''), true).slice(0, 5000),
    jurisdictionId: stripUnsafeControlChars(String(fields.jurisdictionId ?? ''), false).slice(
      0,
      64,
    ),
    locality: stripUnsafeControlChars(String(fields.locality ?? ''), false).slice(0, 200),
    incidentDate,
    incidentDuration,
    referenceNumber: stripUnsafeControlChars(String(fields.referenceNumber ?? ''), false).slice(
      0,
      100,
    ),
    desiredOutcome: stripUnsafeControlChars(String(fields.desiredOutcome ?? ''), true).slice(
      0,
      500,
    ),
    ...(draftSource ? { draftSource } : {}),
    ...(offlineState ? { offlineState } : {}),
    ...(idempotencyKey ? { idempotencyKey } : {}),
    ...(lastError !== undefined ? { lastError } : {}),
    ...(retryCount !== undefined ? { retryCount } : {}),
    ...(pendingChatMessages ? { pendingChatMessages } : {}),
    ...(locationPin !== undefined ? { locationPin } : {}),
    ...(fields.confirmedRouting !== undefined ? { confirmedRouting: Boolean(fields.confirmedRouting) } : {}),
    ...(attachmentMetas ? { attachmentMetas } : {}),
    ...(fields.storageBackend ? { storageBackend: fields.storageBackend } : {}),
    ...(fields.attachmentsPersisted !== undefined
      ? { attachmentsPersisted: Boolean(fields.attachmentsPersisted) }
      : {}),
  }
}

export function hasMeaningfulDraftContent(fields: OfflineDraftFields): boolean {
  return Boolean(
    fields.title.trim() ||
      fields.categoryName.trim() ||
      fields.categoryId.trim() ||
      fields.description.trim() ||
      fields.jurisdictionId.trim() ||
      fields.locality.trim() ||
      (fields.incidentDate ?? '').trim() ||
      (fields.incidentDuration ?? '').trim() ||
      (fields.referenceNumber ?? '').trim() ||
      (fields.desiredOutcome ?? '').trim() ||
      (fields.pendingChatMessages?.length ?? 0) > 0 ||
      (fields.attachmentMetas?.length ?? 0) > 0 ||
      Boolean(fields.locationPin),
  )
}

export function isDraftExpired(
  draft: Pick<OfflineGrievanceDraft, 'expiresAt'>,
  nowMs = Date.now(),
): boolean {
  const expiresMs = Date.parse(draft.expiresAt)
  if (!Number.isFinite(expiresMs)) {
    return true
  }
  return expiresMs <= nowMs
}

export function validateDraftRecord(
  raw: unknown,
  expectedUserId: string,
  nowMs = Date.now(),
): OfflineGrievanceDraft | null {
  if (!raw || typeof raw !== 'object') {
    return null
  }
  const candidate = raw as Partial<OfflineGrievanceDraft> & { schemaVersion?: unknown }
  if (
    (candidate.schemaVersion !== OFFLINE_DRAFT_SCHEMA_VERSION && candidate.schemaVersion !== 1) ||
    candidate.status !== 'LOCAL_DRAFT' ||
    typeof candidate.userId !== 'string' ||
    candidate.userId !== expectedUserId
  ) {
    return null
  }
  if (typeof candidate.savedAt !== 'string' || !Number.isFinite(Date.parse(candidate.savedAt))) {
    return null
  }
  if (
    typeof candidate.expiresAt !== 'string' ||
    isDraftExpired({ expiresAt: candidate.expiresAt }, nowMs)
  ) {
    return null
  }

  const sanitized = sanitizeDraftFields(candidate)
  if (!hasMeaningfulDraftContent(sanitized)) {
    return null
  }

  return {
    schemaVersion: OFFLINE_DRAFT_SCHEMA_VERSION,
    userId: expectedUserId,
    status: 'LOCAL_DRAFT',
    ...sanitized,
    savedAt: candidate.savedAt,
    expiresAt: candidate.expiresAt,
  }
}

export function isDraftReadyToQueue(fields: Partial<OfflineDraftFields>): boolean {
  return Boolean(
    (fields.title ?? '').trim().length >= 5 &&
      (fields.categoryId ?? '').trim().length > 0 &&
      (fields.description ?? '').trim().length >= 15 &&
      (fields.jurisdictionId ?? '').trim().length > 0 &&
      (fields.locality ?? '').trim().length >= 2 &&
      Boolean(fields.confirmedRouting),
  )
}
