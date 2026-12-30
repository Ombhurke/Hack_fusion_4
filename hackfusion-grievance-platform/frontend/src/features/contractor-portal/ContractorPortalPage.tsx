import React, { useCallback, useEffect, useState } from 'react'
import { LanguageSelector } from '../../components/LanguageSelector'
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
  const [completionNotes, setCompletionNotes] = useState('')
  const [gpsCoords, setGpsCoords] = useState<{ lat: number; lon: number } | null>(null)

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

  const captureBrowserGps = () => {
    if (typeof navigator === 'undefined' || !navigator.geolocation) return
    navigator.geolocation.getCurrentPosition(
      (pos) => {
        setGpsCoords({ lat: pos.coords.latitude, lon: pos.coords.longitude })
      },
      () => {},
      { enableHighAccuracy: true, timeout: 6000 },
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
      setError('Select a JPEG, PNG, or WebP completion photo first.')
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
      setNotice('Completion photo uploaded for officer verification.')
      await loadAssignment()
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to upload completion evidence.')
    } finally {
      setBusy(false)
    }
  }

  return (
    <main className="min-h-screen bg-[var(--ls-surface-paper)] px-4 py-8">
      <div className="mx-auto max-w-2xl space-y-5 rounded-xl border border-[var(--ls-border)] bg-white p-6 shadow-sm">
        <div className="flex flex-wrap items-start justify-between gap-3 border-b border-[var(--ls-divider)] pb-4">
          <div>
            <p className="text-xs font-semibold uppercase tracking-wide text-[#24586D]">
              LokSuno Field Contractor Portal
            </p>
            <h1 className="mt-1 text-xl font-semibold text-[var(--ls-ink)]">
              Assignment Confirmation &amp; Work Completion
            </h1>
          </div>
          <LanguageSelector compact />
        </div>

        {!assignmentId || !token ? (
          <p role="alert" className="rounded border border-amber-200 bg-amber-50 p-4 text-sm text-amber-950">
            Open the unique assignment confirmation link sent to your registered Email or WhatsApp.
          </p>
        ) : loading ? (
          <div className="h-32 animate-pulse rounded bg-slate-100" />
        ) : error ? (
          <p role="alert" className="rounded border border-red-200 bg-red-50 p-4 text-sm text-red-900">
            {error}
          </p>
        ) : assignment ? (
          <div className="space-y-5 text-sm">
            {notice ? (
              <p role="status" className="rounded border border-emerald-200 bg-emerald-50 p-3 text-xs text-emerald-950">
                {notice}
              </p>
            ) : null}

            <div className="rounded-lg border border-slate-200 bg-slate-50 p-4 space-y-2 text-xs">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span className="font-mono text-sm font-semibold text-[#24586D]">
                  {assignment.tracking_ref}
                </span>
                <StatusBadge label={assignment.assignment_status} tone="info" />
              </div>
              <h2 className="text-base font-semibold text-slate-900">{assignment.grievance_title}</h2>
              <p className="text-slate-700">{assignment.grievance_summary}</p>
              <dl className="grid grid-cols-1 gap-2 pt-2 sm:grid-cols-2">
                <div>
                  <dt className="text-slate-500">Department</dt>
                  <dd className="font-medium text-slate-900">{assignment.department_name}</dd>
                </div>
                <div>
                  <dt className="text-slate-500">Location</dt>
                  <dd className="font-medium text-slate-900">{assignment.location_label}</dd>
                </div>
                <div>
                  <dt className="text-slate-500">Scheduled Visit</dt>
                  <dd className="font-mono text-slate-900">
                    {assignment.visit_date} ({assignment.visit_window_start.slice(0, 5)}–{assignment.visit_window_end.slice(0, 5)})
                  </dd>
                </div>
                <div>
                  <dt className="text-slate-500">Resolution Deadline</dt>
                  <dd className="font-mono text-slate-900">{assignment.resolution_deadline}</dd>
                </div>
              </dl>
              <div className="border-t border-slate-200 pt-2">
                <span className="font-semibold text-slate-800">Work Instructions: </span>
                <span className="text-slate-700">{assignment.work_instructions}</span>
              </div>
            </div>

            {assignment.assignment_status === 'PENDING_CONFIRMATION' ? (
              <div className="space-y-3 rounded-lg border border-slate-200 p-4 text-xs">
                <p className="font-semibold text-slate-900">Respond Before Deadline</p>
                <textarea
                  rows={2}
                  value={decisionNote}
                  onChange={(e) => setDecisionNote(e.target.value)}
                  placeholder="Optional acceptance ETA or reason for rejection..."
                  className="w-full rounded border border-slate-300 p-2"
                />
                <div className="flex flex-wrap gap-2">
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => void handleDecision('ACCEPT')}
                    className="rounded bg-emerald-700 px-4 py-2 font-semibold text-white hover:bg-emerald-800"
                  >
                    Accept Assignment
                  </button>
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => void handleDecision('REJECT')}
                    className="rounded border border-red-200 bg-red-50 px-4 py-2 font-semibold text-red-900 hover:bg-red-100"
                  >
                    Reject Assignment
                  </button>
                </div>
              </div>
            ) : null}

            {assignment.assignment_status === 'ACCEPTED' ? (
              <button
                type="button"
                disabled={busy}
                onClick={() => void handleDecision('START_WORK')}
                className="rounded bg-[#24586D] px-4 py-2 text-xs font-semibold text-white hover:bg-[#1E4B5D]"
              >
                Mark Field Work In Progress
              </button>
            ) : null}

            {['ACCEPTED', 'IN_PROGRESS', 'COMPLETED'].includes(assignment.assignment_status) ? (
              <form
                onSubmit={(e) => void handleUploadEvidence(e)}
                className="space-y-3 rounded-lg border border-slate-200 p-4 text-xs"
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <p className="font-semibold text-slate-900">Upload Completion Photograph</p>
                  <button
                    type="button"
                    onClick={captureBrowserGps}
                    className="rounded border border-slate-300 bg-slate-50 px-2.5 py-1 text-[11px] font-medium text-slate-800"
                  >
                    {gpsCoords
                      ? `GPS Attached (${gpsCoords.lat.toFixed(4)}, ${gpsCoords.lon.toFixed(4)})`
                      : 'Attach Current GPS Location'}
                  </button>
                </div>
                <input
                  type="file"
                  accept="image/jpeg,image/png,image/webp"
                  onChange={(e) => setPhotoFile(e.target.files?.[0] ?? null)}
                  className="block w-full text-xs"
                />
                <textarea
                  rows={2}
                  value={completionNotes}
                  onChange={(e) => setCompletionNotes(e.target.value)}
                  placeholder="Describe completed work / site inspection remarks..."
                  className="w-full rounded border border-slate-300 p-2"
                />
                <button
                  type="submit"
                  disabled={busy || !photoFile}
                  className="rounded bg-[#14213d] px-4 py-2 font-semibold text-white disabled:opacity-50"
                >
                  {busy ? 'Uploading...' : 'Submit Completion Photo for Officer Verification'}
                </button>
              </form>
            ) : null}
          </div>
        ) : null}
      </div>
    </main>
  )
}
