import React, { useCallback, useEffect, useState } from 'react'
import { StatusBadge, type BadgeTone } from '../../components/ui'
import { useLocale } from '../../i18n/localeContextState'
import {
  fetchContractorWorkspace,
  fetchOfficerProofAssessment,
  signContractorEvidenceUrl,
  verifyCompletionEvidence,
  type BeforeAfterLocationComparison,
  type ContractorCompletionEvidenceItem,
  type OfficerProofAssessment,
} from '../contractor-portal/contractorApi'
import { BeforeAfterLocationCard } from '../contractor-portal/BeforeAfterLocationCard'

export interface ContractorEvidenceReviewSectionProps {
  trackingRef: string
  grievanceId: string
  refreshToken?: number
  onMutated?: () => void
  onCountChange?: (count: number) => void
}

function gpsBadge(
  status?: string,
  distanceMeters?: number | null,
): { label: string; tone: BadgeTone; flagged: boolean } {
  const dist = typeof distanceMeters === 'number' ? ` (${distanceMeters.toFixed(1)} m / 150 m)` : ''
  switch (status) {
    case 'WITHIN_RADIUS':
      return { label: `Within site range${dist}`, tone: 'success', flagged: false }
    case 'OUTSIDE_RADIUS':
      return { label: `Outside 150 m${dist}`, tone: 'warning', flagged: true }
    case 'GPS_MISSING':
      return { label: 'No GPS found', tone: 'warning', flagged: true }
    case 'CASE_LOCATION_MISSING':
      return { label: 'Site GPS unavailable', tone: 'neutral', flagged: false }
    default:
      return { label: 'GPS unverified', tone: 'warning', flagged: true }
  }
}

function formatCoordPair(lat?: number | null, lon?: number | null): string {
  if (typeof lat !== 'number' || typeof lon !== 'number') return 'Unavailable'
  return `${lat.toFixed(6)}, ${lon.toFixed(6)}`
}

function gpsSourceLabel(source?: string): string {
  if (source === 'exif') return 'Photo EXIF'
  if (source === 'device_reported') return 'Device GPS'
  return 'Unavailable'
}

function verificationBadge(status: string): { label: string; tone: BadgeTone } {
  if (status === 'APPROVED') return { label: 'Approved', tone: 'success' }
  if (status === 'REJECTED') return { label: 'Rejected', tone: 'danger' }
  return { label: 'Pending review', tone: 'warning' }
}

const ASSESSMENT_TONE: Record<OfficerProofAssessment['verdict'], 'success' | 'warning' | 'danger' | 'neutral'> = {
  SAME_SPOT_WORK_VISIBLE: 'success',
  SAME_SPOT_LOW_CHANGE: 'warning',
  SAME_GPS_DIFFERENT_SCENE: 'warning',
  GPS_MISSING_REVIEW: 'warning',
  LIKELY_DUPLICATE_IMAGE: 'danger',
  LOCATION_MISMATCH: 'danger',
  INSUFFICIENT_DATA: 'neutral',
}
const TONE_CLASS = {
  success: 'border-[var(--ls-state-success-border)] text-[var(--ls-state-success-fg)]',
  warning: 'border-[var(--ls-state-warning-border)] text-[var(--ls-state-warning-fg)]',
  danger: 'border-[var(--ls-state-danger-border)] text-[var(--ls-state-danger-fg)]',
  neutral: 'border-[var(--ls-divider)] text-[var(--ls-muted)]',
}

/** Advice in one line. It never decides, and no button depends on it. Null means that the call failed. */
const AssessmentLine: React.FC<{ result: OfficerProofAssessment | null }> = ({ result }) => {
  const tone = result ? ASSESSMENT_TONE[result.verdict] : 'neutral'
  const scored = result && result.verdict !== 'INSUFFICIENT_DATA'
  return (
    <p data-tone={tone} className={`rounded-md border px-2.5 py-1.5 font-mono text-xs tabular-nums ${TONE_CLASS[tone]}`}>
      {scored ? `Verification score: ${result.combined_score}/100` : 'Verification score unavailable'}
      {result ? ` · ${result.one_line_summary}` : ''}
    </p>
  )
}

/**
 * Officer-facing review cards for contractor BEFORE / AFTER photos inside the
 * grievance's Evidence & Verification tab.
 *
 * - Approving a BEFORE photo verifies baseline condition only (never resolves).
 * - Approving an AFTER photo moves the grievance to RESOLVED and exposes ONLY
 *   that approved AFTER photo on the citizen receipt.
 */
