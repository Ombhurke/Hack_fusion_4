import React, { useEffect, useMemo, useState } from 'react'
import { AccessibilityProvider } from '../../accessibility/AccessibilityContext'
import { WorkspaceShell } from '../../components/WorkspaceShell'
import { LocaleProvider } from '../../i18n/LocaleContext'
import { fetchOfficerContext } from '../officer-dashboard/api'
import { getOfficerNavItems } from './officerNav'
import { createFieldCaptureStorage } from '../field-capture/fieldCaptureStorage'
import { syncSingleFieldCapture } from '../field-capture/fieldCaptureSync'
import {
  FIELD_CAPTURE_SCHEMA_VERSION,
  type FieldCaptureDraftItem,
} from '../field-capture/fieldCaptureTypes'

const OfficerFieldCaptureContent: React.FC = () => {
  const navItems = getOfficerNavItems('/officer/field-capture')
  const storage = useMemo(() => createFieldCaptureStorage(), [])

  const [actorId, setActorId] = useState<string>('staff-local')
  const [title, setTitle] = useState('')
  const [locality, setLocality] = useState('')
  const [description, setDescription] = useState('')
  const [items, setItems] = useState<FieldCaptureDraftItem[]>([])
  const [statusMsg, setStatusMsg] = useState<string | null>(null)
  const [busyKey, setBusyKey] = useState<string | null>(null)

  useEffect(() => {
    let active = true
    void fetchOfficerContext()
      .then((ctx) => {
        if (!active) return
        setActorId(ctx.actor_user_id)
        return storage.listItems(ctx.actor_user_id)
      })
      .then((list) => {
        if (active && list) setItems(list)
      })
      .catch(() => {
        if (active && storage.isAvailable()) {
          void storage.listItems('staff-local').then((list) => active && setItems(list))
        }
      })
    return () => {
      active = false
    }
  }, [storage])

  const handleSaveOfflineDraft = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!title.trim() || !description.trim()) return
    const now = new Date().toISOString()
    const draft: FieldCaptureDraftItem = {
      schemaVersion: FIELD_CAPTURE_SCHEMA_VERSION,
      idempotencyKey: `fc-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`,
      actorUserId: actorId,
      status: 'READY_TO_SYNC',
      title: title.trim(),
      categoryId: 'CAT-ROADS-01',
      subcategory: 'Field Observation',
      description: description.trim(),
      jurisdictionId: 'NANDED-CENTRAL',
      locality: locality.trim() || 'Field Site',
      location: null,
      attachments: [],
      clientCapturedAt: now,
      updatedAt: now,
      clientBaseVersion: null,
      serverVersion: null,
      serverTrackingRef: null,
      serverAcceptedAt: null,
      lastError: null,
      conflictDetail: null,
    }
    await storage.saveItem(draft)
    const updated = await storage.listItems(actorId)
    setItems(updated)
    setTitle('')
    setLocality('')
    setDescription('')
    setStatusMsg('Saved field inspection draft to local encrypted IndexedDB outbox.')
  }

  const handleSyncItem = async (item: FieldCaptureDraftItem) => {
    setBusyKey(item.idempotencyKey)
    setStatusMsg(null)
    try {
      const synced = await syncSingleFieldCapture({ item, storage })
      const updated = await storage.listItems(actorId)
      setItems(updated)
      setStatusMsg(
        synced.serverTrackingRef
          ? `Synced with reference ${synced.serverTrackingRef} (${synced.status}).`
          : `Sync completed with status: ${synced.status}.`,
      )
    } finally {
      setBusyKey(null)
    }
  }

  return (
    <WorkspaceShell
      workspaceLabel="FIELD STAFF WORKSPACE"
      breadcrumb="LOKSUNO / OFFICER / FIELD CAPTURE (I7)"
      title="Offline Field Staff Capture (I7)"
      subtitle="Record field grievance inspections offline in IndexedDB with idempotent synchronization when connectivity resumes."
      navItems={navItems}
      showEmergencyCall={false}
    >
      <div className="space-y-6">
        {statusMsg && (
          <div role="status" className="rounded-lg border border-emerald-200 bg-emerald-50 p-3 text-xs text-emerald-900">
            {statusMsg}
          </div>
        )}

        <form
          onSubmit={(e) => void handleSaveOfflineDraft(e)}
          className="rounded-xl border border-[var(--ls-border)] bg-white p-5 space-y-4 shadow-xs"
        >
          <h2 className="text-sm font-bold text-[var(--ls-ink)]">New Offline Field Observation</h2>
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <input
              type="text"
              value={title}
              onChange={(e) => setTitle(e.target.value)}
              placeholder="Observation title..."
              required
              className="rounded-md border border-[var(--ls-border)] px-3 py-2 text-xs"
            />
            <input
              type="text"
              value={locality}
              onChange={(e) => setLocality(e.target.value)}
              placeholder="Locality / Ward..."
              className="rounded-md border border-[var(--ls-border)] px-3 py-2 text-xs"
            />
          </div>
          <textarea
            rows={2}
            value={description}
            onChange={(e) => setDescription(e.target.value)}
            placeholder="Field inspection details..."
            required
            className="w-full rounded-md border border-[var(--ls-border)] px-3 py-2 text-xs"
          />
          <button
            type="submit"
            className="rounded-md bg-[var(--ls-brand-800)] px-4 py-2 text-xs font-semibold text-white"
          >
            Save to Offline Field Queue
          </button>
        </form>

        <section className="rounded-xl border border-[var(--ls-border)] bg-white p-5 space-y-3 shadow-xs">
          <h2 className="text-sm font-bold text-[var(--ls-ink)]">
            Queued Field Captures ({items.length})
          </h2>
          {items.length === 0 ? (
            <p className="text-xs text-[var(--ls-muted)]">No offline field captures queued.</p>
          ) : (
            <ul className="space-y-2">
              {items.map((item) => (
                <li
                  key={item.idempotencyKey}
                  className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-slate-200 bg-slate-50 p-3 text-xs"
                >
                  <div>
                    <div className="font-semibold text-slate-900">{item.title}</div>
                    <div className="text-slate-600">
                      {item.locality} · Status: <span className="font-mono">{item.status}</span>
                    </div>
                  </div>
                  <button
                    type="button"
                    disabled={busyKey === item.idempotencyKey || item.status === 'SERVER_ACCEPTED'}
                    onClick={() => void handleSyncItem(item)}
                    className="rounded bg-slate-800 px-3 py-1.5 font-semibold text-white disabled:opacity-50"
                  >
                    {busyKey === item.idempotencyKey ? 'Syncing...' : 'Sync Now'}
                  </button>
                </li>
              ))}
            </ul>
          )}
        </section>
      </div>
    </WorkspaceShell>
  )
}

export const OfficerFieldCapturePage: React.FC = () => {
  return (
    <AccessibilityProvider>
      <LocaleProvider>
        <OfficerFieldCaptureContent />
      </LocaleProvider>
    </AccessibilityProvider>
  )
}
