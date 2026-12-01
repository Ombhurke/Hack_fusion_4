import { useCallback, useEffect, useId, useState } from 'react'
import { createFieldCaptureStorage, type FieldCaptureStorage } from '../features/field-capture/fieldCaptureStorage'
import {
  defaultFieldCaptureSyncGateway,
  type FieldCaptureSyncGateway,
  syncSingleFieldCapture,
} from '../features/field-capture/fieldCaptureSync'
import {
  FIELD_CAPTURE_SCHEMA_VERSION,
  isAllowedC1Attachment,
  isUnsynchronisedStatus,
  type FieldCaptureAttachmentDraft,
  type FieldCaptureDraftItem,
  type FieldCaptureLocationDraft,
} from '../features/field-capture/fieldCaptureTypes'
import {
  defaultStaffContextAdapter,
  type StaffContextAdapter,
} from '../features/field-capture/staffContextAdapter'
import { useLocale } from '../i18n/localeContextState'
import type { CategoryMasterItem, FieldStaffContextResponse, JurisdictionItem } from '../types/citizen'

interface FieldStaffCapturePanelProps {
  categories: CategoryMasterItem[]
  jurisdictions: JurisdictionItem[]
  storage?: FieldCaptureStorage
  staffAdapter?: StaffContextAdapter
  syncGateway?: FieldCaptureSyncGateway
  initialOnline?: boolean
}

function generateIdempotencyKey(): string {
  if (typeof globalThis !== 'undefined' && typeof globalThis.crypto?.randomUUID === 'function') {
    return globalThis.crypto.randomUUID()
  }
  return '00000000-0000-4000-8000-000000000000'
}

