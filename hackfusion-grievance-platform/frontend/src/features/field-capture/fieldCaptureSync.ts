import { LokSunoApiError, syncFieldCaptureItem } from '../../services/loksunoApi'
import type { FieldCaptureSyncPayload, FieldCaptureSyncResponse } from '../../types/citizen'
import type { FieldCaptureStorage } from './fieldCaptureStorage'
import type { FieldCaptureDraftItem } from './fieldCaptureTypes'

export interface FieldCaptureSyncGateway {
  syncItem: (payload: FieldCaptureSyncPayload) => Promise<FieldCaptureSyncResponse>
}

export const defaultFieldCaptureSyncGateway: FieldCaptureSyncGateway = {
  syncItem: syncFieldCaptureItem,
}

export function buildSyncPayload(
  item: FieldCaptureDraftItem,
  resolutionStrategy: 'FAIL_ON_CONFLICT' | 'KEEP_SERVER' | 'OVERWRITE_WITH_CLIENT' = 'FAIL_ON_CONFLICT',
): FieldCaptureSyncPayload {
  return {
    idempotency_key: item.idempotencyKey,
    client_captured_at: item.clientCapturedAt,
    client_base_version: item.clientBaseVersion,
    resolution_strategy: resolutionStrategy,
    title: item.title,
    category_id: item.categoryId,
    subcategory: item.subcategory,
    description: item.description,
    jurisdiction_id: item.jurisdictionId,
    locality: item.locality,
    location: item.location
      ? {
          consent_granted: true,
          latitude: item.location.latitude,
          longitude: item.location.longitude,
          accuracy_metres: item.location.accuracyMetres,
          captured_at: item.location.capturedAt,
        }
      : null,
    attachments: item.attachments.map((att) => ({
      filename: att.filename,
      mime_type: att.mimeType,
      byte_size: att.byteSize,
      sha256: att.sha256,
      upload_status: 'LOCAL_QUEUED_NOT_UPLOADED',
    })),
  }
}

export async function syncSingleFieldCapture(options: {
  item: FieldCaptureDraftItem
  storage: FieldCaptureStorage
  gateway?: FieldCaptureSyncGateway
  resolutionStrategy?: 'FAIL_ON_CONFLICT' | 'KEEP_SERVER' | 'OVERWRITE_WITH_CLIENT'
}): Promise<FieldCaptureDraftItem> {
  const { item, storage, gateway = defaultFieldCaptureSyncGateway, resolutionStrategy = 'FAIL_ON_CONFLICT' } = options

  const syncingItem: FieldCaptureDraftItem = {
    ...item,
    status: 'SYNCING',
    lastError: null,
  }
  await storage.saveItem(syncingItem)

  try {
    const res = await gateway.syncItem(buildSyncPayload(item, resolutionStrategy))

    if (res.status === 'CONFLICT') {
      const conflicted: FieldCaptureDraftItem = {
        ...item,
        status: 'CONFLICT',
        serverVersion: res.server_version,
        serverTrackingRef: res.tracking_ref,
        conflictDetail: res.conflict_detail
          ? {
              serverVersion: res.conflict_detail.server_version,
              clientBaseVersion: res.conflict_detail.client_base_version,
              serverTitle: res.conflict_detail.server_title,
              serverStatus: res.conflict_detail.server_status,
              reason: res.conflict_detail.reason,
            }
          : null,
        lastError: res.message,
      }
      return storage.saveItem(conflicted)
    }

    const accepted: FieldCaptureDraftItem = {
      ...item,
      status: 'SERVER_ACCEPTED',
      serverVersion: res.server_version,
      clientBaseVersion: res.server_version,
      serverTrackingRef: res.tracking_ref,
      serverAcceptedAt: res.server_accepted_at,
      conflictDetail: null,
      lastError: null,
    }
    return storage.saveItem(accepted)
  } catch (err) {
    if (err instanceof LokSunoApiError && err.status === 401) {
      const authExpired: FieldCaptureDraftItem = {
        ...item,
        status: 'AUTH_EXPIRED',
        lastError: err.message,
      }
      return storage.saveItem(authExpired)
    }

    if (err instanceof LokSunoApiError && err.status === 409) {
      const conflicted: FieldCaptureDraftItem = {
        ...item,
        status: 'CONFLICT',
        lastError: err.message,
      }
      return storage.saveItem(conflicted)
    }

    const failed: FieldCaptureDraftItem = {
      ...item,
      status: 'SYNC_FAILED',
      lastError: err instanceof Error ? err.message : 'Synchronisation failed.',
    }
    return storage.saveItem(failed)
  }
}
