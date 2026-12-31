import React, { useCallback, useEffect, useState } from 'react'
import {
  Check,
  HardHat,
  X,
} from 'lucide-react'
import { LanguageSelector } from '../../components/LanguageSelector'
import { StatusBadge } from '../../components/ui'
import {
  fetchContractorPortalAssignment,
  respondViaContractorPortal,
  uploadEvidenceViaContractorPortal,
  type ContractorPortalAssignmentView,
} from './contractorApi'

function formatStatusLabel(status: string): string {
  return status
    .toLowerCase()
    .split('_')
    .map((part) => (part ? part[0].toUpperCase() + part.slice(1) : ''))
    .join(' ')
}

const ALLOWED_IMAGE_TYPES = new Set(['image/jpeg', 'image/png', 'image/webp'])
const MAX_UPLOAD_BYTES = 10 * 1024 * 1024

function gpsBadge(
  status?: string,
  distanceMeters?: number | null,
  maxMeters = 150,
): { label: string; tone: 'success' | 'warning' | 'neutral' } | null {
  if (!status) return null
  const distText = typeof distanceMeters === 'number' ? ` (${Math.round(distanceMeters)}m / ${Math.round(maxMeters)}m)` : ''
  if (status === 'WITHIN_RADIUS') {
    return { label: `GPS OK${distText}`, tone: 'success' }
  }
  if (status === 'OUTSIDE_RADIUS') {
    return { label: `Outside radius${distText} · Review flagged`, tone: 'warning' }
  }
  if (status === 'GPS_MISSING') {
    return { label: 'No EXIF GPS · Manual review', tone: 'warning' }
  }
  if (status === 'CASE_LOCATION_MISSING') {
    return { label: 'Site GPS unavailable', tone: 'neutral' }
  }
  return { label: formatStatusLabel(status), tone: 'neutral' }
}