export const FieldStaffCapturePanel: React.FC<FieldStaffCapturePanelProps> = ({
  categories,
  jurisdictions,
  storage: providedStorage,
  staffAdapter = defaultStaffContextAdapter,
  syncGateway = defaultFieldCaptureSyncGateway,
  initialOnline,
}) => {
  const { t } = useLocale()
  const [storage] = useState<FieldCaptureStorage>(() => providedStorage ?? createFieldCaptureStorage())

  const [isOnline, setIsOnline] = useState<boolean>(() =>
    initialOnline !== undefined
      ? initialOnline
      : typeof navigator !== 'undefined'
        ? navigator.onLine
        : true,
  )
  const [staffContext, setStaffContext] = useState<FieldStaffContextResponse | null>(null)
  const [staffLoading, setStaffLoading] = useState(true)
  const [staffUnauthorised, setStaffUnauthorised] = useState(false)

  const [items, setItems] = useState<FieldCaptureDraftItem[]>([])
  const [storageError, setStorageError] = useState<string | null>(null)
  const [editingKey, setEditingKey] = useState<string | null>(null)
  const [confirmingClear, setConfirmingClear] = useState(false)

  const [title, setTitle] = useState('')
  const [categoryId, setCategoryId] = useState('')
  const [jurisdictionId, setJurisdictionId] = useState('')
  const [locality, setLocality] = useState('')
  const [description, setDescription] = useState('')
  const [locationDraft, setLocationDraft] = useState<FieldCaptureLocationDraft | null>(null)
  const [attachments, setAttachments] = useState<FieldCaptureAttachmentDraft[]>([])
  const [attachmentError, setAttachmentError] = useState<string | null>(null)

  const titleId = useId()
  const catId = useId()
  const jurId = useId()
  const locId = useId()
  const descId = useId()
  const fileId = useId()

  useEffect(() => {
    const onOnline = () => setIsOnline(true)
    const onOffline = () => setIsOnline(false)
    window.addEventListener('online', onOnline)
    window.addEventListener('offline', onOffline)
    return () => {
      window.removeEventListener('online', onOnline)
      window.removeEventListener('offline', onOffline)
    }
  }, [])

  const loadQueue = useCallback(
    async (actorUserId: string) => {
      try {
        const list = await storage.listItems(actorUserId)
        setItems(list)
        setStorageError(null)
      } catch (err) {
        setStorageError(err instanceof Error ? err.message : 'Storage unavailable.')
      }
    },
    [storage],
  )

  useEffect(() => {
    let cancelled = false
    const init = async () => {
      try {
        const ctx = await staffAdapter.getActiveStaffContext()
        if (cancelled) return
        setStaffContext(ctx)
        setStaffUnauthorised(false)
        await loadQueue(ctx.user_id)
      } catch {
        if (!cancelled) {
          setStaffContext(null)
          setStaffUnauthorised(true)
        }
      } finally {
        if (!cancelled) {
          setStaffLoading(false)
        }
      }
    }
    void init()
    return () => {
      cancelled = true
    }
  }, [staffAdapter, loadQueue])

  const resetForm = () => {
    setEditingKey(null)
    setTitle('')
    setCategoryId('')
    setJurisdictionId('')
    setLocality('')
    setDescription('')
    setLocationDraft(null)
    setAttachments([])
    setAttachmentError(null)
  }

  const handleCaptureGps = () => {
    if (typeof navigator === 'undefined' || !navigator.geolocation) return
    navigator.geolocation.getCurrentPosition((pos) => {
      setLocationDraft({
        consentGranted: true,
        latitude: Number(pos.coords.latitude.toFixed(6)),
        longitude: Number(pos.coords.longitude.toFixed(6)),
        accuracyMetres: Math.max(1, Math.round(pos.coords.accuracy || 10)),
        capturedAt: new Date().toISOString(),
      })
    })
  }

  const handleFileSelect = (event: React.ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0]
    if (!file) return
    if (!isAllowedC1Attachment(file.type, file.size)) {
      setAttachmentError(t('fieldCapture.attachmentInvalid'))
      return
    }
    setAttachmentError(null)
    setAttachments((prev) => [
      ...prev.slice(0, 4),
      {
        filename: file.name,
        mimeType: file.type as FieldCaptureAttachmentDraft['mimeType'],
        byteSize: file.size,
        sha256: '0'.repeat(64),
        uploadStatus: 'LOCAL_QUEUED_NOT_UPLOADED',
      },
    ])
  }

  const handleSave = async (targetStatus: 'LOCAL_DRAFT' | 'READY_TO_SYNC') => {
    if (!staffContext) return
    const selectedCategory = categories.find((c) => c.category_id === categoryId)
    const nowIso = new Date().toISOString()
    const existing = editingKey ? items.find((i) => i.idempotencyKey === editingKey) : undefined

    const item: FieldCaptureDraftItem = {
      schemaVersion: FIELD_CAPTURE_SCHEMA_VERSION,
      idempotencyKey: existing?.idempotencyKey ?? generateIdempotencyKey(),
      actorUserId: staffContext.user_id,
      status: targetStatus,
      title: title.trim(),
      categoryId,
      subcategory: selectedCategory?.subcategory ?? existing?.subcategory ?? '',
      description: description.trim(),
      jurisdictionId,
      locality: locality.trim(),
      location: locationDraft,
      attachments,
      clientCapturedAt: existing?.clientCapturedAt ?? nowIso,
      updatedAt: nowIso,
      clientBaseVersion: existing?.clientBaseVersion ?? null,
      serverVersion: existing?.serverVersion ?? null,
      serverTrackingRef: existing?.serverTrackingRef ?? null,
      serverAcceptedAt: existing?.serverAcceptedAt ?? null,
      lastError: null,
      conflictDetail: null,
    }

    try {
      await storage.saveItem(item)
      await loadQueue(staffContext.user_id)
      resetForm()
    } catch (err) {
      setStorageError(err instanceof Error ? err.message : 'Unable to save draft.')
    }
  }

  const handleSyncItem = async (
    item: FieldCaptureDraftItem,
    strategy: 'FAIL_ON_CONFLICT' | 'KEEP_SERVER' | 'OVERWRITE_WITH_CLIENT' = 'FAIL_ON_CONFLICT',
  ) => {
    if (!staffContext || !isOnline) return
    await syncSingleFieldCapture({
      item,
      storage,
      gateway: syncGateway,
      resolutionStrategy: strategy,
    })
    await loadQueue(staffContext.user_id)
  }

  const handleSyncAllReady = async () => {
    if (!staffContext || !isOnline) return
    const readyItems = items.filter((i) => i.status === 'READY_TO_SYNC' || i.status === 'SYNC_FAILED')
    for (const item of readyItems) {
      const updated = await syncSingleFieldCapture({ item, storage, gateway: syncGateway })
      if (updated.status === 'AUTH_EXPIRED') break
    }
    await loadQueue(staffContext.user_id)
  }

  const pendingCount = items.filter((i) => isUnsynchronisedStatus(i.status)).length
  const hasAuthExpired = items.some((i) => i.status === 'AUTH_EXPIRED')

  return (
    <section
      aria-label={t('fieldCapture.title')}
      className="space-y-4 rounded-lg border border-[var(--ls-border)] bg-white p-4 text-xs"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 className="text-sm font-semibold text-[var(--ls-ink)]">{t('fieldCapture.title')}</h2>
        <div className="flex flex-wrap items-center gap-2">
          <span
            className={
              isOnline
                ? 'rounded border border-emerald-200 bg-emerald-50 px-2 py-0.5 text-[11px] font-medium text-emerald-900'
                : 'rounded border border-amber-300 bg-amber-50 px-2 py-0.5 text-[11px] font-medium text-amber-950'
            }
          >
            {isOnline ? t('fieldCapture.onlineStatus') : t('fieldCapture.offlineStatus')}
          </span>
          <span className="rounded border border-[var(--ls-border)] bg-[var(--ls-surface-paper)] px-2 py-0.5 text-[11px] font-medium text-[var(--ls-ink)]">
            {t('fieldCapture.pendingCount', { count: pendingCount })}
          </span>
        </div>
      </div>

      {!staffLoading && staffUnauthorised ? (
        <p role="alert" className="rounded border border-rose-300 bg-rose-50 px-3 py-2 text-rose-950">
          {t('fieldCapture.unauthorisedNotice')}
        </p>
      ) : null}

      {hasAuthExpired ? (
        <p role="alert" className="rounded border border-amber-300 bg-amber-50 px-3 py-2 text-amber-950">
          {t('fieldCapture.authExpiredNotice')}
        </p>
      ) : null}

      {storageError ? (
        <p role="alert" className="rounded border border-rose-300 bg-rose-50 px-3 py-2 text-rose-950">
          {storageError}
        </p>
      ) : null}

      {staffContext ? (
        <div className="space-y-4">
          <form
            onSubmit={(e) => {
              e.preventDefault()
              void handleSave('LOCAL_DRAFT')
            }}
            className="space-y-3 rounded-md border border-[var(--ls-border)] bg-[var(--ls-surface-paper)] p-3"
          >
            <h3 className="font-semibold text-[var(--ls-ink)]">
              {editingKey ? t('fieldCapture.editFormTitle') : t('fieldCapture.formTitle')}
            </h3>

            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <div className="space-y-1">
                <label htmlFor={titleId} className="block font-medium text-[var(--ls-ink)]">
                  {t('fieldCapture.titleLabel')}
                </label>
                <input
                  id={titleId}
                  type="text"
                  value={title}
                  onChange={(e) => setTitle(e.target.value)}
                  className="w-full rounded border border-[var(--ls-border)] bg-white px-2.5 py-1.5 text-xs text-[var(--ls-ink)]"
                />
              </div>

              <div className="space-y-1">
                <label htmlFor={catId} className="block font-medium text-[var(--ls-ink)]">
                  {t('fieldCapture.categoryLabel')}
                </label>
                <select
                  id={catId}
                  value={categoryId}
                  onChange={(e) => setCategoryId(e.target.value)}
                  className="w-full rounded border border-[var(--ls-border)] bg-white px-2.5 py-1.5 text-xs text-[var(--ls-ink)]"
                >
                  <option value="" />
                  {categories.map((c) => (
                    <option key={c.category_id} value={c.category_id}>
                      {c.category_name} — {c.subcategory}
                    </option>
                  ))}
                </select>
              </div>

              <div className="space-y-1">
                <label htmlFor={jurId} className="block font-medium text-[var(--ls-ink)]">
                  {t('fieldCapture.jurisdictionLabel')}
                </label>
                <select
                  id={jurId}
                  value={jurisdictionId}
                  onChange={(e) => setJurisdictionId(e.target.value)}
                  className="w-full rounded border border-[var(--ls-border)] bg-white px-2.5 py-1.5 text-xs text-[var(--ls-ink)]"
                >
                  <option value="" />
                  {jurisdictions.map((j) => (
                    <option key={j.id} value={j.id}>
                      {j.name}
                    </option>
                  ))}
                </select>
              </div>

              <div className="space-y-1">
                <label htmlFor={locId} className="block font-medium text-[var(--ls-ink)]">
                  {t('fieldCapture.localityLabel')}
                </label>
                <input
                  id={locId}
                  type="text"
                  value={locality}
                  onChange={(e) => setLocality(e.target.value)}
                  className="w-full rounded border border-[var(--ls-border)] bg-white px-2.5 py-1.5 text-xs text-[var(--ls-ink)]"
                />
              </div>
            </div>

            <div className="space-y-1">
              <label htmlFor={descId} className="block font-medium text-[var(--ls-ink)]">
                {t('fieldCapture.descriptionLabel')}
              </label>
              <textarea
                id={descId}
                rows={3}
                value={description}
                onChange={(e) => setDescription(e.target.value)}
                className="w-full rounded border border-[var(--ls-border)] bg-white px-2.5 py-1.5 text-xs text-[var(--ls-ink)]"
              />
            </div>

            <div className="flex flex-wrap items-center gap-3">
              <button
                type="button"
                onClick={handleCaptureGps}
                className="rounded border border-[var(--ls-border)] bg-white px-2.5 py-1.5 text-xs font-medium text-[var(--ls-ink)] hover:bg-slate-100"
              >
                {t('fieldCapture.consentGpsButton')}
              </button>
              {locationDraft ? (
                <span className="text-[11px] text-[var(--ls-ink)]">
                  {t('fieldCapture.gpsCaptured', {
                    lat: locationDraft.latitude,
                    lng: locationDraft.longitude,
                  })}
                </span>
              ) : null}
            </div>

            <div className="space-y-1">
              <label htmlFor={fileId} className="block font-medium text-[var(--ls-ink)]">
                {t('fieldCapture.attachmentLabel')}
              </label>
              <input id={fileId} type="file" onChange={handleFileSelect} className="text-xs" />
              {attachmentError ? (
                <p role="alert" className="text-[11px] text-rose-800">
                  {attachmentError}
                </p>
              ) : null}
              {attachments.map((att, idx) => (
                <p key={`${att.filename}-${idx}`} className="text-[11px] text-[var(--ls-ink)]">
                  {att.filename} — {t('fieldCapture.attachmentQueued')}
                </p>
              ))}
            </div>

            <div className="flex flex-wrap gap-2">
              <button
                type="submit"
                className="rounded border border-[var(--ls-border)] bg-white px-3 py-1.5 font-medium text-[var(--ls-ink)] hover:bg-slate-100"
              >
                {t('fieldCapture.saveDraftButton')}
              </button>
              <button
                type="button"
                onClick={() => void handleSave('READY_TO_SYNC')}
                className="rounded bg-[var(--ls-brand-800)] px-3 py-1.5 font-medium text-white hover:bg-[var(--ls-brand-700)]"
              >
                {t('fieldCapture.markReadyButton')}
              </button>
            </div>
          </form>

          <div className="space-y-2">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h3 className="font-semibold text-[var(--ls-ink)]">{t('fieldCapture.draftListTitle')}</h3>
              <div className="flex flex-wrap gap-2">
                <button
                  type="button"
                  disabled={!isOnline}
                  onClick={() => void handleSyncAllReady()}
                  className="rounded bg-[var(--ls-brand-800)] px-2.5 py-1 text-xs font-medium text-white hover:bg-[var(--ls-brand-700)] disabled:cursor-not-allowed disabled:opacity-50"
                >
                  {t('fieldCapture.syncReadyButton')}
                </button>
                <button
                  type="button"
                  onClick={() => setConfirmingClear(true)}
                  className="rounded border border-[var(--ls-border)] bg-white px-2.5 py-1 text-xs font-medium text-[var(--ls-ink)] hover:bg-slate-100"
                >
                  {t('fieldCapture.clearLocalButton')}
                </button>
              </div>
            </div>

            {confirmingClear ? (
              <div
                role="alertdialog"
                aria-label={t('fieldCapture.clearLocalButton')}
                className="space-y-2 rounded border border-amber-300 bg-amber-50 p-2.5 text-amber-950"
              >
                <p>{t('fieldCapture.clearConfirmMessage', { count: pendingCount })}</p>
                <div className="flex gap-2">
                  <button
                    type="button"
                    onClick={async () => {
                      await storage.clearActorItems(staffContext.user_id)
                      setConfirmingClear(false)
                      await loadQueue(staffContext.user_id)
                    }}
                    className="rounded bg-rose-700 px-2.5 py-1 text-xs font-medium text-white"
                  >
                    {t('fieldCapture.confirmClearButton')}
                  </button>
                  <button
                    type="button"
                    onClick={() => setConfirmingClear(false)}
                    className="rounded border border-[var(--ls-border)] bg-white px-2.5 py-1 text-xs font-medium text-[var(--ls-ink)]"
                  >
                    {t('fieldCapture.cancelClearButton')}
                  </button>
                </div>
              </div>
            ) : null}

            {items.length === 0 ? (
              <p className="text-[var(--ls-muted)]">{t('fieldCapture.emptyQueue')}</p>
            ) : (
              <ul className="space-y-2">
                {items.map((item) => (
                  <li key={item.idempotencyKey} className="space-y-2 rounded border border-[var(--ls-border)] p-3">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <span className="font-semibold text-[var(--ls-ink)]">{item.title}</span>
                      <span
                        className={
                          item.status === 'SERVER_ACCEPTED'
                            ? 'rounded border border-emerald-200 bg-emerald-50 px-2 py-0.5 text-[11px] font-medium text-emerald-900'
                            : 'rounded border border-amber-300 bg-amber-50 px-2 py-0.5 text-[11px] font-medium text-amber-950'
                        }
                      >
                        {item.status === 'SERVER_ACCEPTED'
                          ? t('fieldCapture.serverAcceptedBadge', {
                              ref: item.serverTrackingRef ?? '',
                            })
                          : `${t('fieldCapture.localOnlyBadge')} (${item.status})`}
                      </span>
                    </div>

                    {item.lastError ? <p className="text-[11px] text-rose-800">{item.lastError}</p> : null}

                    {item.status === 'CONFLICT' && item.conflictDetail ? (
                      <div className="space-y-2 rounded border border-amber-300 bg-amber-50 p-2 text-[11px] text-amber-950">
                        <p>
                          {t('fieldCapture.conflictBanner', {
                            serverVersion: String(item.conflictDetail.serverVersion),
                            serverTitle: item.conflictDetail.serverTitle,
                          })}
                        </p>
                        <div className="flex flex-wrap gap-2">
                          <button
                            type="button"
                            onClick={() => void handleSyncItem(item, 'KEEP_SERVER')}
                            className="rounded border border-[var(--ls-border)] bg-white px-2 py-1 font-medium text-[var(--ls-ink)]"
                          >
                            {t('fieldCapture.keepServerButton')}
                          </button>
                          <button
                            type="button"
                            onClick={() => void handleSyncItem(item, 'OVERWRITE_WITH_CLIENT')}
                            className="rounded bg-[var(--ls-brand-800)] px-2 py-1 font-medium text-white"
                          >
                            {t('fieldCapture.overwriteLocalButton')}
                          </button>
                        </div>
                      </div>
                    ) : null}

                    {item.status !== 'SERVER_ACCEPTED' ? (
                      <div className="flex flex-wrap gap-2">
                        <button
                          type="button"
                          onClick={() => {
                            setEditingKey(item.idempotencyKey)
                            setTitle(item.title)
                            setCategoryId(item.categoryId)
                            setJurisdictionId(item.jurisdictionId)
                            setLocality(item.locality)
                            setDescription(item.description)
                            setLocationDraft(item.location)
                            setAttachments(item.attachments)
                          }}
                          className="rounded border border-[var(--ls-border)] bg-white px-2.5 py-1 text-xs font-medium text-[var(--ls-ink)]"
                        >
                          {t('fieldCapture.editButton')}
                        </button>
                        {(item.status === 'SYNC_FAILED' ||
                          item.status === 'READY_TO_SYNC' ||
                          item.status === 'AUTH_EXPIRED') && (
                          <button
                            type="button"
                            disabled={!isOnline}
                            onClick={() => void handleSyncItem(item)}
                            className="rounded bg-[var(--ls-brand-800)] px-2.5 py-1 text-xs font-medium text-white disabled:cursor-not-allowed disabled:opacity-50"
                          >
                            {t('fieldCapture.retryButton')}
                          </button>
                        )}
                      </div>
                    ) : null}
                  </li>
                ))}
              </ul>
            )}
          </div>
        </div>
      ) : null}
    </section>
  )
}
