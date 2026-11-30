import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import axe from 'axe-core'
import { afterEach, describe, expect, it, vi } from 'vitest'
import swSource from '../../../public/sw.js?raw'
import { FieldStaffCapturePanel } from '../../components/FieldStaffCapturePanel'
import { LocaleProvider } from '../../i18n/LocaleContext'
import { LokSunoApiError } from '../../services/loksunoApi'
import {
  FieldCaptureStorageError,
  type FieldCaptureStorage,
} from './fieldCaptureStorage'
import type { FieldCaptureDraftItem } from './fieldCaptureTypes'
import type { FieldCaptureSyncGateway } from './fieldCaptureSync'
import type { StaffContextAdapter } from './staffContextAdapter'

function createMemoryStorage(initial: FieldCaptureDraftItem[] = []): FieldCaptureStorage {
  const map = new Map<string, FieldCaptureDraftItem>(
    initial.map((item) => [item.idempotencyKey, item]),
  )
  return {
    isAvailable: () => true,
    listItems: async (actorUserId) =>
      Array.from(map.values()).filter((i) => i.actorUserId === actorUserId),
    saveItem: async (item) => {
      map.set(item.idempotencyKey, item)
      return item
    },
    deleteItem: async (_actorUserId, key) => {
      map.delete(key)
    },
    clearActorItems: async (actorUserId) => {
      let count = 0
      for (const [k, v] of map.entries()) {
        if (v.actorUserId === actorUserId) {
          map.delete(k)
          count += 1
        }
      }
      return count
    },
    countUnsynchronised: async (actorUserId) =>
      Array.from(map.values()).filter(
        (i) => i.actorUserId === actorUserId && i.status !== 'SERVER_ACCEPTED',
      ).length,
  }
}

const CATEGORIES = [
  {
    category_id: 'CAT-WATER',
    category_name: 'Water Supply',
    subcategory: 'Pipeline Leak',
    responsible_department_id: '22222222-2222-4222-8222-222222222222',
    responsible_department_code: 'DEPT-WATER',
    responsible_department_name: 'Water Supply',
    sla_days: 3,
    default_priority: 'HIGH' as const,
    sensitive: false,
    identity_hiding: false,
  },
]

const JURISDICTIONS = [
  {
    id: '44444444-4444-4444-8444-444444444444',
    jurisdiction_code: 'MH-NANDED-01',
    name: 'Nanded',
    jurisdiction_level: 'TALUKA',
  },
]

const STAFF_ADAPTER: StaffContextAdapter = {
  getActiveStaffContext: vi.fn().mockResolvedValue({
    user_id: '11111111-1111-4111-8111-111111111111',
    role: 'officer',
    department_id: '22222222-2222-4222-8222-222222222222',
    jurisdiction_id: '44444444-4444-4444-8444-444444444444',
    is_active: true,
  }),
}

afterEach(() => {
  cleanup()
  vi.clearAllMocks()
})

