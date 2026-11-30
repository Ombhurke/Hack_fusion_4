export const OFFLINE_DRAFT_SCHEMA_VERSION = 1 as const
export const OFFLINE_DRAFT_TTL_MS = 7 * 24 * 60 * 60 * 1000 // 7 days

export interface OfflineDraftFields {
  title: string
  categoryName: string
  categoryId: string
  description: string
  jurisdictionId: string
  locality: string
}

export interface OfflineGrievanceDraft extends OfflineDraftFields {
  schemaVersion: typeof OFFLINE_DRAFT_SCHEMA_VERSION
  userId: string
  status: 'LOCAL_DRAFT'
  savedAt: string
  expiresAt: string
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
}

export const EMPTY_DRAFT_FIELDS: OfflineDraftFields = {
  title: '',
  categoryName: '',
  categoryId: '',
  description: '',
  jurisdictionId: '',
  locality: '',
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

export function sanitizeDraftFields(fields: Partial<OfflineDraftFields>): OfflineDraftFields {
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
  }
}

export function hasMeaningfulDraftContent(fields: OfflineDraftFields): boolean {
  return Boolean(
    fields.title.trim() ||
      fields.categoryName.trim() ||
      fields.categoryId.trim() ||
      fields.description.trim() ||
      fields.jurisdictionId.trim() ||
      fields.locality.trim(),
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
  const candidate = raw as Partial<OfflineGrievanceDraft>
  if (
    candidate.schemaVersion !== OFFLINE_DRAFT_SCHEMA_VERSION ||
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
