import {
  createGrievance,
  LokSunoApiError,
  uploadGrievanceEvidence,
} from '../../services/loksunoApi'
import type { CreateGrievancePayload, GrievanceDetail } from '../../types/citizen'
import { isLikelyNetworkError, reportNetworkFailure, reportNetworkSuccess } from './offlineConnectivity'
import { getDefaultOfflineDraftStorage } from './offlineDraftStorage'
import {
  generateDraftIdempotencyKey,
  isDraftReadyToQueue,
  type OfflineDraftStorage,
} from './offlineDraftTypes'

export type SyncQueuedDraftResult =
  | { status: 'skipped'; reason: 'no_draft' | 'not_queued' | 'incomplete' | 'already_syncing' }
  | {
      status: 'synced'
      created: GrievanceDetail
      uploadedAttachmentCount: number
      failedAttachmentCount: number
    }
  | { status: 'offline' }
  | { status: 'auth_required'; message: string }
  | { status: 'failed'; message: string }

const activeSyncUsers = new Set<string>()

export interface SyncQueuedDraftOptions {
  userId: string
  storage?: OfflineDraftStorage
  subcategoryLookup?: (categoryId: string) => string | undefined
  onSynced?: (result: Extract<SyncQueuedDraftResult, { status: 'synced' }>) => void
  onAuthRequired?: (message: string) => void
}

export async function syncQueuedOfflineDraft({
  userId,
  storage = getDefaultOfflineDraftStorage(),
  subcategoryLookup,
  onSynced,
  onAuthRequired,
}: SyncQueuedDraftOptions): Promise<SyncQueuedDraftResult> {
  if (!userId) return { status: 'skipped', reason: 'no_draft' }
  if (activeSyncUsers.has(userId)) {
    return { status: 'skipped', reason: 'already_syncing' }
  }

  const draft = await storage.loadDraft(userId).catch(() => null)
  if (!draft) return { status: 'skipped', reason: 'no_draft' }
  if (draft.offlineState !== 'queued_for_sync') {
    return { status: 'skipped', reason: 'not_queued' }
  }
  if (!isDraftReadyToQueue(draft)) {
    await storage.saveDraft(userId, {
      ...draft,
      offlineState: 'incomplete_offline',
      lastError: 'Draft is missing required fields or routing confirmation. Open it to finish before sending.',
    })
    return { status: 'skipped', reason: 'incomplete' }
  }

  activeSyncUsers.add(userId)
  const idempotencyKey = draft.idempotencyKey?.trim() || generateDraftIdempotencyKey()
  const retryCount = draft.retryCount ?? 0

  try {
    await storage.saveDraft(userId, {
      ...draft,
      offlineState: 'syncing',
      idempotencyKey,
      lastError: null,
    })

    const resolvedSubcategory = subcategoryLookup?.(draft.categoryId)
    const payload: CreateGrievancePayload = {
      title: draft.title.trim(),
      category_id: draft.categoryId,
      subcategory: resolvedSubcategory || draft.categoryName || draft.categoryId,
      description: draft.description.trim(),
      jurisdiction_id: draft.jurisdictionId,
      locality: draft.locality.trim(),
      ...(draft.locationPin
        ? {
            location: {
              latitude: draft.locationPin.lat,
              longitude: draft.locationPin.lng,
              accuracy_metres: draft.locationPin.accuracyMetres ?? null,
              location_source: 'BROWSER_GPS_CONFIRMED' as const,
              consent_granted: true,
              confirmed_by_citizen: true,
              captured_at: draft.locationPin.capturedAt || null,
            },
          }
        : {}),
      ...(draft.incidentDate ? { incident_date: draft.incidentDate } : {}),
      ...(draft.incidentDuration ? { incident_duration: draft.incidentDuration } : {}),
      ...(draft.referenceNumber?.trim()
        ? { reference_number: draft.referenceNumber.trim() }
        : {}),
      ...(draft.desiredOutcome?.trim()
        ? { desired_outcome: draft.desiredOutcome.trim() }
        : {}),
    }

    const created = await createGrievance(payload, idempotencyKey)
    reportNetworkSuccess()

    let uploadedAttachmentCount = 0
    let failedAttachmentCount = 0
    const savedFiles = storage.loadDraftAttachments
      ? await storage.loadDraftAttachments(userId).catch(() => [])
      : []

    for (const file of savedFiles) {
      try {
        await uploadGrievanceEvidence(created.id, file)
        uploadedAttachmentCount += 1
      } catch {
        failedAttachmentCount += 1
      }
    }

    await storage.clearDraft(userId)

    const result: Extract<SyncQueuedDraftResult, { status: 'synced' }> = {
      status: 'synced',
      created,
      uploadedAttachmentCount,
      failedAttachmentCount,
    }
    onSynced?.(result)
    return result
  } catch (err) {
    if (err instanceof LokSunoApiError && err.status === 401) {
      const msg = 'Your session needs to be refreshed. Sign in again to send your saved draft.'
      await storage.saveDraft(userId, {
        ...draft,
        offlineState: 'queued_for_sync',
        idempotencyKey,
        lastError: msg,
        retryCount,
      })
      onAuthRequired?.(msg)
      return { status: 'auth_required', message: msg }
    }

    if (isLikelyNetworkError(err)) {
      reportNetworkFailure('network_error')
      await storage.saveDraft(userId, {
        ...draft,
        offlineState: 'queued_for_sync',
        idempotencyKey,
        lastError: 'Still offline. Your draft remains safely queued with the same send key.',
        retryCount,
      })
      return { status: 'offline' }
    }

    const message =
      err instanceof Error && err.message.trim()
        ? err.message.trim()
        : 'Could not send queued draft. Please open it, review the details, and retry.'
    await storage.saveDraft(userId, {
      ...draft,
      offlineState: 'sync_failed',
      idempotencyKey,
      lastError: message,
      retryCount: retryCount + 1,
    })
    return { status: 'failed', message }
  } finally {
    activeSyncUsers.delete(userId)
  }
}