export const ContractorEvidenceReviewSection: React.FC<ContractorEvidenceReviewSectionProps> = ({
  trackingRef,
  grievanceId,
  refreshToken = 0,
  onMutated,
  onCountChange,
}) => {
  const { formatDateTime } = useLocale()
  const [items, setItems] = useState<Array<ContractorCompletionEvidenceItem & { contractorLabel: string }>>([])
  const [comparisons, setComparisons] = useState<BeforeAfterLocationComparison[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)
  const [previewUrls, setPreviewUrls] = useState<Record<string, { url: string; expired: boolean }>>({})
  const [previewBusyId, setPreviewBusyId] = useState<string | null>(null)
  const [rejectingId, setRejectingId] = useState<string | null>(null)
  const [rejectReason, setRejectReason] = useState('')
  const [actionBusyId, setActionBusyId] = useState<string | null>(null)

  // Reset previews and form state immediately when switching grievances.
  useEffect(() => {
    setPreviewUrls({})
    setRejectingId(null)
    setRejectReason('')
    setNotice(null)
    setError(null)
  }, [trackingRef, grievanceId])

  const loadEvidence = useCallback(async () => {
    setLoading(true)
    setError(null)
    try {
      const ws = await fetchContractorWorkspace({ grievanceRefOrId: trackingRef })
      const assignments = Array.isArray(ws?.assignments) ? ws.assignments : []
      const matchingAssignments = assignments.filter((a) => a.grievance_id === grievanceId)
      const collected = matchingAssignments.flatMap((a) =>
        (Array.isArray(a.evidence) ? a.evidence : []).map((ev) => ({
          ...ev,
          contractorLabel: a.contractor_name || 'Assigned contractor',
        })),
      )
      collected.sort((a, b) => new Date(b.submitted_at).getTime() - new Date(a.submitted_at).getTime())
      setItems(collected)
      setComparisons(
        matchingAssignments
          .map((a) => a.before_after_comparison)
          .filter((c): c is BeforeAfterLocationComparison => Boolean(c)),
      )
      onCountChange?.(collected.length)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to load contractor photos.')
      setItems([])
      setComparisons([])
      onCountChange?.(0)
    } finally {
      setLoading(false)
    }
  }, [grievanceId, onCountChange, trackingRef])

  useEffect(() => {
    void loadEvidence()
  }, [loadEvidence, refreshToken])

  // One question for each assignment that has both photos. Its text changes when a photo does.
  const isActive = (ev: ContractorCompletionEvidenceItem) => ev.verification_status !== 'REJECTED'
  const isBefore = (ev: ContractorCompletionEvidenceItem) => (ev.evidence_role || 'AFTER').toUpperCase() === 'BEFORE'
  const comparable = [...new Set(items.map((ev) => ev.assignment_id))].filter((id) => {
    const active = items.filter((ev) => ev.assignment_id === id && isActive(ev))
    return active.some(isBefore) && active.some((ev) => !isBefore(ev))
  })
  const question = comparable
    .map((id) => `${id}:${items.filter((ev) => ev.assignment_id === id && isActive(ev)).map((ev) => ev.id).join('+')}`)
    .join('|')
  const [assessments, setAssessments] = useState<Record<string, OfficerProofAssessment | null>>({})
  useEffect(() => {
    let current = true
    for (const id of question ? question.split('|').map((part) => part.split(':')[0]) : []) {
      fetchOfficerProofAssessment(id)
        .catch(() => null)
        .then((result) => { if (current) setAssessments((held) => ({ ...held, [id]: result })) })
    }
    return () => { current = false }
  }, [question, refreshToken])

  const handleTogglePreview = async (ev: ContractorCompletionEvidenceItem) => {
    const existing = previewUrls[ev.id]
    if (existing && !existing.expired) {
      setPreviewUrls((prev) => {
        const next = { ...prev }
        delete next[ev.id]
        return next
      })
      return
    }
    setPreviewBusyId(ev.id)
    setError(null)
    try {
      const { signed_url } = await signContractorEvidenceUrl(ev.id)
      setPreviewUrls((prev) => ({
        ...prev,
        [ev.id]: { url: signed_url, expired: false },
      }))
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to load signed photo preview.')
    } finally {
      setPreviewBusyId(null)
    }
  }

  const handleDecision = async (
    ev: ContractorCompletionEvidenceItem,
    decision: 'APPROVE' | 'REJECT',
  ) => {
    const role = (ev.evidence_role || 'AFTER').toUpperCase() === 'BEFORE' ? 'BEFORE' : 'AFTER'
    const trimmed = rejectReason.trim()
    if (decision === 'REJECT' && trimmed.length < 5) {
      setError('Enter a rejection reason of at least 5 characters.')
      return
    }
    setActionBusyId(ev.id)
    setError(null)
    setNotice(null)
    try {
      await verifyCompletionEvidence(ev.id, {
        decision,
        reason:
          decision === 'REJECT'
            ? trimmed
            : role === 'BEFORE'
              ? 'BEFORE photo verified and approved.'
              : 'AFTER completion photo verified and approved.',
        target_terminal_status: 'RESOLVED',
      })
      setRejectingId(null)
      setRejectReason('')
      setNotice(
        decision === 'APPROVE'
          ? role === 'BEFORE'
            ? 'BEFORE photo approved. Grievance stays open until the AFTER photo is approved.'
            : 'AFTER photo approved — grievance resolved and citizen receipt updated.'
          : `${role} photo rejected and contractor notified to re-upload.`,
      )
      await loadEvidence()
      onMutated?.()
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to save review decision.')
      await loadEvidence()
    } finally {
      setActionBusyId(null)
    }
  }

  if (loading && items.length === 0) {
    return (
      <p className="rounded-lg border border-[var(--ls-divider)] bg-[var(--ls-canvas)] px-3.5 py-3 text-xs text-[var(--ls-muted)]">
        Loading contractor photos…
      </p>
    )
  }

  if (error && items.length === 0) {
    return (
      <p role="alert" className="rounded-lg border border-red-200 bg-red-50 px-3 py-2 text-xs text-red-900">
        {error}
      </p>
    )
  }

  if (items.length === 0) {
    return null
  }

  return (
    <div className="space-y-2.5">
      {notice ? (
        <p role="status" className="rounded-lg border border-[var(--ls-state-success-border)] bg-[var(--ls-state-success-bg)] px-3 py-2 text-xs text-[var(--ls-state-success-fg)]">
          {notice}
        </p>
      ) : null}
      {error ? (
        <p role="alert" className="rounded-lg border border-red-200 bg-red-50 px-3 py-2 text-xs text-red-900">
          {error}
        </p>
      ) : null}

      {comparisons.map((comp, idx) => (
        <BeforeAfterLocationCard key={comp.after_evidence_id || comp.before_evidence_id || idx} comparison={comp} />
      ))}
      {comparable.map((id) => (id in assessments ? <AssessmentLine key={id} result={assessments[id]} /> : null))}

      <ul className="space-y-2.5">
        {items.map((ev) => {
          const role = (ev.evidence_role || 'AFTER').toUpperCase() === 'BEFORE' ? 'BEFORE' : 'AFTER'
          const gps = gpsBadge(ev.gps_verification_status, ev.gps_distance_meters)
          const vBadge = verificationBadge(ev.verification_status)
          const hasCoords = typeof ev.gps_latitude === 'number' && typeof ev.gps_longitude === 'number'
          const mapHref = hasCoords
            ? `https://www.google.com/maps?q=${ev.gps_latitude!.toFixed(6)},${ev.gps_longitude!.toFixed(6)}`
            : null
          const preview = previewUrls[ev.id]
          const isPending = ev.verification_status === 'PENDING_REVIEW'
          return (
            <li
              key={ev.id}
              className="space-y-2 rounded-lg border border-[var(--ls-divider)] bg-[var(--ls-canvas)] p-3 text-xs"
            >
              <div className="flex flex-wrap items-start justify-between gap-2">
                <div className="min-w-0 space-y-1">
                  <div className="flex flex-wrap items-center gap-1.5">
                    <span
                      className={`rounded border px-1.5 py-0.5 font-mono text-[11px] font-medium ${
                        role === 'BEFORE'
                          ? 'border-sky-200 bg-sky-50 text-sky-900'
                          : 'border-emerald-200 bg-emerald-50 text-emerald-900'
                      }`}
                    >
                      {role}
                    </span>
                    <span translate="no" className="notranslate truncate font-medium text-[var(--ls-ink)]">
                      {ev.original_filename}
                    </span>
                    <StatusBadge size="sm" label={vBadge.label} tone={vBadge.tone} />
                    <StatusBadge size="sm" label={gps.label} tone={gps.tone} />
                  </div>
                  <p className="font-mono text-[11px] tabular-nums text-[var(--ls-muted)]">
                    {ev.contractorLabel} · {formatDateTime(ev.submitted_at)}
                  </p>
                  <p className="font-mono text-[11px] tabular-nums text-[var(--ls-muted)]">
                    Coordinates: {formatCoordPair(ev.gps_latitude, ev.gps_longitude)} · Source: {gpsSourceLabel(ev.gps_source)}
                    {mapHref ? (
                      <a
                        href={mapHref}
                        target="_blank"
                        rel="noopener noreferrer"
                        className="ml-2 font-sans text-[var(--ls-brand)] underline"
                      >
                        Map
                      </a>
                    ) : null}
                  </p>
                  {ev.completion_notes ? (
                    <p className="text-[11px] text-[var(--ls-ink-secondary)]">{ev.completion_notes}</p>
                  ) : null}
                  {ev.review_reason ? (
                    <p className="text-[11px] text-[var(--ls-ink-secondary)]">
                      Review note: {ev.review_reason}
                    </p>
                  ) : null}
                  {isPending && gps.flagged ? (
                    <p className="text-[11px] font-medium text-amber-800">
                      Location check flagged — inspect the photo carefully before approving.
                    </p>
                  ) : null}
                </div>

                <div className="flex shrink-0 flex-wrap items-center gap-1.5">
                  <button
                    type="button"
                    disabled={previewBusyId === ev.id}
                    onClick={() => void handleTogglePreview(ev)}
                    className="rounded-md border border-[var(--ls-divider)] bg-[var(--ls-surface)] px-3 py-1 text-xs font-medium text-[var(--ls-ink)] hover:bg-[var(--ls-hover)] disabled:opacity-50"
                  >
                    {previewBusyId === ev.id
                      ? 'Loading…'
                      : preview && !preview.expired
                        ? 'Hide'
                        : preview?.expired
                          ? 'Reload photo'
                          : 'View photo'}
                  </button>
                  {isPending ? (
                    <>
                      <button
                        type="button"
                        disabled={actionBusyId === ev.id}
                        onClick={() => void handleDecision(ev, 'APPROVE')}
                        className="rounded-md bg-emerald-700 px-2.5 py-1 text-xs font-medium text-white hover:bg-emerald-800 disabled:opacity-50"
                      >
                        {actionBusyId === ev.id
                          ? 'Saving…'
                          : role === 'BEFORE'
                            ? 'Approve BEFORE'
                            : 'Approve & Resolve'}
                      </button>
                      <button
                        type="button"
                        disabled={actionBusyId === ev.id}
                        onClick={() => {
                          setRejectingId(ev.id)
                          setRejectReason('')
                          setError(null)
                        }}
                        className="rounded-md border border-red-200 bg-white px-2.5 py-1 text-xs font-medium text-red-800 hover:bg-red-50 disabled:opacity-50"
                      >
                        {role === 'BEFORE' ? 'Reject BEFORE' : 'Reject to Rework'}
                      </button>
                    </>
                  ) : null}
                </div>
              </div>

              {rejectingId === ev.id ? (
                <div className="flex flex-wrap items-center gap-2 border-t border-[var(--ls-divider)] pt-2">
                  <input
                    type="text"
                    value={rejectReason}
                    onChange={(e) => setRejectReason(e.target.value)}
                    placeholder={`Reason for rejecting ${role} photo (min 5 chars)...`}
                    className="min-w-48 flex-1 rounded-md border border-[var(--ls-divider)] bg-[var(--ls-surface)] px-2.5 py-1 text-xs text-[var(--ls-ink)] focus:border-[var(--ls-brand)] focus:outline-none"
                  />
                  <button
                    type="button"
                    disabled={actionBusyId === ev.id}
                    onClick={() => void handleDecision(ev, 'REJECT')}
                    className="rounded-md bg-red-700 px-2.5 py-1 text-xs font-medium text-white hover:bg-red-800 disabled:opacity-50"
                  >
                    {actionBusyId === ev.id ? 'Saving…' : 'Confirm reject'}
                  </button>
                  <button
                    type="button"
                    disabled={actionBusyId === ev.id}
                    onClick={() => {
                      setRejectingId(null)
                      setRejectReason('')
                    }}
                    className="rounded-md border border-[var(--ls-divider)] bg-[var(--ls-surface)] px-2.5 py-1 text-xs text-[var(--ls-ink)] hover:bg-[var(--ls-hover)]"
                  >
                    Cancel
                  </button>
                </div>
              ) : null}

              {preview ? (
                <div className="rounded border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-2">
                  {preview.expired ? (
                    <p className="text-[11px] text-[var(--ls-muted)]">
                      Temporary preview link expired — click <strong>Reload photo</strong> to view again.
                    </p>
                  ) : (
                    <img
                      src={preview.url}
                      alt={`${role} photograph: ${ev.original_filename}`}
                      onError={() =>
                        setPreviewUrls((prev) => ({
                          ...prev,
                          [ev.id]: { url: '', expired: true },
                        }))
                      }
                      className="max-h-80 w-auto rounded object-contain"
                    />
                  )}
                </div>
              ) : null}
            </li>
          )
        })}
      </ul>
    </div>
  )
}
