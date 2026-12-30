import React, { useCallback, useEffect, useState } from 'react'
import { StatusBadge } from '../../components/ui'
import {
  fetchContractorPortalAssignment,
  respondViaContractorPortal,
  uploadEvidenceViaContractorPortal,
  type ContractorPortalAssignmentView,
} from './contractorApi'

export const ContractorPortalPage: React.FC = () => {
  const params =
    typeof window !== 'undefined' ? new URLSearchParams(window.location.search) : new URLSearchParams()
  const assignmentId = params.get('assignment') || ''
  const token = params.get('token') || ''

  const [assignment, setAssignment] = useState<ContractorPortalAssignmentView | null>(null)
  const [loading, setLoading] = useState(Boolean(assignmentId && token))
  const [error, setError] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  const [decisionNote, setDecisionNote] = useState('')
  const [photoFile, setPhotoFile] = useState<File | null>(null)
  const [photoPreviewUrl, setPhotoPreviewUrl] = useState<string | null>(null)
  const [completionNotes, setCompletionNotes] = useState('')
  const [gpsCoords, setGpsCoords] = useState<{ lat: number; lon: number; accuracy?: number } | null>(null)
  const [gpsError, setGpsError] = useState<string | null>(null)
  const [lastUploadCheck, setLastUploadCheck] = useState<{
    gpsStatus?: string
    distanceMeters?: number | null
    duplicateWarning?: string | null
  } | null>(null)

  const loadAssignment = useCallback(async () => {
    if (!assignmentId || !token) return
    setLoading(true)
    setError(null)
    try {
      const data = await fetchContractorPortalAssignment(assignmentId, token)
      setAssignment(data)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to load contractor assignment.')
    } finally {
      setLoading(false)
    }
  }, [assignmentId, token])

  useEffect(() => {
    void loadAssignment()
  }, [loadAssignment])

  useEffect(() => {
    return () => {
      if (photoPreviewUrl) URL.revokeObjectURL(photoPreviewUrl)
    }
  }, [photoPreviewUrl])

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
    setPhotoFile(file)
    setPhotoPreviewUrl(file ? URL.createObjectURL(file) : null)
    if (file && !gpsCoords) {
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
      setNotice(`Recorded response: ${decision}.`)
      setDecisionNote('')
      await loadAssignment()
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to submit confirmation response.')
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
      fd.append('file', photoFile)
      fd.append('completion_notes', completionNotes.trim())
      if (gpsCoords) {
        fd.append('device_latitude', String(gpsCoords.lat))
        fd.append('device_longitude', String(gpsCoords.lon))
      }
      const res = (await uploadEvidenceViaContractorPortal(assignmentId, fd)) as {
        gps_verification_status?: string
        gps_distance_meters?: number | null
        duplicate_match_warning?: string | null
      }
      setLastUploadCheck({
        gpsStatus: res?.gps_verification_status,
        distanceMeters: res?.gps_distance_meters,
        duplicateWarning: res?.duplicate_match_warning,
      })
      handleSelectPhoto(null)
      setCompletionNotes('')
      setNotice('Completion photo submitted for officer verification.')
      await loadAssignment()
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to upload completion evidence.')
    } finally {
      setBusy(false)
    }
  }

  return (
    <main className="min-h-screen bg-[var(--ls-canvas)] px-4 py-8 text-[var(--ls-ink)]">
      <div className="mx-auto max-w-2xl space-y-6 rounded-2xl border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-6 shadow-sm">
        <header className="border-b border-[var(--ls-divider)] pb-4">
          <p className="text-sm font-medium text-[var(--ls-brand)]">
            LokSuno field contractor portal
          </p>
          <h1 className="mt-1 text-2xl font-semibold text-[var(--ls-ink)]">
            Assignment confirmation and completion proof
          </h1>
        </header>

        {!assignmentId || !token ? (
          <p role="alert" className="rounded-lg border border-amber-200 bg-amber-50 p-4 text-sm text-amber-950">
            Open the signed assignment link sent to your registered email or WhatsApp.
          </p>
        ) : loading ? (
          <p className="py-8 text-sm text-[var(--ls-muted)]">Loading assignment details…</p>
        ) : error ? (
          <p role="alert" className="rounded-lg border border-red-200 bg-red-50 p-4 text-sm text-red-900">
            {error}
          </p>
        ) : assignment ? (
          <div className="space-y-6 text-sm">
            {notice ? (
              <div role="status" className="space-y-1 rounded-lg border border-emerald-200 bg-emerald-50 p-3 text-sm text-emerald-950">
                <p className="font-medium">{notice}</p>
                {lastUploadCheck?.gpsStatus ? (
                  <p className="text-xs tabular-nums text-emerald-900">
                    GPS check: {lastUploadCheck.gpsStatus}
                    {typeof lastUploadCheck.distanceMeters === 'number'
                      ? ` (${Math.round(lastUploadCheck.distanceMeters)} m from case location)`
                      : ''}
                  </p>
                ) : null}
                {lastUploadCheck?.duplicateWarning ? (
                  <p className="text-xs font-medium text-amber-900">
                    Flagged for officer review: {lastUploadCheck.duplicateWarning}
                  </p>
                ) : null}
              </div>
            ) : null}

            <section className="space-y-3 rounded-xl border border-[var(--ls-divider)] bg-[var(--ls-canvas)] p-4">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span className="font-mono text-sm font-medium text-[var(--ls-brand)]">
                  {assignment.tracking_ref}
                </span>
                <StatusBadge label={assignment.assignment_status} tone="info" />
              </div>
              <h2 className="text-base font-semibold text-[var(--ls-ink)]">{assignment.grievance_title}</h2>
              <p className="text-sm text-[var(--ls-muted)]">{assignment.grievance_summary}</p>
              <dl className="grid grid-cols-1 gap-3 pt-2 text-sm sm:grid-cols-2">
                <div>
                  <dt className="text-xs text-[var(--ls-muted)]">Department</dt>
                  <dd className="font-medium text-[var(--ls-ink)]">{assignment.department_name}</dd>
                </div>
                <div>
                  <dt className="text-xs text-[var(--ls-muted)]">Location</dt>
                  <dd className="font-medium text-[var(--ls-ink)]">{assignment.location_label}</dd>
                </div>
                <div>
                  <dt className="text-xs text-[var(--ls-muted)]">Scheduled visit</dt>
                  <dd className="font-mono tabular-nums text-[var(--ls-ink)]">
                    {assignment.visit_date} ({assignment.visit_window_start.slice(0, 5)}–{assignment.visit_window_end.slice(0, 5)})
                  </dd>
                </div>
                <div>
                  <dt className="text-xs text-[var(--ls-muted)]">Resolution deadline</dt>
                  <dd className="font-mono tabular-nums text-[var(--ls-ink)]">{assignment.resolution_deadline}</dd>
                </div>
              </dl>
              <div className="border-t border-[var(--ls-divider)] pt-3">
                <span className="font-medium text-[var(--ls-ink)]">Work instructions: </span>
                <span className="text-[var(--ls-muted)]">{assignment.work_instructions}</span>
              </div>
            </section>

            {assignment.assignment_status === 'PENDING_CONFIRMATION' ? (
              <section className="space-y-3 rounded-xl border border-[var(--ls-divider)] p-4">
                <p className="font-medium text-[var(--ls-ink)]">Respond before deadline</p>
                <textarea
                  rows={2}
                  value={decisionNote}
                  onChange={(e) => setDecisionNote(e.target.value)}
                  placeholder="Optional ETA or reason for rejection"
                  className="w-full rounded-lg border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-3 text-sm"
                />
                <div className="flex flex-wrap gap-2">
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => void handleDecision('ACCEPT')}
                    className="min-h-[44px] rounded-lg bg-emerald-700 px-4 text-sm font-medium text-white transition-colors hover:bg-emerald-800 disabled:opacity-50"
                  >
                    Accept assignment
                  </button>
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => void handleDecision('REJECT')}
                    className="min-h-[44px] rounded-lg border border-red-200 bg-red-50 px-4 text-sm font-medium text-red-900 transition-colors hover:bg-red-100 disabled:opacity-50"
                  >
                    Reject assignment
                  </button>
                </div>
              </section>
            ) : null}

            {assignment.assignment_status === 'ACCEPTED' ? (
              <button
                type="button"
                disabled={busy}
                onClick={() => void handleDecision('START_WORK')}
                className="min-h-[44px] rounded-lg bg-[var(--ls-brand)] px-4 text-sm font-medium text-[var(--ls-on-brand)] transition-opacity hover:opacity-90 disabled:opacity-50"
              >
                Mark work in progress
              </button>
            ) : null}

            {['ACCEPTED', 'IN_PROGRESS', 'COMPLETED'].includes(assignment.assignment_status) ? (
              <form
                onSubmit={(e) => void handleUploadEvidence(e)}
                className="space-y-4 rounded-xl border border-[var(--ls-divider)] p-4"
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <p className="font-medium text-[var(--ls-ink)]">Live camera completion proof</p>
                    <p className="text-xs text-[var(--ls-muted)]">
                      Use the rear camera at the site so GPS distance and server timestamp can be checked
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

                {gpsError ? (
                  <p role="alert" className="text-xs text-amber-800">{gpsError}</p>
                ) : null}

                <div className="flex flex-wrap items-center gap-3">
                  <label className="inline-flex min-h-[44px] cursor-pointer items-center justify-center rounded-lg border border-[var(--ls-divider)] bg-[var(--ls-surface)] px-4 text-sm font-medium text-[var(--ls-ink)] transition-colors hover:bg-[var(--ls-hover)]">
                    <input
                      type="file"
                      accept="image/jpeg,image/png,image/webp"
                      capture="environment"
                      onChange={(e) => handleSelectPhoto(e.target.files?.[0] ?? null)}
                      className="sr-only"
                    />
                    {photoFile ? 'Retake live photo' : 'Open rear camera'}
                  </label>
                  <label className="inline-flex min-h-[44px] cursor-pointer items-center justify-center rounded-lg border border-[var(--ls-divider)] bg-[var(--ls-canvas)] px-4 text-sm font-medium text-[var(--ls-muted)] transition-colors hover:bg-[var(--ls-hover)]">
                    <input
                      type="file"
                      accept="image/jpeg,image/png,image/webp"
                      onChange={(e) => handleSelectPhoto(e.target.files?.[0] ?? null)}
                      className="sr-only"
                    />
                    Choose image file
                  </label>
                </div>

                {photoPreviewUrl ? (
                  <div className="overflow-hidden rounded-lg border border-[var(--ls-divider)]">
                    <img
                      src={photoPreviewUrl}
                      alt="Completion proof preview"
                      className="max-h-64 w-full object-cover"
                    />
                  </div>
                ) : null}

                <textarea
                  rows={2}
                  value={completionNotes}
                  onChange={(e) => setCompletionNotes(e.target.value)}
                  placeholder="Describe the completed work and site condition"
                  className="w-full rounded-lg border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-3 text-sm"
                />
                <button
                  type="submit"
                  disabled={busy || !photoFile}
                  className="min-h-[44px] w-full rounded-lg bg-[var(--ls-brand)] px-4 text-sm font-medium text-[var(--ls-on-brand)] transition-opacity hover:opacity-90 disabled:opacity-45"
                >
                  {busy ? 'Uploading proof…' : 'Submit proof for officer verification'}
                </button>
              </form>
            ) : null}
          </div>
        ) : null}
      </div>
    </main>
  )
}
