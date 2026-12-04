import React, { useEffect, useId, useMemo, useState } from 'react'
import { AccessibilityProvider } from '../../accessibility/AccessibilityContext'
import { WorkspaceShell } from '../../components/WorkspaceShell'
import { LocaleProvider } from '../../i18n/LocaleContext'
import { fetchCategoryCatalog, fetchJurisdictionCatalog } from '../../services/loksunoApi'
import type { CategoryMasterItem, JurisdictionItem } from '../../types/citizen'
import { fetchOfficerContext } from '../officer-dashboard/api'
import type { OfficerContextResponse } from '../officer-dashboard/types'
import { getOfficerNavItems } from './officerNav'
import { createFieldCaptureStorage } from '../field-capture/fieldCaptureStorage'
import { syncSingleFieldCapture } from '../field-capture/fieldCaptureSync'
import {
  FIELD_CAPTURE_SCHEMA_VERSION,
  type FieldCaptureDraftItem,
  type FieldCaptureLocationDraft,
} from '../field-capture/fieldCaptureTypes'

const OfficerFieldCaptureContent: React.FC = () => {
  const navItems = getOfficerNavItems('/officer/field-capture')
  const storage = useMemo(() => createFieldCaptureStorage(), [])

  const categorySelectId = useId()
  const jurisdictionSelectId = useId()

  const [staffCtx, setStaffCtx] = useState<OfficerContextResponse | null>(null)
  const [contextError, setContextError] = useState<string | null>(null)
  const [categories, setCategories] = useState<CategoryMasterItem[]>([])
  const [jurisdictions, setJurisdictions] = useState<JurisdictionItem[]>([])

  const [title, setTitle] = useState('')
  const [selectedCategoryId, setSelectedCategoryId] = useState('')
  const [selectedJurisdictionId, setSelectedJurisdictionId] = useState('')
  const [locality, setLocality] = useState('')
  const [description, setDescription] = useState('')
  const [gpsLocation, setGpsLocation] = useState<FieldCaptureLocationDraft | null>(null)
  const [items, setItems] = useState<FieldCaptureDraftItem[]>([])
  const [statusMsg, setStatusMsg] = useState<string | null>(null)
  const [busyKey, setBusyKey] = useState<string | null>(null)

  const activeAssignments = useMemo(
    () => (staffCtx?.assignments || []).filter((a) => a.is_active),
    [staffCtx],
  )
  const isAdmin =
    staffCtx?.primary_role === 'admin' || activeAssignments.some((a) => a.role === 'admin')
  const fixedJurisdictionIds = useMemo(
    () =>
      Array.from(
        new Set(
          activeAssignments
            .map((a) => a.jurisdiction_id)
            .filter((jid): jid is string => Boolean(jid)),
        ),
      ),
    [activeAssignments],
  )

  useEffect(() => {
    let active = true
    void Promise.all([
      fetchOfficerContext(),
      fetchCategoryCatalog().catch(() => [] as CategoryMasterItem[]),
      fetchJurisdictionCatalog().catch(() => [] as JurisdictionItem[]),
    ])
      .then(([ctx, allCategories, allJurisdictions]) => {
        if (!active) return
        setStaffCtx(ctx)
        const activeAssigns = (ctx.assignments || []).filter((a) => a.is_active)
        const ctxIsAdmin =
          ctx.primary_role === 'admin' || activeAssigns.some((a) => a.role === 'admin')
        const deptSet = new Set(
          activeAssigns.map((a) => a.department_id).filter((id): id is string => Boolean(id)),
        )
        const scopedCats =
          ctxIsAdmin || deptSet.size === 0
            ? allCategories
            : allCategories.filter((c) => deptSet.has(c.responsible_department_id))
        setCategories(scopedCats)
        if (scopedCats.length > 0) {
          setSelectedCategoryId((prev) => prev || scopedCats[0].category_id)
        }

        const jurSet = new Set(
          activeAssigns.map((a) => a.jurisdiction_id).filter((id): id is string => Boolean(id)),
        )
        const hasDeptWideScope = activeAssigns.some((a) => a.jurisdiction_id === null)
        const scopedJurs =
          !ctxIsAdmin && !hasDeptWideScope && jurSet.size > 0
            ? allJurisdictions.filter((j) => jurSet.has(j.id))
            : allJurisdictions
        setJurisdictions(scopedJurs)
        if (scopedJurs.length > 0) {
          setSelectedJurisdictionId((prev) => prev || scopedJurs[0].id)
        } else if (jurSet.size > 0) {
          setSelectedJurisdictionId(Array.from(jurSet)[0])
        }

        return storage.listItems(ctx.user_id)
      })
      .then((list) => {
        if (active && list) setItems(list)
      })
      .catch((err) => {
        if (!active) return
        setContextError(
          err instanceof Error
            ? err.message
            : 'Authorised staff assignment context is required before saving offline field captures.',
        )
      })
    return () => {
      active = false
    }
  }, [storage])

  const handleCaptureGps = () => {
    if (typeof navigator === 'undefined' || !navigator.geolocation) {
      setStatusMsg('Device GPS geolocation is unavailable in this browser.')
      return
    }
    navigator.geolocation.getCurrentPosition(
      (pos) => {
        setGpsLocation({
          consentGranted: true,
          latitude: Number(pos.coords.latitude.toFixed(6)),
          longitude: Number(pos.coords.longitude.toFixed(6)),
          accuracyMetres: Math.max(1, Math.round(pos.coords.accuracy || 20)),
          capturedAt: new Date().toISOString(),
        })
        setStatusMsg('Captured verified field GPS coordinates with explicit staff consent.')
      },
      () => {
        setStatusMsg('Unable to acquire GPS fix; locality text will be used as fallback.')
      },
      { enableHighAccuracy: true, timeout: 8000 },
    )
  }

  const handleSaveOfflineDraft = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!staffCtx?.user_id || !title.trim() || !description.trim()) return
    const chosenCat = categories.find((c) => c.category_id === selectedCategoryId)
    const chosenJurId = selectedJurisdictionId || fixedJurisdictionIds[0] || ''
    if (!chosenCat || !chosenJurId) {
      setStatusMsg('Please select a valid category and jurisdiction before saving offline draft.')
      return
    }
    const now = new Date().toISOString()
    const draft: FieldCaptureDraftItem = {
      schemaVersion: FIELD_CAPTURE_SCHEMA_VERSION,
      idempotencyKey: crypto.randomUUID(),
      actorUserId: staffCtx.user_id,
      status: 'READY_TO_SYNC',
      title: title.trim(),
      categoryId: chosenCat.category_id,
      subcategory: chosenCat.subcategory,
      description: description.trim(),
      jurisdictionId: chosenJurId,
      locality: locality.trim() || 'Field Site',
      location: gpsLocation,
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
    const updated = await storage.listItems(staffCtx.user_id)
    setItems(updated)
    setTitle('')
    setLocality('')
    setDescription('')
    setGpsLocation(null)
    setStatusMsg('Saved field inspection draft to local encrypted IndexedDB outbox.')
  }

  const handleSyncItem = async (item: FieldCaptureDraftItem) => {
    if (!staffCtx?.user_id) return
    setBusyKey(item.idempotencyKey)
    setStatusMsg(null)
    try {
      const synced = await syncSingleFieldCapture({ item, storage })
      const updated = await storage.listItems(staffCtx.user_id)
      setItems(updated)
      const attachmentNote =
        item.attachments.length > 0
          ? ' Local attachments are queued only and must still be uploaded manually.'
          : ''
      setStatusMsg(
        synced.serverTrackingRef
          ? `Synced with reference ${synced.serverTrackingRef} (${synced.status}).${attachmentNote}`
          : `Sync completed with status: ${synced.status}.${attachmentNote}`,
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
        {contextError && (
          <div role="alert" className="rounded-lg border border-amber-200 bg-amber-50 p-3 text-xs text-amber-900">
            {contextError}
          </div>
        )}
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
            <div>
              <label htmlFor={categorySelectId} className="block text-[11px] font-semibold text-slate-600 mb-1">
                Allowed Category
              </label>
              <select
                id={categorySelectId}
                value={selectedCategoryId}
                onChange={(e) => setSelectedCategoryId(e.target.value)}
                disabled={categories.length === 0}
                className="w-full rounded-md border border-[var(--ls-border)] px-3 py-2 text-xs bg-white"
              >
                {categories.length === 0 ? (
                  <option value="">Load authorised categories...</option>
                ) : (
                  categories.map((cat) => (
                    <option key={cat.category_id} value={cat.category_id}>
                      {cat.category_name} — {cat.subcategory}
                    </option>
                  ))
                )}
              </select>
            </div>
            <div>
              <label htmlFor={jurisdictionSelectId} className="block text-[11px] font-semibold text-slate-600 mb-1">
                Jurisdiction (Taluka)
              </label>
              <select
                id={jurisdictionSelectId}
                value={selectedJurisdictionId}
                onChange={(e) => setSelectedJurisdictionId(e.target.value)}
                disabled={
                  jurisdictions.length === 0 ||
                  (!isAdmin && fixedJurisdictionIds.length === 1 && !activeAssignments.some((a) => a.jurisdiction_id === null))
                }
                className="w-full rounded-md border border-[var(--ls-border)] px-3 py-2 text-xs bg-white"
              >
                {jurisdictions.length === 0 ? (
                  <option value={fixedJurisdictionIds[0] || ''}>
                    {fixedJurisdictionIds[0] || 'Load jurisdictions...'}
                  </option>
                ) : (
                  jurisdictions.map((j) => (
                    <option key={j.id} value={j.id}>
                      {j.name}
                    </option>
                  ))
                )}
              </select>
            </div>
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
            placeholder="Field inspection details (minimum 15 characters)..."
            required
            className="w-full rounded-md border border-[var(--ls-border)] px-3 py-2 text-xs"
          />
          <div className="flex flex-wrap items-center gap-3">
            <button
              type="button"
              onClick={handleCaptureGps}
              className="rounded-md border border-[var(--ls-border)] bg-white px-3 py-2 text-xs font-semibold text-slate-700 hover:bg-slate-50"
            >
              {gpsLocation
                ? `GPS Pin: ${gpsLocation.latitude}, ${gpsLocation.longitude}`
                : 'Capture Field GPS Pin'}
            </button>
            <button
              type="submit"
              disabled={!staffCtx?.user_id || !selectedCategoryId || !(selectedJurisdictionId || fixedJurisdictionIds[0])}
              className="rounded-md bg-[var(--ls-brand-800)] px-4 py-2 text-xs font-semibold text-white disabled:opacity-50"
            >
              Save to Offline Field Queue
            </button>
          </div>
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
