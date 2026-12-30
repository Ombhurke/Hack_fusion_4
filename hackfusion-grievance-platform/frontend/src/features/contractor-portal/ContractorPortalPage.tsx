import React, { useCallback, useEffect, useMemo, useState } from 'react'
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
  const [completionNotes, setCompletionNotes] = useState('')
  const [gpsCoords, setGpsCoords] = useState<{ lat: number; lon: number; accuracy?: number } | null>(null)
  const [gpsError, setGpsError] = useState<string | null>(null)

  const previewUrl = useMemo(() => (photoFile ? URL.createObjectURL(photoFile) : null), [photoFile])

  useEffect(() => {
    if (!previewUrl) return
    return () => {
      URL.revokeObjectURL(previewUrl)
    }
  }, [previewUrl])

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

  const captureBrowserGps = () => {
    setGpsError(null)
    if (typeof navigator === 'undefined' || !navigator.geolocation) {
      setGpsError('Location is not available on this device.')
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
        setGpsError('Allow location access to attach GPS coordinates.')
      },
      { enableHighAccuracy: true, timeout: 8000 },
    )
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
      setError('Take or select a completion photo first.')
      return
    }
    setBusy(true)
    setNotice(null)
    setError(null)
    try {
      const fd = new FormData()
      fd.append('token', token)
      fd.append('file', photoFile)
      fd.append('completion_notes', completionNotes.trim())
      if (gpsCoords) {
        fd.append('device_latitude', String(gpsCoords.lat))
        fd.append('device_longitude', String(gpsCoords.lon))
      }
      await uploadEvidenceViaContractorPortal(assignmentId, fd)
      setPhotoFile(null)
      setCompletionNotes('')
      setNotice('Proof photo submitted for officer verification.')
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
      : assignment?.assignment_status === 'REJECTED'
        ? 'danger'
        : assignment?.assignment_status === 'PENDING_CONFIRMATION'
          ? 'warning'
          : 'info'

  return (
    <main className="min-h-screen bg-[var(--ls-canvas)] px-4 py-8 text-[var(--ls-ink)]">
      <div className="mx-auto max-w-xl space-y-5 rounded-2xl border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-5 shadow-xs sm:p-6">
        <header className="flex flex-wrap items-start justify-between gap-3 border-b border-[var(--ls-divider)] pb-4">
          <div>
            <p className="text-xs font-semibold uppercase tracking-wide text-[var(--ls-brand)]">
              LokSuno Field Task
            </p>
            <h1 className="mt-1 text-xl font-semibold text-[var(--ls-ink)]">
              Task Response &amp; Proof Form
            </h1>
          </div>
          <LanguageSelector compact />
        </header>

        {!assignmentId || !token ? (
          <div className="space-y-2 rounded-xl border border-[var(--ls-divider)] bg-[var(--ls-canvas)] p-4 text-sm text-[var(--ls-ink-secondary)]">
            <p className="font-medium text-[var(--ls-ink)]">
              Open this form from your WhatsApp or Email link.
            </p>
            <p className="text-xs leading-relaxed text-[var(--ls-muted)]">
              To accept or reject a task quickly, reply <strong className="text-[var(--ls-ink)]">ACCEPT</strong> or{' '}
              <strong className="text-[var(--ls-ink)]">REJECT</strong> directly on WhatsApp. Use the signed link in
              that message to upload your completion photo and GPS proof.
            </p>
          </div>
        ) : loading ? (
          <div className="h-32 animate-pulse rounded-xl bg-[var(--ls-surface-subtle)]" />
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
              <p
                role="status"
                className="rounded-xl border border-[var(--ls-state-success-border)] bg-[var(--ls-state-success-bg)] px-3.5 py-2.5 text-xs font-medium text-[var(--ls-state-success-fg)]"
              >
                {notice}
              </p>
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
                <span className="font-mono text-sm font-semibold text-[var(--ls-brand)]">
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
                  <dd className="mt-0.5 font-medium text-[var(--ls-ink)]">{assignment.location_label}</dd>
                </div>
                <div>
                  <dt className="text-[var(--ls-muted)]">Visit Window</dt>
                  <dd className="mt-0.5 font-mono text-[var(--ls-ink)]">
                    {assignment.visit_date} ({assignment.visit_window_start.slice(0, 5)}–{assignment.visit_window_end.slice(0, 5)})
                  </dd>
                </div>
                <div>
                  <dt className="text-[var(--ls-muted)]">Deadline</dt>
                  <dd className="mt-0.5 font-mono text-[var(--ls-ink)]">{assignment.resolution_deadline}</dd>
                </div>
              </dl>
              {assignment.work_instructions ? (
                <div className="border-t border-[var(--ls-divider)] pt-2.5">
                  <span className="font-semibold text-[var(--ls-ink)]">Instructions: </span>
                  <span className="text-[var(--ls-ink-secondary)]">{assignment.work_instructions}</span>
                </div>
              ) : null}
            </section>

            {/* Step 1: Respond */}
            {assignment.assignment_status === 'PENDING_CONFIRMATION' ? (
              <section className="space-y-3 rounded-xl border border-[var(--ls-divider)] p-4 text-xs">
                <div className="flex flex-wrap items-center justify-between gap-1">
                  <p className="text-sm font-semibold text-[var(--ls-ink)]">1. Confirm this task</p>
                  <span className="text-[11px] text-[var(--ls-muted)]">
                    Or reply ACCEPT / REJECT on WhatsApp
                  </span>
                </div>
                <textarea
                  rows={2}
                  value={decisionNote}
                  onChange={(e) => setDecisionNote(e.target.value)}
                  placeholder="Optional note or ETA..."
                  className="w-full rounded-lg border border-[var(--ls-divider)] bg-[var(--ls-canvas)] p-2.5 text-xs text-[var(--ls-ink)]"
                />
                <div className="flex flex-wrap gap-2">
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => void handleDecision('ACCEPT')}
                    className="rounded-lg bg-[var(--ls-brand)] px-4 py-2 font-semibold text-[var(--ls-on-brand)] hover:bg-[var(--ls-brand-hover)] disabled:opacity-50"
                  >
                    Accept Assignment
                  </button>
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => void handleDecision('REJECT')}
                    className="rounded-lg border border-[var(--ls-state-danger-border)] bg-[var(--ls-state-danger-bg)] px-4 py-2 font-semibold text-[var(--ls-state-danger-fg)] disabled:opacity-50"
                  >
                    Reject Assignment
                  </button>
                </div>
              </section>
            ) : null}

            {/* Step 2: Start Work */}
            {assignment.assignment_status === 'ACCEPTED' ? (
              <section className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-[var(--ls-divider)] p-4 text-xs">
                <p className="font-semibold text-[var(--ls-ink)]">2. Start field work</p>
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => void handleDecision('START_WORK')}
                  className="rounded-lg bg-[var(--ls-brand)] px-4 py-2 font-semibold text-[var(--ls-on-brand)] hover:bg-[var(--ls-brand-hover)] disabled:opacity-50"
                >
                  Mark Field Work In Progress
                </button>
              </section>
            ) : null}

            {/* Step 3: Submit Completion Proof */}
            {['ACCEPTED', 'IN_PROGRESS', 'COMPLETED'].includes(assignment.assignment_status) ? (
              <form
                onSubmit={(e) => void handleUploadEvidence(e)}
                className="space-y-3 rounded-xl border border-[var(--ls-divider)] p-4 text-xs"
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <p className="text-sm font-semibold text-[var(--ls-ink)]">
                    Submit completion proof
                  </p>
                  <button
                    type="button"
                    onClick={captureBrowserGps}
                    className="rounded-lg border border-[var(--ls-divider)] bg-[var(--ls-canvas)] px-2.5 py-1.5 text-[11px] font-medium text-[var(--ls-ink)] hover:bg-[var(--ls-hover)]"
                  >
                    {gpsCoords
                      ? `GPS ${gpsCoords.lat.toFixed(4)}, ${gpsCoords.lon.toFixed(4)}${gpsCoords.accuracy ? ` (±${gpsCoords.accuracy}m)` : ''}`
                      : 'Attach GPS Location'}
                  </button>
                </div>
                {gpsError ? (
                  <p className="text-[11px] text-[var(--ls-state-warning-fg)]">{gpsError}</p>
                ) : null}

                <label className="block">
                  <span className="sr-only">Take or choose completion photo</span>
                  <input
                    type="file"
                    accept="image/jpeg,image/png,image/webp"
                    capture="environment"
                    onChange={(e) => setPhotoFile(e.target.files?.[0] ?? null)}
                    className="block w-full rounded-lg border border-dashed border-[var(--ls-border-strong)] bg-[var(--ls-canvas)] p-2.5 text-xs text-[var(--ls-ink)] file:mr-3 file:rounded-md file:border-0 file:bg-[var(--ls-brand)] file:px-3 file:py-1.5 file:text-xs file:font-semibold file:text-[var(--ls-on-brand)]"
                  />
                </label>

                {previewUrl ? (
                  <img
                    src={previewUrl}
                    alt="Selected completion proof preview"
                    className="max-h-56 w-auto rounded-lg border border-[var(--ls-divider)] object-contain"
                  />
                ) : null}

                <textarea
                  rows={2}
                  value={completionNotes}
                  onChange={(e) => setCompletionNotes(e.target.value)}
                  placeholder="Short note on completed work..."
                  className="w-full rounded-lg border border-[var(--ls-divider)] bg-[var(--ls-canvas)] p-2.5 text-xs text-[var(--ls-ink)]"
                />
                <button
                  type="submit"
                  disabled={busy || !photoFile}
                  className="w-full rounded-lg bg-[var(--ls-brand)] px-4 py-2.5 font-semibold text-[var(--ls-on-brand)] hover:bg-[var(--ls-brand-hover)] disabled:opacity-50"
                >
                  {busy ? 'Uploading...' : 'Submit Proof Photo'}
                </button>
              </form>
            ) : null}

            {/* Submitted Proofs */}
            {assignment.evidence && assignment.evidence.length > 0 ? (
              <section className="space-y-2 rounded-xl border border-[var(--ls-divider)] bg-[var(--ls-canvas)] p-4 text-xs">
                <p className="font-semibold text-[var(--ls-ink)]">
                  Submitted proofs ({assignment.evidence.length})
                </p>
                <ul className="space-y-1.5">
                  {assignment.evidence.map((ev, idx) => (
                    <li
                      key={ev.id ?? idx}
                      className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-[var(--ls-divider)] bg-[var(--ls-surface)] px-3 py-2"
                    >
                      <span className="truncate font-medium text-[var(--ls-ink)]">
                        {ev.original_filename || `Proof ${idx + 1}`}
                      </span>
                      <span className="font-mono text-[10px] text-[var(--ls-muted)]">
                        {formatStatusLabel(ev.verification_status || 'PENDING')}
                      </span>
                    </li>
                  ))}
                </ul>
              </section>
            ) : null}
          </div>
        ) : null}
      </div>
    </main>
  )
}
