import React, { useEffect, useMemo, useRef, useState } from 'react'
import { useLocale } from '../../i18n/localeContextState'
import {
  buildPayloadBoundIdempotencyKey,
  createOpen311Request,
  fetchOpen311RequestStatus,
  fetchOpen311Services,
} from './api'
import type {
  Open311CoordinateProvenance,
  Open311CreateRequest,
  Open311CreatedResponse,
  Open311RequestStatusResponse,
  Open311ServiceItem,
} from './types'

type LookupState = 'idle' | 'loading' | 'found' | 'empty' | 'error'

function parseFiniteCoord(raw: string): number | null {
  const trimmed = raw.trim()
  if (!trimmed) return null
  const num = Number(trimmed)
  return Number.isFinite(num) ? num : Number.NaN
}

export const Open311AdapterSandbox: React.FC = () => {
  const { t } = useLocale()
  const [services, setServices] = useState<Open311ServiceItem[]>([])
  const [catalogLoading, setCatalogLoading] = useState<boolean>(true)
  const [catalogError, setCatalogError] = useState<string | null>(null)

  const [selectedService, setSelectedService] = useState<string>('')
  const [description, setDescription] = useState<string>('')
  const [address, setAddress] = useState<string>('')
  const [coordMode, setCoordMode] = useState<'address_only' | 'explicit_coordinates'>(
    'address_only',
  )
  const [lat, setLat] = useState<string>('')
  const [long, setLong] = useState<string>('')
  const [confirmLiveWrite, setConfirmLiveWrite] = useState<boolean>(false)
  const [showPreview, setShowPreview] = useState<boolean>(false)

  const [isSubmitting, setIsSubmitting] = useState<boolean>(false)
  const submittingRef = useRef<boolean>(false)
  const [submissionResult, setSubmissionResult] = useState<Open311CreatedResponse | null>(null)
  const [errorMsg, setErrorMsg] = useState<string | null>(null)

  const [statusLookupId, setStatusLookupId] = useState<string>('')
  const [lookupState, setLookupState] = useState<LookupState>('idle')
  const [lookupError, setLookupError] = useState<string | null>(null)
  const [statusResult, setStatusResult] = useState<Open311RequestStatusResponse | null>(null)
  const lookupSeqRef = useRef<number>(0)
  const lookupAbortRef = useRef<AbortController | null>(null)

  useEffect(() => {
    let active = true
    const controller = new AbortController()
    void fetchOpen311Services(controller.signal)
      .then((data) => {
        if (!active || controller.signal.aborted) return
        setServices(data)
        setCatalogError(null)
        setSelectedService((prev) =>
          prev && data.some((svc) => svc.service_code === prev) ? prev : '',
        )
      })
      .catch((err) => {
        if (!active || controller.signal.aborted) return
        setCatalogError(err instanceof Error ? err.message : String(err))
      })
      .finally(() => {
        if (active && !controller.signal.aborted) {
          setCatalogLoading(false)
        }
      })
    return () => {
      active = false
      controller.abort()
    }
  }, [])

  useEffect(
    () => () => {
      lookupAbortRef.current?.abort()
    },
    [],
  )

  const selectedServiceValid = useMemo(
    () => Boolean(selectedService && services.some((s) => s.service_code === selectedService)),
    [selectedService, services],
  )

  const validation = useMemo(() => {
    const issues: string[] = []
    if (!selectedServiceValid) {
      issues.push('Select an active service code from the authoritative catalog.')
    }
    if (description.trim().length < 5) {
      issues.push('Description must be at least 5 characters.')
    }

    let parsedLat: number | undefined
    let parsedLong: number | undefined
    const provenance: Open311CoordinateProvenance = coordMode

    if (coordMode === 'explicit_coordinates') {
      const rawLat = parseFiniteCoord(lat)
      const rawLong = parseFiniteCoord(long)
      if (rawLat === null || rawLong === null) {
        issues.push('Both latitude and longitude are required in explicit coordinates mode.')
      } else if (Number.isNaN(rawLat) || Number.isNaN(rawLong)) {
        issues.push('Latitude and longitude must be finite numeric values.')
      } else {
        if (rawLat < -90 || rawLat > 90) {
          issues.push('Latitude must be between -90 and 90.')
        }
        if (rawLong < -180 || rawLong > 180) {
          issues.push('Longitude must be between -180 and 180.')
        }
        parsedLat = rawLat
        parsedLong = rawLong
      }
    } else if (lat.trim() || long.trim()) {
      issues.push('Clear coordinate inputs or switch to explicit coordinates mode.')
    } else if (!address.trim()) {
      issues.push('Provide an address or landmark when submitting in address-only mode.')
    }

    const payload: Open311CreateRequest = {
      service_code: selectedService,
      description: description.trim(),
      address_string: address.trim() || undefined,
      coordinate_provenance: provenance,
      ...(coordMode === 'explicit_coordinates' &&
      parsedLat !== undefined &&
      parsedLong !== undefined
        ? { lat: parsedLat, long: parsedLong }
        : {}),
    }

    const idempotencyKey = buildPayloadBoundIdempotencyKey(payload)
    payload.idempotency_token = idempotencyKey

    return { issues, payload, idempotencyKey }
  }, [address, coordMode, description, lat, long, selectedService, selectedServiceValid])

  const handleCreate = async (e: React.FormEvent) => {
    e.preventDefault()
    if (submittingRef.current) return
    setErrorMsg(null)
    setSubmissionResult(null)

    if (validation.issues.length > 0) {
      setErrorMsg(validation.issues.join(' '))
      return
    }
    if (!confirmLiveWrite) {
      setErrorMsg(
        'Confirm that this request will write a live grievance record before submitting.',
      )
      return
    }

    submittingRef.current = true
    setIsSubmitting(true)
    try {
      const res = await createOpen311Request(validation.payload, validation.idempotencyKey)
      if (res.length > 0) {
        setSubmissionResult(res[0])
        setStatusLookupId(res[0].service_request_id)
      } else {
        setErrorMsg('Open311 endpoint returned an empty acknowledgment response.')
      }
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : String(err))
    } finally {
      submittingRef.current = false
      setIsSubmitting(false)
    }
  }

  const handleLookup = async (e: React.FormEvent) => {
    e.preventDefault()
    const targetId = statusLookupId.trim()
    if (!targetId) {
      setLookupState('error')
      setLookupError('Enter an Open311 request ID before searching.')
      setStatusResult(null)
      return
    }
    lookupAbortRef.current?.abort()
    const controller = new AbortController()
    lookupAbortRef.current = controller
    const seq = ++lookupSeqRef.current
    setLookupState('loading')
    setLookupError(null)
    setStatusResult(null)
    try {
      const res = await fetchOpen311RequestStatus(targetId, controller.signal)
      if (lookupSeqRef.current !== seq || controller.signal.aborted) return
      if (!res) {
        setLookupState('empty')
        setStatusResult(null)
      } else {
        setLookupState('found')
        setStatusResult(res)
      }
    } catch (err) {
      if (lookupSeqRef.current !== seq || controller.signal.aborted) return
      setLookupState('error')
      setLookupError(err instanceof Error ? err.message : String(err))
    }
  }

  return (
    <div className="space-y-6 rounded-[var(--ls-radius-panel)] border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-5">
      <div className="border-b border-[var(--ls-divider)] pb-4">
        <h2 className="text-base font-semibold text-[var(--ls-ink)]">
          {t('open311.sandboxTitle')}
        </h2>
        <p className="mt-1 text-xs text-[var(--ls-muted)]">{t('open311.sandboxSubtitle')}</p>
        <div
          role="note"
          className="mt-3 rounded-[var(--ls-radius-control)] border border-[var(--ls-state-warning-border,theme(colors.amber.300))] bg-[var(--ls-state-warning-bg,theme(colors.amber.50))] px-3 py-2 text-xs text-[var(--ls-state-warning-fg)]"
        >
          <span className="font-semibold">Live database write warning:</span> Submitting creates a
          real persisted grievance record and audit trail in the active database. Use Payload Preview
          for dry-run inspection.
        </div>
      </div>

      {catalogError && (
        <div role="alert" className="rounded-[var(--ls-radius-control)] border border-[var(--ls-state-danger-border)] bg-[var(--ls-state-danger-bg)] p-3 text-xs text-[var(--ls-state-danger-fg)]">
          Authoritative service catalog could not be loaded: {catalogError}
        </div>
      )}

      {errorMsg && (
        <div role="alert" className="rounded-[var(--ls-radius-control)] border border-[var(--ls-state-danger-border)] bg-[var(--ls-state-danger-bg)] p-3 text-xs text-[var(--ls-state-danger-fg)]">
          {errorMsg}
        </div>
      )}

      {/* Services Catalog */}
      <div>
        <h3 className="mb-2 text-xs font-semibold text-[var(--ls-muted)]">
          {t('open311.catalogHeading')}
        </h3>
        {catalogLoading ? (
          <p className="text-xs text-[var(--ls-muted)]">Loading Open311 service catalog…</p>
        ) : services.length === 0 ? (
          <p className="text-xs text-[var(--ls-muted)]">
            No Open311 services are currently published in the catalog.
          </p>
        ) : (
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
            {services.map((svc) => (
              <button
                key={svc.service_code}
                type="button"
                onClick={() => {
                  setSelectedService(svc.service_code)
                  setErrorMsg(null)
                }}
                className={`rounded-[var(--ls-radius-control)] border p-3 text-left transition-colors ${
                  selectedService === svc.service_code
                    ? 'border-[var(--ls-brand)] bg-[var(--ls-brand-50)]'
                    : 'border-[var(--ls-divider)] bg-[var(--ls-surface)] hover:bg-[var(--ls-hover)]'
                }`}
              >
                <div className="text-xs font-semibold text-[var(--ls-ink)]">{svc.service_name}</div>
                <div className="mt-1 font-mono text-[11px] text-[var(--ls-muted)]">
                  {svc.service_code}
                </div>
                <p className="mt-1 text-[11px] text-[var(--ls-muted)]">{svc.description}</p>
              </button>
            ))}
          </div>
        )}
      </div>

      {/* Submission Form */}
      <form
        onSubmit={(e) => void handleCreate(e)}
        className="space-y-4 border-t border-[var(--ls-divider)] pt-4"
      >
        <h3 className="text-xs font-semibold text-[var(--ls-muted)]">
          {t('open311.submitHeading')}
        </h3>

        <div>
          <label
            htmlFor="service-code-select"
            className="block text-xs font-medium text-[var(--ls-ink)]"
          >
            {t('open311.serviceCodeLabel')}
          </label>
          <select
            id="service-code-select"
            value={selectedService}
            onChange={(e) => {
              setSelectedService(e.target.value)
              setErrorMsg(null)
            }}
            className="mt-1 block w-full rounded-[var(--ls-radius-control)] border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-3 py-2 text-xs text-[var(--ls-ink)]"
          >
            <option value="">Select a service from catalog…</option>
            {services.map((s) => (
              <option key={s.service_code} value={s.service_code}>
                {s.service_name} ({s.service_code})
              </option>
            ))}
          </select>
        </div>

        <div>
          <label htmlFor="open311-desc" className="block text-xs font-medium text-[var(--ls-ink)]">
            {t('open311.descriptionLabel')}
          </label>
          <textarea
            id="open311-desc"
            rows={2}
            value={description}
            onChange={(e) => setDescription(e.target.value)}
            required
            className="mt-1 block w-full rounded-[var(--ls-radius-control)] border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-3 py-2 text-xs text-[var(--ls-ink)]"
            placeholder="Report details (minimum 5 characters)..."
          />
        </div>

        <div className="space-y-3">
          <div className="flex flex-wrap items-center gap-4 text-xs">
            <label className="flex items-center gap-2 text-[var(--ls-ink)]">
              <input
                type="radio"
                name="open311-coord-mode"
                checked={coordMode === 'address_only'}
                onChange={() => {
                  setCoordMode('address_only')
                  setLat('')
                  setLong('')
                }}
              />
              Address only (no GPS coordinates)
            </label>
            <label className="flex items-center gap-2 text-[var(--ls-ink)]">
              <input
                type="radio"
                name="open311-coord-mode"
                checked={coordMode === 'explicit_coordinates'}
                onChange={() => setCoordMode('explicit_coordinates')}
              />
              Explicit coordinates (pair required)
            </label>
          </div>

          <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
            <div>
              <label
                htmlFor="open311-address"
                className="block text-xs font-medium text-[var(--ls-ink)]"
              >
                {t('open311.addressLabel')}
              </label>
              <input
                id="open311-address"
                type="text"
                value={address}
                onChange={(e) => setAddress(e.target.value)}
                className="mt-1 block w-full rounded-[var(--ls-radius-control)] border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-3 py-2 text-xs text-[var(--ls-ink)]"
                placeholder="Street, landmark, taluka"
              />
            </div>
            <div>
              <label
                htmlFor="open311-lat"
                className="block text-xs font-medium text-[var(--ls-ink)]"
              >
                Latitude
              </label>
              <input
                id="open311-lat"
                type="text"
                value={lat}
                disabled={coordMode !== 'explicit_coordinates'}
                onChange={(e) => setLat(e.target.value)}
                placeholder="-90 to 90"
                className="mt-1 block w-full rounded-[var(--ls-radius-control)] border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-3 py-2 font-mono text-xs text-[var(--ls-ink)] disabled:opacity-50"
              />
            </div>
            <div>
              <label
                htmlFor="open311-long"
                className="block text-xs font-medium text-[var(--ls-ink)]"
              >
                Longitude
              </label>
              <input
                id="open311-long"
                type="text"
                value={long}
                disabled={coordMode !== 'explicit_coordinates'}
                onChange={(e) => setLong(e.target.value)}
                placeholder="-180 to 180"
                className="mt-1 block w-full rounded-[var(--ls-radius-control)] border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-3 py-2 font-mono text-xs text-[var(--ls-ink)] disabled:opacity-50"
              />
            </div>
          </div>
        </div>

        <div className="rounded-[var(--ls-radius-control)] border border-[var(--ls-divider)] bg-[var(--ls-surface-subtle)] p-3 text-xs">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span className="text-[var(--ls-muted)]">
              Idempotency key (payload-bound):{' '}
              <code className="font-mono text-[var(--ls-ink)]">{validation.idempotencyKey}</code>
            </span>
            <button
              type="button"
              onClick={() => setShowPreview((prev) => !prev)}
              className="rounded border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-2.5 py-1 text-xs font-medium text-[var(--ls-ink)] hover:bg-[var(--ls-hover)]"
            >
              {showPreview ? 'Hide Payload Preview' : 'Sandbox Payload Preview'}
            </button>
          </div>
          {showPreview && (
            <pre className="mt-2 overflow-x-auto rounded border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-2 font-mono text-[11px] text-[var(--ls-ink)]">
              {JSON.stringify(validation.payload, null, 2)}
            </pre>
          )}
        </div>

        <label className="flex items-start gap-2 text-xs text-[var(--ls-ink)]">
          <input
            type="checkbox"
            checked={confirmLiveWrite}
            onChange={(e) => setConfirmLiveWrite(e.target.checked)}
            className="mt-0.5"
          />
          <span>
            I confirm this submits a live Open311 grievance record (not a simulation) using the
            service, location mode, and payload shown above.
          </span>
        </label>

        <button
          type="submit"
          disabled={isSubmitting || validation.issues.length > 0 || !confirmLiveWrite}
          className="rounded-[var(--ls-radius-control)] bg-[var(--ls-brand)] px-4 py-2 text-xs font-medium text-[var(--ls-on-brand)] hover:opacity-95 disabled:opacity-50"
        >
          {isSubmitting
            ? t('open311.submitting')
            : `${t('open311.submitButton')} (Writes Live Record)`}
        </button>
      </form>

      {/* Submission Result */}
      {submissionResult && (
        <div className="rounded-[var(--ls-radius-control)] border border-[var(--ls-state-success-border)] bg-[var(--ls-state-success-bg)] p-3 text-xs">
          <div className="font-semibold text-[var(--ls-brand-800)]">
            {t('open311.createdTitle')}
          </div>
          <div className="mt-1 text-[var(--ls-brand-800)]">
            Request ID:{' '}
            <span className="font-mono font-semibold">{submissionResult.service_request_id}</span>
          </div>
          {submissionResult.service_notice && (
            <div className="mt-1 text-[var(--ls-state-success-fg)]">{submissionResult.service_notice}</div>
          )}
        </div>
      )}

      {/* Lookup Form */}
      <form
        onSubmit={(e) => void handleLookup(e)}
        className="space-y-3 border-t border-[var(--ls-divider)] pt-4"
      >
        <h3 className="text-xs font-semibold text-[var(--ls-muted)]">
          {t('open311.statusLookupHeading')}
        </h3>
        <div className="flex gap-2">
          <input
            type="text"
            aria-label="Open311 Request ID"
            value={statusLookupId}
            onChange={(e) => setStatusLookupId(e.target.value)}
            placeholder="311-..."
            className="flex-1 rounded-[var(--ls-radius-control)] border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-3 py-2 font-mono text-xs text-[var(--ls-ink)]"
          />
          <button
            type="submit"
            disabled={lookupState === 'loading'}
            className="rounded-[var(--ls-radius-control)] bg-[var(--ls-brand)] px-4 py-2 text-xs font-medium text-[var(--ls-on-brand)] hover:opacity-95 disabled:opacity-50"
          >
            {lookupState === 'loading' ? 'Looking up…' : t('open311.lookupButton')}
          </button>
        </div>
      </form>

      {/* Lookup Result / Honest States */}
      {lookupState === 'empty' && (
        <div
          role="status"
          className="rounded-[var(--ls-radius-control)] border border-[var(--ls-divider)] bg-[var(--ls-surface-subtle)] p-3 text-xs text-[var(--ls-muted)]"
        >
          No Open311 service request matched ID{' '}
          <span className="font-mono text-[var(--ls-ink)]">{statusLookupId.trim()}</span>.
        </div>
      )}

      {lookupState === 'error' && lookupError && (
        <div
          role="alert"
          className="rounded-[var(--ls-radius-control)] border border-[var(--ls-state-danger-border)] bg-[var(--ls-state-danger-bg)] p-3 text-xs text-[var(--ls-state-danger-fg)]"
        >
          Lookup failed: {lookupError}
        </div>
      )}

      {lookupState === 'found' && statusResult && (
        <div className="space-y-1 rounded-[var(--ls-radius-control)] border border-[var(--ls-divider)] bg-[var(--ls-surface-subtle)] p-3 text-xs">
          <div className="text-sm font-semibold text-[var(--ls-ink)]">
            Status: <span className="text-[var(--ls-brand-800)]">{statusResult.status}</span>
          </div>
          <div>Agency: {statusResult.agency_responsible}</div>
          <div>
            Service: {statusResult.service_name} ({statusResult.service_code})
          </div>
          <div>Description: {statusResult.description}</div>
          <div className="ls-tabular">Requested At: {statusResult.requested_datetime}</div>
        </div>
      )}
    </div>
  )
}