describe('I7 Offline Field-Staff Capture', () => {
  it('creates offline draft, persists across remount, edits locally, syncs online, and passes axe', async () => {
    const storage = createMemoryStorage()
    const syncGateway: FieldCaptureSyncGateway = {
      syncItem: vi.fn().mockResolvedValue({
        status: 'ACCEPTED',
        idempotency_key: '66666666-6666-4666-8666-666666666666',
        grievance_id: '77777777-7777-4777-8777-777777777777',
        tracking_ref: 'LS-20261130-XYZ999',
        server_version: 1,
        client_captured_at: '2026-11-30T08:15:00Z',
        server_accepted_at: '2026-11-30T08:20:00Z',
        conflict_detail: null,
        message: 'Accepted',
      }),
    }

    const { unmount } = render(
      <LocaleProvider>
        <FieldStaffCapturePanel
          categories={CATEGORIES}
          jurisdictions={JURISDICTIONS}
          storage={storage}
          staffAdapter={STAFF_ADAPTER}
          syncGateway={syncGateway}
          initialOnline={false}
        />
      </LocaleProvider>,
    )

    const titleInput = await screen.findByLabelText(/Grievance title/i)
    fireEvent.change(titleInput, { target: { value: 'Main road water pipe burst' } })
    fireEvent.change(screen.getByLabelText(/Category/i), { target: { value: 'CAT-WATER' } })
    fireEvent.change(screen.getByLabelText(/Jurisdiction/i), {
      target: { value: '44444444-4444-4444-8444-444444444444' },
    })
    fireEvent.change(screen.getByLabelText(/Locality/i), { target: { value: 'Ward 4' } })
    fireEvent.change(screen.getByLabelText(/Field observation details/i), {
      target: { value: 'Observed major leak at Ward 4 junction.' },
    })
    fireEvent.click(screen.getByRole('button', { name: /Save local draft/i }))

    await waitFor(() => {
      expect(screen.getByText(/Local only · Not submitted to server/i)).toBeInTheDocument()
    })
    unmount()

    // Simulate reload while back online
    const { container } = render(
      <LocaleProvider>
        <FieldStaffCapturePanel
          categories={CATEGORIES}
          jurisdictions={JURISDICTIONS}
          storage={storage}
          staffAdapter={STAFF_ADAPTER}
          syncGateway={syncGateway}
          initialOnline={true}
        />
      </LocaleProvider>,
    )

    await waitFor(() => {
      expect(screen.getByText(/Main road water pipe burst/i)).toBeInTheDocument()
    })

    // Edit locally and mark ready to sync
    fireEvent.click(screen.getByRole('button', { name: /^Edit$/i }))
    fireEvent.change(screen.getByLabelText(/Grievance title/i), {
      target: { value: 'Main road water pipe burst (updated)' },
    })
    fireEvent.click(screen.getByRole('button', { name: /Mark ready to sync/i }))

    await waitFor(() => {
      expect(screen.getByText(/Main road water pipe burst \(updated\)/i)).toBeInTheDocument()
    })

    fireEvent.click(screen.getByRole('button', { name: /Sync ready captures/i }))
    await waitFor(() => {
      expect(screen.getByText(/Server accepted · LS-20261130-XYZ999/i)).toBeInTheDocument()
    })

    const results = await axe.run(container)
    expect(results.violations).toHaveLength(0)
  })

  it('handles retry, auth expiry, conflict resolution, and quota errors', async () => {
    const initialItem: FieldCaptureDraftItem = {
      schemaVersion: 1,
      idempotencyKey: '66666666-6666-4666-8666-666666666666',
      actorUserId: '11111111-1111-4111-8111-111111111111',
      status: 'READY_TO_SYNC',
      title: 'Transformer sparking in Sector B',
      categoryId: 'CAT-WATER',
      subcategory: 'Pipeline Leak',
      description: 'Field inspection observed sparking near pole 12.',
      jurisdictionId: '44444444-4444-4444-8444-444444444444',
      locality: 'Sector B',
      location: null,
      attachments: [],
      clientCapturedAt: '2026-11-30T08:15:00Z',
      updatedAt: '2026-11-30T08:15:00Z',
      clientBaseVersion: 1,
      serverVersion: null,
      serverTrackingRef: null,
      serverAcceptedAt: null,
      lastError: null,
      conflictDetail: null,
    }
    const storage = createMemoryStorage([initialItem])
    const syncItem = vi
      .fn()
      .mockRejectedValueOnce(new LokSunoApiError(401, 'Session expired'))
      .mockResolvedValueOnce({
        status: 'CONFLICT',
        idempotency_key: initialItem.idempotencyKey,
        grievance_id: '77777777-7777-4777-8777-777777777777',
        tracking_ref: 'LS-20261130-CON1',
        server_version: 2,
        client_captured_at: initialItem.clientCapturedAt,
        server_accepted_at: null,
        conflict_detail: {
          server_version: 2,
          client_base_version: 1,
          server_title: 'Server updated title',
          server_status: 'IN_PROGRESS',
          reason: 'STALE_VERSION_CONFLICT',
        },
        message: 'Conflict detected.',
      })
      .mockResolvedValueOnce({
        status: 'ACCEPTED',
        idempotency_key: initialItem.idempotencyKey,
        grievance_id: '77777777-7777-4777-8777-777777777777',
        tracking_ref: 'LS-20261130-CON1',
        server_version: 3,
        client_captured_at: initialItem.clientCapturedAt,
        server_accepted_at: '2026-11-30T08:30:00Z',
        conflict_detail: null,
        message: 'Resolved.',
      })

    render(
      <LocaleProvider>
        <FieldStaffCapturePanel
          categories={CATEGORIES}
          jurisdictions={JURISDICTIONS}
          storage={storage}
          staffAdapter={STAFF_ADAPTER}
          syncGateway={{ syncItem }}
          initialOnline={true}
        />
      </LocaleProvider>,
    )

    await waitFor(() => {
      expect(screen.getByText(/Transformer sparking in Sector B/i)).toBeInTheDocument()
    })

    // 1. 401 -> AUTH_EXPIRED
    fireEvent.click(screen.getByRole('button', { name: /Sync ready captures/i }))
    await waitFor(() => {
      expect(screen.getByText(/Session expired\. Re-authenticate/i)).toBeInTheDocument()
    })

    // 2. Retry -> 409 CONFLICT
    fireEvent.click(screen.getByRole('button', { name: /Retry sync/i }))
    await waitFor(() => {
      expect(screen.getByText(/Conflict detected: server version 2/i)).toBeInTheDocument()
    })

    // 3. Overwrite with local -> ACCEPTED
    fireEvent.click(screen.getByRole('button', { name: /Overwrite with local/i }))
    await waitFor(() => {
      expect(screen.getByText(/Server accepted · LS-20261130-CON1/i)).toBeInTheDocument()
    })

    // 4. Verify quota error surface
    const quotaStorage: FieldCaptureStorage = {
      ...storage,
      saveItem: vi
        .fn()
        .mockRejectedValue(
          new FieldCaptureStorageError('QUOTA_EXCEEDED', 'Local browser storage quota exceeded.'),
        ),
    }
    cleanup()
    render(
      <LocaleProvider>
        <FieldStaffCapturePanel
          categories={CATEGORIES}
          jurisdictions={JURISDICTIONS}
          storage={quotaStorage}
          staffAdapter={STAFF_ADAPTER}
          initialOnline={false}
        />
      </LocaleProvider>,
    )
    const titleInput = await screen.findByLabelText(/Grievance title/i)
    fireEvent.change(titleInput, { target: { value: 'Quota test' } })
    fireEvent.click(screen.getByRole('button', { name: /Save local draft/i }))
    await waitFor(() => {
      expect(screen.getByText(/Local browser storage quota exceeded\./i)).toBeInTheDocument()
    })
  })

  it('service worker never caches /api/ or Authorization-bearing requests', () => {
    expect(swSource).toContain("url.pathname.startsWith('/api/')")
    expect(swSource).toContain("request.headers.has('Authorization')")
    expect(swSource).toContain('supabase.co')
  })
})