export const ContractorPortalPage: React.FC = () => {
  const params =
    typeof window !== 'undefined' ? new URLSearchParams(window.location.search) : new URLSearchParams()
  const assignmentId = params.get('assignment') || ''
  const token = params.get('token') || ''
  const requestedVerifyStep =
    params.get('step') === 'verify' ||
    (typeof window !== 'undefined' && window.location.hash === '#verify-work')

  const [assignment, setAssignment] = useState<ContractorPortalAssignmentView | null>(null)
  const [loading, setLoading] = useState(Boolean(assignmentId && token))
  const [error, setError] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  const [decisionNote, setDecisionNote] = useState('')
  const [evidenceRole, setEvidenceRole] = useState<'BEFORE' | 'AFTER'>('BEFORE')
  const [photoFile, setPhotoFile] = useState<File | null>(null)
  const [photoPreviewUrl, setPhotoPreviewUrl] = useState<string | null>(null)
  const [completionNotes, setCompletionNotes] = useState('')
  const [gpsCoords, setGpsCoords] = useState<{ lat: number; lon: number; accuracy?: number } | null>(null)
  const [gpsError, setGpsError] = useState<string | null>(null)
  const [lastUploadCheck, setLastUploadCheck] = useState<{
    role?: string
    gpsStatus?: string
    distanceMeters?: number | null
    exifCapturedAt?: string | null
    exifIntegrity?: string | null
    duplicateWarning?: string | null
  } | null>(null)

  const loadAssignment = useCallback(async () => {
    if (!assignmentId || !token) return
    try {
      const data = await fetchContractorPortalAssignment(assignmentId, token)
      setAssignment(data)
      setError(null)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to load this task link.')
    } finally {
      setLoading(false)
    }
  }, [assignmentId, token])

  useEffect(() => {
    if (!assignmentId || !token) return
    let active = true
    void fetchContractorPortalAssignment(assignmentId, token)
      .then((data) => {
        if (!active) return
        setAssignment(data)
        setError(null)
      })
      .catch((err) => {
        if (!active) return
        setError(err instanceof Error ? err.message : 'Unable to load this task link.')
      })
      .finally(() => {
        if (active) setLoading(false)
      })
    return () => {
      active = false
    }
  }, [assignmentId, token])

  useEffect(() => {
    return () => {
      if (photoPreviewUrl) URL.revokeObjectURL(photoPreviewUrl)
    }
  }, [photoPreviewUrl])

  useEffect(() => {
    if (!assignment) return
    const evidenceList = assignment.evidence || []
    const hasActiveBefore = evidenceList.some(
      (ev) => (ev.evidence_role || 'AFTER').toUpperCase() === 'BEFORE' && ev.verification_status !== 'REJECTED',
    )
    const hasActiveAfter = evidenceList.some(
      (ev) => (ev.evidence_role || 'AFTER').toUpperCase() === 'AFTER' && ev.verification_status !== 'REJECTED',
    )
    if (hasActiveBefore && !hasActiveAfter) {
      setEvidenceRole('AFTER')
    } else if (!hasActiveBefore) {
      setEvidenceRole('BEFORE')
    }
    if (requestedVerifyStep) {
      const el = document.getElementById('verify-work')
      if (el && typeof el.scrollIntoView === 'function') {
        el.scrollIntoView({ behavior: 'smooth', block: 'start' })
      }
    }
  }, [assignment, requestedVerifyStep])

  const captureBrowserGps = () => {
    setGpsError(null)
    if (typeof navigator === 'undefined' || !navigator.geolocation) {
      setGpsError('Location services are unavailable on this device.')
      return
    }
    navigator.geolocation.getCurrentPosition(
      (pos) => {
        setGpsCoords({
          lat: pos.coords.latitude,
          lon: pos.coords.longitude,
          accuracy: Math.round(pos.coords.accuracy),
        })
      },
      () => {
        setGpsError('Could not read GPS location. Enable location permission and retry.')
      },
      { enableHighAccuracy: true, timeout: 8000 },
    )
  }

  const handleSelectPhoto = (file: File | null) => {
    if (photoPreviewUrl) URL.revokeObjectURL(photoPreviewUrl)
    if (!file) {
      setPhotoFile(null)
      setPhotoPreviewUrl(null)
      return
    }
    if (file.type && !ALLOWED_IMAGE_TYPES.has(file.type.toLowerCase())) {
      setPhotoFile(null)
      setPhotoPreviewUrl(null)
      setError('Only JPEG, PNG, or WebP photograph files are accepted.')
      return
    }
    if (file.size <= 0) {
      setPhotoFile(null)
      setPhotoPreviewUrl(null)
      setError('Selected image file is empty.')
      return
    }
    if (file.size > MAX_UPLOAD_BYTES) {
      setPhotoFile(null)
      setPhotoPreviewUrl(null)
      setError('Image is larger than 10 MB. Please upload a photo under 10 MB.')
      return
    }
    setError(null)
    setPhotoFile(file)
    setPhotoPreviewUrl(URL.createObjectURL(file))
    if (!gpsCoords) {
      captureBrowserGps()
    }
  }

  const handleDecision = async (decision: 'ACCEPT' | 'REJECT' | 'START_WORK') => {
    if (!assignmentId || !token) return
    setBusy(true)
    setNotice(null)
    setError(null)
    try {
      await respondViaContractorPortal(assignmentId, {
        decision,
        note: decisionNote.trim(),
        token,
      })
      setNotice(
        decision === 'ACCEPT'
          ? 'Task accepted.'
          : decision === 'REJECT'
            ? 'Task declined. The department has been notified.'
            : 'Work marked in progress.',
      )
      setDecisionNote('')
      await loadAssignment()
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to submit response.')
    } finally {
      setBusy(false)
    }
  }

  const handleUploadEvidence = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!assignmentId || !token || !photoFile) {
      setError('Capture or select a JPEG, PNG, or WebP completion photo first.')
      return
    }
    setBusy(true)
    setNotice(null)
    setError(null)
    setLastUploadCheck(null)
    try {
      const fd = new FormData()
      fd.append('token', token)
      fd.append('evidence_role', evidenceRole)
      fd.append('file', photoFile)
      fd.append('completion_notes', completionNotes.trim())
      if (gpsCoords) {
        fd.append('device_latitude', String(gpsCoords.lat))
        fd.append('device_longitude', String(gpsCoords.lon))
      }
      const res = (await uploadEvidenceViaContractorPortal(assignmentId, fd)) as {
        evidence_role?: string
        gps_verification_status?: string
        gps_distance_meters?: number | null
        exif_captured_at?: string | null
        exif_integrity_status?: string | null
        duplicate_match_warning?: string | null
      }
      setLastUploadCheck({
        role: res?.evidence_role || evidenceRole,
        gpsStatus: res?.gps_verification_status,
        distanceMeters: res?.gps_distance_meters,
        exifCapturedAt: res?.exif_captured_at,
        exifIntegrity: res?.exif_integrity_status,
        duplicateWarning: res?.duplicate_match_warning,
      })
      handleSelectPhoto(null)
      setCompletionNotes('')
      setNotice(
        evidenceRole === 'BEFORE'
          ? 'BEFORE photograph uploaded. Now complete the work and submit the AFTER photograph.'
          : 'AFTER completion photograph submitted for mandatory officer verification.',
      )
      if (evidenceRole === 'BEFORE') setEvidenceRole('AFTER')
      await loadAssignment()
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to upload proof photo.')
    } finally {
      setBusy(false)
    }
  }

  const statusTone =
    assignment?.assignment_status === 'COMPLETED'
      ? 'success'
      : assignment?.assignment_status === 'REJECTED' || assignment?.assignment_status === 'EXPIRED'
        ? 'danger'
        : assignment?.assignment_status === 'PENDING_CONFIRMATION'
          ? 'warning'
          : 'info'

  const evidenceItems = assignment?.evidence ?? []
  const maxGpsMeters = assignment?.max_gps_distance_meters ?? 150
  const isInactiveAssignment = Boolean(
    assignment &&
      ['REJECTED', 'EXPIRED', 'REASSIGNED', 'CANCELLED'].includes(assignment.assignment_status),
  )
  const hasBeforePhoto = evidenceItems.some(
    (ev) => (ev.evidence_role || 'AFTER').toUpperCase() === 'BEFORE' && ev.verification_status !== 'REJECTED',
  )
  const hasAfterPhoto = evidenceItems.some(
    (ev) => (ev.evidence_role || 'AFTER').toUpperCase() === 'AFTER' && ev.verification_status !== 'REJECTED',
  )
  const hasApprovedAfter = evidenceItems.some(
    (ev) => (ev.evidence_role || 'AFTER').toUpperCase() === 'AFTER' && ev.verification_status === 'APPROVED',
  )
  const latestRejectedBefore = evidenceItems.find(
    (ev) => (ev.evidence_role || 'AFTER').toUpperCase() === 'BEFORE' && ev.verification_status === 'REJECTED',
  )
  const latestRejectedAfter = evidenceItems.find(
    (ev) => (ev.evidence_role || 'AFTER').toUpperCase() === 'AFTER' && ev.verification_status === 'REJECTED',
  )
  const acceptedOrBeyond = Boolean(
    assignment && ['ACCEPTED', 'IN_PROGRESS', 'COMPLETED'].includes(assignment.assignment_status),
  )
  const startedOrBeyond = Boolean(
    assignment && ['IN_PROGRESS', 'COMPLETED'].includes(assignment.assignment_status),
  )
  const stepStates: Array<{ label: string; state: 'done' | 'active' | 'pending' | 'rework' }> = [
    {
      label: '1. Accept',
      state: acceptedOrBeyond ? 'done' : assignment?.assignment_status === 'PENDING_CONFIRMATION' ? 'active' : 'pending',
    },
    {
      label: '2. Start work',
      state: startedOrBeyond ? 'done' : assignment?.assignment_status === 'ACCEPTED' ? 'active' : 'pending',
    },
    {
      label: '3. Before photo',
      state: hasBeforePhoto
        ? 'done'
        : latestRejectedBefore
          ? 'rework'
          : acceptedOrBeyond
            ? 'active'
            : 'pending',
    },
    {
      label: '4. After photo',
      state: hasApprovedAfter || hasAfterPhoto
        ? 'done'
        : latestRejectedAfter
          ? 'rework'
          : hasBeforePhoto && acceptedOrBeyond
            ? 'active'
            : 'pending',
    },
  ]

  return (
    <main className="min-h-screen bg-[var(--ls-canvas)] px-4 py-8 text-[var(--ls-ink)]">
      <div className="mx-auto max-w-xl space-y-5 rounded-[var(--ls-radius-card)] border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-5 sm:p-6">
        <header className="flex flex-wrap items-start justify-between gap-3 border-b border-[var(--ls-divider)] pb-4">
          <div>
            <p className="text-sm font-medium text-[var(--ls-brand)]">
              LokSuno field task
            </p>
            <h1 className="mt-1 text-xl font-semibold text-[var(--ls-ink)]">
              Task response and completion proof
            </h1>
          </div>
          <LanguageSelector compact />
        </header>

        {!assignmentId || !token ? (
          <div className="space-y-2 rounded-xl border border-[var(--ls-divider)] bg-[var(--ls-canvas)] p-4 text-sm text-[var(--ls-ink-secondary)]">
            <p className="font-medium text-[var(--ls-ink)]">
              Open this form from your WhatsApp or email link.
            </p>
            <p className="text-xs leading-relaxed text-[var(--ls-muted)]">
              To accept or reject a task quickly, reply <strong className="text-[var(--ls-ink)]">ACCEPT</strong> or{' '}
              <strong className="text-[var(--ls-ink)]">REJECT</strong> directly on WhatsApp. Use the signed link in
              that message to upload your completion photo and GPS proof.
            </p>
          </div>
        ) : loading ? (
          <p className="py-8 text-sm text-[var(--ls-muted)]">Loading assignment details…</p>
        ) : error && !assignment ? (
          <p
            role="alert"
            className="rounded-xl border border-[var(--ls-state-danger-border)] bg-[var(--ls-state-danger-bg)] p-4 text-sm text-[var(--ls-state-danger-fg)]"
          >
            {error}
          </p>
        ) : assignment ? (
          <div className="space-y-4 text-sm">
            {notice ? (
              <div
                role="status"
                className="space-y-1 rounded-xl border border-[var(--ls-state-success-border)] bg-[var(--ls-state-success-bg)] px-3.5 py-2.5 text-xs text-[var(--ls-state-success-fg)]"
              >
                <p className="font-medium">{notice}</p>
                {lastUploadCheck?.gpsStatus ? (
                  <p className="tabular-nums">
                    {lastUploadCheck.role ? `${lastUploadCheck.role} · ` : ''}
                    EXIF GPS check: {lastUploadCheck.gpsStatus}
                    {typeof lastUploadCheck.distanceMeters === 'number'
                      ? ` (${Math.round(lastUploadCheck.distanceMeters)} m / max ${assignment?.max_gps_distance_meters ?? 150} m)`
                      : ''}
                    {lastUploadCheck.exifIntegrity ? ` · Metadata: ${lastUploadCheck.exifIntegrity}` : ''}
                  </p>
                ) : null}
                {lastUploadCheck?.duplicateWarning ? (
                  <p className="inline-flex items-center gap-1.5 font-medium text-[var(--ls-state-warning-fg)]">
            <HardHat className="h-3.5 w-3.5 shrink-0" strokeWidth={1.75} aria-hidden="true" />
                    Flagged for officer review: {lastUploadCheck.duplicateWarning}
                  </p>
                ) : null}
              </div>
            ) : null}

            {error ? (
              <p
                role="alert"
                className="rounded-xl border border-[var(--ls-state-danger-border)] bg-[var(--ls-state-danger-bg)] px-3.5 py-2.5 text-xs text-[var(--ls-state-danger-fg)]"
              >
                {error}
              </p>
            ) : null}

            {/* Task Summary */}
            <section className="space-y-3 rounded-xl border border-[var(--ls-divider)] bg-[var(--ls-canvas)] p-4 text-xs">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span className="font-mono text-sm font-medium text-[var(--ls-brand)]">
                  {assignment.tracking_ref}
                </span>
                <StatusBadge
                  size="sm"
                  label={formatStatusLabel(assignment.assignment_status)}
                  tone={statusTone}
                />
              </div>
              <div>
                <h2 className="text-base font-semibold text-[var(--ls-ink)]">
                  {assignment.grievance_title}
                </h2>
                {assignment.grievance_summary ? (
                  <p className="mt-1 text-[var(--ls-ink-secondary)]">{assignment.grievance_summary}</p>
                ) : null}
              </div>
              <dl className="grid grid-cols-1 gap-2.5 border-t border-[var(--ls-divider)] pt-3 sm:grid-cols-2">
                <div>
                  <dt className="text-[var(--ls-muted)]">Department</dt>
                  <dd className="mt-0.5 font-medium text-[var(--ls-ink)]">{assignment.department_name}</dd>
                </div>
                <div>
                  <dt className="text-[var(--ls-muted)]">Location</dt>
                  <dd className="mt-0.5 font-medium text-[var(--ls-ink)]">
                    {assignment.location_label}
                    {assignment.google_maps_url ? (
                      <a
                        href={assignment.google_maps_url}
                        target="_blank"
                        rel="noopener noreferrer"
                        className="ml-2 inline-flex items-center text-[var(--ls-brand)] underline"
                      >
                        Open in Google Maps
                      </a>
                    ) : null}
                  </dd>
                </div>
                <div>
                  <dt className="text-[var(--ls-muted)]">Scheduled visit</dt>
                  <dd className="mt-0.5 font-mono tabular-nums text-[var(--ls-ink)]">
                    {assignment.visit_date} ({assignment.visit_window_start.slice(0, 5)}–{assignment.visit_window_end.slice(0, 5)})
                  </dd>
                </div>
                <div>
                  <dt className="text-[var(--ls-muted)]">Resolution deadline</dt>
                  <dd className="mt-0.5 font-mono tabular-nums text-[var(--ls-ink)]">{assignment.resolution_deadline}</dd>
                </div>
              </dl>
              {assignment.work_instructions ? (
                <div className="border-t border-[var(--ls-divider)] pt-2.5">
                  <span className="font-medium text-[var(--ls-ink)]">Work instructions: </span>
                  <span className="text-[var(--ls-ink-secondary)]">{assignment.work_instructions}</span>
                </div>
              ) : null}
            </section>

            {/* Step Progress Tracker */}
            {!isInactiveAssignment ? (
              <ol
                aria-label="Assignment progress steps"
                className="grid grid-cols-2 gap-2 text-[11px] sm:grid-cols-4"
              >
                {stepStates.map((st) => (
                  <li
                    key={st.label}
                    className={`rounded-lg border px-2.5 py-2 text-center font-medium ${
                      st.state === 'done'
                        ? 'border-[var(--ls-state-success-border)] bg-[var(--ls-state-success-bg)] text-[var(--ls-state-success-fg)]'
                        : st.state === 'rework'
                          ? 'border-[var(--ls-state-danger-border)] bg-[var(--ls-state-danger-bg)] text-[var(--ls-state-danger-fg)]'
                          : st.state === 'active'
                            ? 'border-[var(--ls-brand)] bg-[var(--ls-brand)]/5 text-[var(--ls-brand)]'
                            : 'border-[var(--ls-divider)] bg-[var(--ls-canvas)] text-[var(--ls-muted)]'
                    }`}
                  >
                    {st.state === 'done' ? `✓ ${st.label}` : st.state === 'rework' ? `! ${st.label}` : st.label}
                  </li>
                ))}
              </ol>
            ) : null}

            {/* Inactive / Closed Assignment Banner */}
            {isInactiveAssignment ? (
              <div
                role="status"
                className="rounded-xl border border-[var(--ls-state-warning-border)] bg-[var(--ls-state-warning-bg)] p-4 text-xs text-[var(--ls-state-warning-fg)]"
              >
                This assignment is currently <strong>{formatStatusLabel(assignment.assignment_status)}</strong> and can no longer accept status changes or photo uploads. Contact your department officer if you need assistance.
              </div>
            ) : null}

            {/* Verified Complete Banner */}
            {hasApprovedAfter ? (
              <div
                role="status"
                className="rounded-xl border border-[var(--ls-state-success-border)] bg-[var(--ls-state-success-bg)] p-4 text-xs text-[var(--ls-state-success-fg)]"
              >
                <p className="font-semibold">Work verified and approved by officer</p>
                <p className="mt-1">
                  Your AFTER completion photograph has been approved. Further uploads are locked for this assignment.
                </p>
              </div>
            ) : null}

            {/* Rework Banner when Officer Rejected a Photo */}
            {!hasApprovedAfter && ((latestRejectedBefore && !hasBeforePhoto) || (latestRejectedAfter && !hasAfterPhoto)) ? (
              <div
                role="alert"
                className="space-y-1.5 rounded-xl border border-[var(--ls-state-danger-border)] bg-[var(--ls-state-danger-bg)] p-3.5 text-xs text-[var(--ls-state-danger-fg)]"
              >
                <p className="font-semibold">Officer requested a replacement photograph</p>
                {latestRejectedBefore && !hasBeforePhoto ? (
                  <p>
                    <strong>BEFORE photo rejected:</strong> {latestRejectedBefore.review_reason || 'Please upload a clearer BEFORE photo.'}
                  </p>
                ) : null}
                {latestRejectedAfter && !hasAfterPhoto ? (
                  <p>
                    <strong>AFTER photo rejected:</strong> {latestRejectedAfter.review_reason || 'Please complete rework and upload a revised AFTER photo.'}
                  </p>
                ) : null}
              </div>
            ) : null}

            {/* Step 1: Respond */}
            {assignment.assignment_status === 'PENDING_CONFIRMATION' ? (
              <section className="space-y-3 rounded-xl border border-[var(--ls-divider)] p-4 text-xs">
                <div className="flex flex-wrap items-center justify-between gap-1">
                  <p className="text-sm font-medium text-[var(--ls-ink)]">1. Confirm this task</p>
                  <span className="text-[11px] text-[var(--ls-muted)]">
                    Or reply ACCEPT / REJECT on WhatsApp
                  </span>
                </div>
                <textarea
                  rows={2}
                  value={decisionNote}
                  onChange={(e) => setDecisionNote(e.target.value)}
                  placeholder="Optional ETA or reason for rejection"
                  className="w-full rounded-lg border border-[var(--ls-divider)] bg-[var(--ls-canvas)] p-2.5 text-sm text-[var(--ls-ink)]"
                />
                <div className="flex flex-wrap gap-2">
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => void handleDecision('ACCEPT')}
                    className="inline-flex min-h-[44px] items-center justify-center gap-1.5 rounded-[var(--ls-radius-button)] bg-[var(--ls-green-700)] px-4 text-sm font-medium text-white transition-colors hover:opacity-90 disabled:opacity-50"
                  >
                    <Check className="h-4 w-4 shrink-0" strokeWidth={1.75} aria-hidden="true" />
                    Accept assignment
                  </button>
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => void handleDecision('REJECT')}
                    className="inline-flex min-h-[44px] items-center justify-center gap-1.5 rounded-[var(--ls-radius-button)] border border-[var(--ls-state-danger-border)] bg-[var(--ls-state-danger-bg)] px-4 text-sm font-medium text-[var(--ls-state-danger-fg)] transition-colors hover:opacity-90 disabled:opacity-50"
                  >
                    <X className="h-4 w-4 shrink-0" strokeWidth={1.75} aria-hidden="true" />
                    Reject assignment
                  </button>
                </div>
              </section>
            ) : null}

            {/* Step 2: Start Work */}
            {assignment.assignment_status === 'ACCEPTED' ? (
              <section
                id="start-work"
                className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-[var(--ls-divider)] p-4 text-xs"
              >
                <p className="text-sm font-medium text-[var(--ls-ink)]">2. Start field work</p>
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => void handleDecision('START_WORK')}
                  className="min-h-[44px] rounded-lg bg-[var(--ls-brand)] px-4 text-sm font-medium text-[var(--ls-on-brand)] hover:bg-[var(--ls-brand-hover)] disabled:opacity-50"
                >
                  Mark work in progress
                </button>
              </section>
            ) : null}

            {/* Step 3 & 4: Submit BEFORE / AFTER Proof */}
            {['ACCEPTED', 'IN_PROGRESS', 'COMPLETED'].includes(assignment.assignment_status) && !hasApprovedAfter ? (
              <form
                id="verify-work"
                onSubmit={(e) => void handleUploadEvidence(e)}
                className={`space-y-4 rounded-xl border p-4 text-xs ${
                  requestedVerifyStep
                    ? 'border-[var(--ls-brand)] ring-2 ring-[var(--ls-brand)]/20'
                    : 'border-[var(--ls-divider)]'
                }`}
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <p className="text-sm font-medium text-[var(--ls-ink)]">
                      3 &amp; 4. Upload BEFORE &amp; AFTER photographs
                    </p>
                    <p className="text-xs text-[var(--ls-muted)]">
                      Original photo files are required so server-side EXIF GPS (max {maxGpsMeters} m from grievance location) and capture timestamps can be checked. Missing or out-of-range GPS is flagged for manual officer review.
                    </p>
                  </div>
                  <button
                    type="button"
                    onClick={captureBrowserGps}
                    className="min-h-[44px] rounded-lg border border-[var(--ls-divider)] bg-[var(--ls-canvas)] px-3 text-xs font-medium text-[var(--ls-ink)] hover:bg-[var(--ls-hover)]"
                  >
                    {gpsCoords
                      ? `GPS ready (${gpsCoords.lat.toFixed(4)}, ${gpsCoords.lon.toFixed(4)}${gpsCoords.accuracy ? ` ±${gpsCoords.accuracy}m` : ''})`
                      : 'Attach GPS location'}
                  </button>
                </div>

                <div className="grid grid-cols-2 gap-2" role="group" aria-label="Photograph type">
                  {(['BEFORE', 'AFTER'] as const).map((role) => (
                    <button
                      key={role}
                      type="button"
                      onClick={() => setEvidenceRole(role)}
                      aria-pressed={evidenceRole === role}
                      className={`min-h-[40px] rounded-lg border px-3 text-xs font-semibold transition-colors ${
                        evidenceRole === role
                          ? 'border-[var(--ls-brand)] bg-[var(--ls-brand)] text-[var(--ls-on-brand)]'
                          : 'border-[var(--ls-divider)] bg-[var(--ls-canvas)] text-[var(--ls-ink)] hover:bg-[var(--ls-hover)]'
                      }`}
                    >
                      {role === 'BEFORE'
                        ? `3. BEFORE work photo${hasBeforePhoto ? ' ✓' : ''}`
                        : `4. AFTER work photo${hasAfterPhoto ? ' ✓' : ''}`}
                    </button>
                  ))}
                </div>

                {evidenceRole === 'AFTER' && !hasBeforePhoto ? (
                  <p
                    role="status"
                    className="rounded-lg border border-[var(--ls-state-warning-border)] bg-[var(--ls-state-warning-bg)] px-3 py-2 text-xs text-[var(--ls-state-warning-fg)]"
                  >
                    Recommended: upload a <strong>BEFORE</strong> photo first so the officer can compare site condition before and after your work.
                  </p>
                ) : null}

                {gpsError ? (
                  <p role="alert" className="text-xs text-[var(--ls-state-warning-fg)]">{gpsError}</p>
                ) : null}

                <div className="flex flex-wrap items-center gap-3">
                  <label className="inline-flex min-h-[44px] cursor-pointer items-center justify-center rounded-lg border border-[var(--ls-divider)] bg-[var(--ls-surface)] px-4 text-sm font-medium text-[var(--ls-ink)] transition-colors hover:bg-[var(--ls-hover)]">
                    <input
                      type="file"
                      accept="image/jpeg,image/png,image/webp"
                      capture="environment"
                      onChange={(e) => {
                        handleSelectPhoto(e.target.files?.[0] ?? null)
                        e.currentTarget.value = ''
                      }}
                      className="sr-only"
                    />
                    {photoFile ? 'Retake live photo' : 'Open rear camera'}
                  </label>
                  <label className="inline-flex min-h-[44px] cursor-pointer items-center justify-center rounded-lg border border-[var(--ls-divider)] bg-[var(--ls-canvas)] px-4 text-sm font-medium text-[var(--ls-muted)] transition-colors hover:bg-[var(--ls-hover)]">
                    <input
                      type="file"
                      accept="image/jpeg,image/png,image/webp"
                      onChange={(e) => {
                        handleSelectPhoto(e.target.files?.[0] ?? null)
                        e.currentTarget.value = ''
                      }}
                      className="sr-only"
                    />
                    Choose image file
                  </label>
                  {photoFile ? (
                    <button
                      type="button"
                      onClick={() => handleSelectPhoto(null)}
                      className="min-h-[44px] rounded-lg px-3 text-xs font-medium text-[var(--ls-muted)] underline hover:text-[var(--ls-ink)]"
                    >
                      Remove ({Math.max(1, Math.round(photoFile.size / 1024))} KB)
                    </button>
                  ) : null}
                </div>

                {photoPreviewUrl ? (
                  <div className="overflow-hidden rounded-lg border border-[var(--ls-divider)]">
                    <img
                      src={photoPreviewUrl}
                      alt={`${evidenceRole} proof preview`}
                      className="max-h-64 w-full object-cover"
                    />
                  </div>
                ) : null}

                <textarea
                  rows={2}
                  value={completionNotes}
                  onChange={(e) => setCompletionNotes(e.target.value)}
                  placeholder={
                    evidenceRole === 'BEFORE'
                      ? 'Describe the initial site condition before starting work'
                      : 'Describe the completed work and site condition'
                  }
                  className="w-full rounded-lg border border-[var(--ls-divider)] bg-[var(--ls-canvas)] p-3 text-sm text-[var(--ls-ink)]"
                />
                <button
                  type="submit"
                  disabled={busy || !photoFile}
                  className="min-h-[44px] w-full rounded-lg bg-[var(--ls-brand)] px-4 text-sm font-medium text-[var(--ls-on-brand)] hover:bg-[var(--ls-brand-hover)] disabled:opacity-45"
                >
                  {busy
                    ? 'Uploading proof…'
                    : `Submit ${evidenceRole} photo for officer verification`}
                </button>
              </form>
            ) : null}

            {/* Submitted Proofs */}
            {evidenceItems.length > 0 ? (
              <section className="space-y-2 rounded-xl border border-[var(--ls-divider)] bg-[var(--ls-canvas)] p-4 text-xs">
                <p className="font-medium text-[var(--ls-ink)]">
                  Submitted proofs ({evidenceItems.length})
                </p>
                <ul className="space-y-2">
                  {evidenceItems.map((ev, idx) => {
                    const gps = gpsBadge(ev.gps_verification_status, ev.gps_distance_meters, maxGpsMeters)
                    const vTone =
                      ev.verification_status === 'APPROVED'
                        ? 'success'
                        : ev.verification_status === 'REJECTED'
                          ? 'danger'
                          : 'warning'
                    return (
                      <li
                        key={ev.id ?? idx}
                        className="space-y-1.5 rounded-lg border border-[var(--ls-divider)] bg-[var(--ls-surface)] px-3 py-2.5"
                      >
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <div className="flex min-w-0 flex-wrap items-center gap-1.5">
                            <span className="rounded border border-[var(--ls-divider)] bg-[var(--ls-canvas)] px-1.5 py-0.5 font-mono text-[10px] font-semibold">
                              {ev.evidence_role || 'AFTER'}
                            </span>
                            <span className="truncate font-medium text-[var(--ls-ink)]">
                              {ev.original_filename || `Proof ${idx + 1}`}
                            </span>
                          </div>
                          <div className="flex flex-wrap items-center gap-1.5">
                            {gps ? <StatusBadge size="sm" label={gps.label} tone={gps.tone} /> : null}
                            <StatusBadge
                              size="sm"
                              label={formatStatusLabel(ev.verification_status || 'PENDING_REVIEW')}
                              tone={vTone}
                            />
                          </div>
                        </div>
                        {ev.review_reason ? (
                          <p className="text-[11px] text-[var(--ls-ink-secondary)]">
                            Officer note: {ev.review_reason}
                          </p>
                        ) : null}
                      </li>
                    )
                  })}
                </ul>
              </section>
            ) : null}
          </div>
        ) : null}
      </div>
    </main>
  )
}
