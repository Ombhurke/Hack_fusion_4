import type { ExifInspection, OfflineQueueItem } from '../types'

declare global {
  interface Window {
    __TAURI_INTERNALS__?: unknown
  }
}

export function isTauriRuntime(): boolean {
  return typeof window !== 'undefined' && Boolean(window.__TAURI_INTERNALS__)
}

const WEB_QUEUE_KEY = 'loksuno.mobile.offline_queue.v1'

async function invokeTauri<T>(cmd: string, args?: Record<string, unknown>): Promise<T> {
  const { invoke } = await import('@tauri-apps/api/core')
  return invoke<T>(cmd, args)
}

function readWebQueue(): OfflineQueueItem[] {
  try {
    const raw = localStorage.getItem(WEB_QUEUE_KEY)
    return raw ? (JSON.parse(raw) as OfflineQueueItem[]) : []
  } catch {
    return []
  }
}

function writeWebQueue(items: OfflineQueueItem[]): void {
  try {
    localStorage.setItem(WEB_QUEUE_KEY, JSON.stringify(items))
  } catch {
    // ignore storage quota errors in restricted webview
  }
}

export async function getRuntimeInfo(): Promise<{
  app: string
  portal_scope: string
  runtime: string
  version: string
}> {
  if (isTauriRuntime()) {
    try {
      return await invokeTauri('app_health_info')
    } catch {
      // fall through
    }
  }
  return {
    app: 'loksuno-mobile',
    portal_scope: 'citizen_only',
    runtime: 'web-preview (Tauri IPC ready)',
    version: '0.1.0',
  }
}

export async function queueEnqueue(
  payloadJson: string,
  idempotencyKey?: string,
): Promise<OfflineQueueItem> {
  if (isTauriRuntime()) {
    return invokeTauri<OfflineQueueItem>('queue_enqueue', {
      payloadJson,
      idempotencyKey: idempotencyKey ?? null,
    })
  }
  const now = new Date().toISOString()
  const item: OfflineQueueItem = {
    id:
      typeof crypto !== 'undefined' && crypto.randomUUID
        ? crypto.randomUUID()
        : `q_${Date.now()}`,
    idempotency_key:
      idempotencyKey ||
      `mob_${typeof crypto !== 'undefined' && crypto.randomUUID ? crypto.randomUUID() : Date.now()}`,
    payload_json: payloadJson,
    status: 'PENDING_SYNC',
    tracking_ref: null,
    last_error: null,
    created_at: now,
    updated_at: now,
  }
  writeWebQueue([item, ...readWebQueue()])
  return item
}

export async function queueList(): Promise<OfflineQueueItem[]> {
  if (isTauriRuntime()) {
    return invokeTauri<OfflineQueueItem[]>('queue_list')
  }
  return readWebQueue()
}

export async function queueMarkSynced(id: string, trackingRef: string): Promise<void> {
  if (isTauriRuntime()) {
    await invokeTauri('queue_mark_synced', { id, trackingRef })
    return
  }
  const next = readWebQueue().map((item) =>
    item.id === id
      ? {
          ...item,
          status: 'SYNCED',
          tracking_ref: trackingRef,
          last_error: null,
          updated_at: new Date().toISOString(),
        }
      : item,
  )
  writeWebQueue(next)
}

export async function queueRemove(id: string): Promise<void> {
  if (isTauriRuntime()) {
    await invokeTauri('queue_remove', { id })
    return
  }
  writeWebQueue(readWebQueue().filter((item) => item.id !== id))
}

export async function inspectEvidenceFile(file: File): Promise<ExifInspection> {
  const buf = await file.arrayBuffer()
  const bytes = new Uint8Array(buf)

  if (isTauriRuntime()) {
    let binary = ''
    for (let i = 0; i < bytes.byteLength; i++) {
      binary += String.fromCharCode(bytes[i])
    }
    const imageBase64 = btoa(binary)
    return invokeTauri<ExifInspection>('inspect_evidence_exif', { imageBase64 })
  }

  let sha256 = 'browser-preview'
  if (typeof crypto !== 'undefined' && crypto.subtle) {
    const hashBuf = await crypto.subtle.digest('SHA-256', bytes)
    sha256 = Array.from(new Uint8Array(hashBuf))
      .map((b) => b.toString(16).padStart(2, '0'))
      .join('')
  }
  return {
    has_exif: false,
    latitude: null,
    longitude: null,
    captured_at: null,
    device_make: null,
    sha256,
    size_bytes: bytes.byteLength,
  }
}

export async function haversineDistanceKm(
  lat1: number,
  lon1: number,
  lat2: number,
  lon2: number,
): Promise<number> {
  if (isTauriRuntime()) {
    return invokeTauri<number>('haversine_distance_km', { lat1, lon1, lat2, lon2 })
  }
  const R = 6371
  const toRad = (deg: number) => (deg * Math.PI) / 180
  const dLat = toRad(lat2 - lat1)
  const dLon = toRad(lon2 - lon1)
  const a =
    Math.sin(dLat / 2) ** 2 +
    Math.cos(toRad(lat1)) * Math.cos(toRad(lat2)) * Math.sin(dLon / 2) ** 2
  return R * 2 * Math.atan2(Math.sqrt(a), Math.sqrt(1 - a))
}
