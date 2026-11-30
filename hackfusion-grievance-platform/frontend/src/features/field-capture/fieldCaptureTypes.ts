export const FIELD_CAPTURE_SCHEMA_VERSION = 1 as const
export const MAX_FIELD_CAPTURE_QUEUE_ITEMS = 50
export const MAX_FIELD_CAPTURE_QUEUE_BYTES = 5 * 1024 * 1024 // 5 MiB

export const ALLOWED_C1_MIME_TYPES = [
  'image/jpeg',
  'image/png',
  'image/webp',
  'application/pdf',
] as const

export type AllowedC1MimeType = (typeof ALLOWED_C1_MIME_TYPES)[number]
export const MAX_C1_ATTACHMENT_BYTES = 10 * 1024 * 1024 // 10 MiB

export type FieldCaptureSyncStatus =
  | 'LOCAL_DRAFT'
  | 'READY_TO_SYNC'
  | 'SYNCING'
  | 'SYNC_FAILED'
  | 'CONFLICT'
  | 'AUTH_EXPIRED'
  | 'SERVER_ACCEPTED'

export interface FieldCaptureLocationDraft {
  consentGranted: true
  latitude: number
  longitude: number
  accuracyMetres: number
  capturedAt: string
}

export interface FieldCaptureAttachmentDraft {
  filename: string
  mimeType: AllowedC1MimeType
  byteSize: number
  sha256: string
  uploadStatus: 'LOCAL_QUEUED_NOT_UPLOADED'
}

export interface FieldCaptureConflictInfo {
  serverVersion: number
  clientBaseVersion: number | null
  serverTitle: string
  serverStatus: string
  reason: string
}

export interface FieldCaptureDraftItem {
  schemaVersion: typeof FIELD_CAPTURE_SCHEMA_VERSION
  idempotencyKey: string
  actorUserId: string
  status: FieldCaptureSyncStatus
  title: string
  categoryId: string
  subcategory: string
  description: string
  jurisdictionId: string
  locality: string
  location: FieldCaptureLocationDraft | null
  attachments: FieldCaptureAttachmentDraft[]
  clientCapturedAt: string
  updatedAt: string
  clientBaseVersion: number | null
  serverVersion: number | null
  serverTrackingRef: string | null
  serverAcceptedAt: string | null
  lastError: string | null
  conflictDetail: FieldCaptureConflictInfo | null
}

export function isUnsynchronisedStatus(status: FieldCaptureSyncStatus): boolean {
  return status !== 'SERVER_ACCEPTED'
}

export function isAllowedC1Attachment(
  mimeType: string,
  byteSize: number,
): mimeType is AllowedC1MimeType {
  return (
    (ALLOWED_C1_MIME_TYPES as readonly string[]).includes(mimeType) &&
    Number.isFinite(byteSize) &&
    byteSize >= 1 &&
    byteSize <= MAX_C1_ATTACHMENT_BYTES
  )
}
