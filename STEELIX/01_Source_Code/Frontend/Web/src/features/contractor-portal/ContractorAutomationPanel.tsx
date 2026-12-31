import React, { useCallback, useEffect, useState } from 'react'
import { StatusBadge, type BadgeTone } from '../../components/ui'
import { useLocale } from '../../i18n/localeContextState'
import {
  fetchActiveFieldContacts,
  type FieldContactRecord,
} from '../department-ai/fieldworkApi'
import {
  createContractorAssignment,
  fetchContractorWorkspace,
  reassignContractor,
  signContractorEvidenceUrl,
  triggerContractorTimeoutSweep,
  verifyCompletionEvidence,
  type ContractorAssignmentItem,
  type ContractorWorkspaceResponse,
} from './contractorApi'

export interface ContractorAutomationPanelProps {
  departmentId?: string
  grievanceRefOrId?: string
  allowCreate?: boolean
  onMutated?: () => void
}

function statusTone(st: string): BadgeTone {
  switch (st) {
    case 'ACCEPTED':
    case 'IN_PROGRESS':
      return 'info'
    case 'COMPLETED':
    case 'APPROVED':
    case 'SENT':
    case 'DELIVERED':
    case 'RECEIVED':
      return 'success'
    case 'PENDING_CONFIRMATION':
    case 'PENDING_REVIEW':
    case 'SKIPPED_SANDBOX_POLICY':
      return 'warning'
    case 'REJECTED':
    case 'EXPIRED':
    case 'FAILED':
    case 'PROVIDER_NOT_CONFIGURED':
      return 'danger'
    default:
      return 'neutral'
  }
}

function isoDateOffset(days: number): string {
  const d = new Date(Date.now() + days * 86400_000)
  return d.toISOString().slice(0, 10)
}

function isoLocalDateTimeOffset(hours: number): string {
  const d = new Date(Date.now() + hours * 3600_000)
  const pad = (n: number) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`
}

export const ContractorAutomationPanel: React.FC<ContractorAutomationPanelProps> = ({
  departmentId,
  grievanceRefOrId,
  allowCreate = true,
  onMutated,
}) => {
  const { formatDateTime } = useLocale()
  const [workspace, setWorkspace] = useState<ContractorWorkspaceResponse | null>(null)
  const [contacts, setContacts] = useState<FieldContactRecord[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [notice, setNotice] = useState<{ kind: 'success' | 'error'; text: string } | null>(null)
  const [busy, setBusy] = useState(false)

  // Assignment form state
  const [targetRef] = useState(grievanceRefOrId || '')
  const [selectedContactId, setSelectedContactId] = useState('')
  const [instructions, setInstructions] = useState('')
  const [visitDate, setVisitDate] = useState(isoDateOffset(1))
  const [startTime, setStartTime] = useState('10:00')
  const [endTime, setEndTime] = useState('13:00')
  const [confirmDeadline, setConfirmDeadline] = useState(isoLocalDateTimeOffset(4))
  const [resolutionDeadline, setResolutionDeadline] = useState(isoLocalDateTimeOffset(48))
  const [latestPortalLink, setLatestPortalLink] = useState<string | null>(null)

  // Reassign state
  const [reassignTarget, setReassignTarget] = useState<ContractorAssignmentItem | null>(null)
  const [reassignContactId, setReassignContactId] = useState('')
  const [reassignReason, setReassignReason] = useState('')

  // Evidence verification reject state
  const [rejectEvidenceId, setRejectEvidenceId] = useState<string | null>(null)
  const [rejectReason, setRejectReason] = useState('')

  const loadWorkspace = useCallback(async () => {
    setLoading(true)
    setError(null)
    try {
      const ws = await fetchContractorWorkspace({ departmentId, grievanceRefOrId })
      if (!ws || typeof ws !== 'object' || !Array.isArray(ws.assignments)) {
        setWorkspace(null)
        return
      }
      setWorkspace(ws)
      if (departmentId) {
        const cs = await fetchActiveFieldContacts(departmentId).catch(() => [])
        const validContacts = Array.isArray(cs) ? cs : []
        setContacts(validContacts)
        if (!selectedContactId && validContacts.length > 0) {
          setSelectedContactId(validContacts[0].id)
        }
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to load contractor automation workspace.')
    } finally {
      setLoading(false)
    }
  }, [departmentId, grievanceRefOrId, selectedContactId])

  useEffect(() => {
    void loadWorkspace()
  }, [loadWorkspace])

  const hasActiveAssignment = (workspace?.assignments ?? []).some((a) =>
    ['PENDING_CONFIRMATION', 'ACCEPTED', 'IN_PROGRESS'].includes(a.assignment_status),
  )

  const handleCreate = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!targetRef.trim() || !selectedContactId || instructions.trim().length < 5) {
      setNotice({
        kind: 'error',
        text: 'Select a contractor and enter work instructions (min 5 chars).',
      })
      return
    }
    setBusy(true)
    setNotice(null)
    try {
      const created = await createContractorAssignment({
        grievance_ref_or_id: targetRef.trim(),
        contractor_contact_id: selectedContactId,
        work_instructions: instructions.trim(),
        visit_date: visitDate,
        visit_window_start: `${startTime}:00`,
        visit_window_end: `${endTime}:00`,
        confirmation_deadline: new Date(confirmDeadline).toISOString(),
        resolution_deadline: new Date(resolutionDeadline).toISOString(),
      })
      setInstructions('')
      setLatestPortalLink(created.confirmation_link_preview)
      setNotice({
        kind: 'success',
        text: `Contractor assigned (${created.tracking_ref}). Notifications logged in delivery history.`,
      })
      await loadWorkspace()
      onMutated?.()
    } catch (err) {
      setNotice({
        kind: 'error',
        text: err instanceof Error ? err.message : 'Unable to create contractor assignment.',
      })
    } finally {
      setBusy(false)
    }
  }

  const handleReassign = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!reassignTarget || !reassignContactId || reassignReason.trim().length < 5) {
      setNotice({ kind: 'error', text: 'Select a replacement contractor and reason (min 5 chars).' })
      return
    }
    setBusy(true)
    setNotice(null)
    try {
      const res = await reassignContractor(reassignTarget.id, {
        new_contractor_contact_id: reassignContactId,
        reason: reassignReason.trim(),
      })
      setReassignTarget(null)
      setReassignReason('')
      setLatestPortalLink(res.confirmation_link_preview)
      setNotice({ kind: 'success', text: 'Assignment reassigned and citizen notified cleanly.' })
      await loadWorkspace()
      onMutated?.()
    } catch (err) {
      setNotice({
        kind: 'error',
        text: err instanceof Error ? err.message : 'Reassignment failed.',
      })
    } finally {
      setBusy(false)
    }
  }

  const handleVerifyEvidence = async (
    evidenceId: string,
    decision: 'APPROVE' | 'REJECT',
  ) => {
    if (decision === 'REJECT' && rejectReason.trim().length < 5) {
      setNotice({ kind: 'error', text: 'Enter mandatory rejection reason (min 5 chars).' })
      return
    }
    setBusy(true)
    setNotice(null)
    try {
      await verifyCompletionEvidence(evidenceId, {
        decision,
        reason: decision === 'REJECT' ? rejectReason.trim() : 'Approved after reviewing proof.',
        target_terminal_status: 'RESOLVED',
      })
      setRejectEvidenceId(null)
      setRejectReason('')
      setNotice({
        kind: 'success',
        text:
          decision === 'APPROVE'
            ? 'Completion evidence approved — grievance moved to RESOLVED & citizen notified.'
            : 'Evidence rejected and returned to contractor for rework.',
      })
      await loadWorkspace()
      onMutated?.()
    } catch (err) {
      setNotice({
        kind: 'error',
        text: err instanceof Error ? err.message : 'Verification update failed.',
      })
    } finally {
      setBusy(false)
    }
  }

  const handleOpenEvidencePhoto = async (evidenceId: string) => {
    try {
      const { signed_url } = await signContractorEvidenceUrl(evidenceId)
      window.open(signed_url, '_blank', 'noopener,noreferrer')
    } catch (err) {
      setNotice({
        kind: 'error',
        text: err instanceof Error ? err.message : 'Unable to generate signed preview URL.',
      })
    }
  }

  const handleSweepTimeouts = async () => {
    setBusy(true)
    setNotice(null)
    try {
      const res = await triggerContractorTimeoutSweep(departmentId)
      setNotice({
        kind: 'success',
        text: `Deadline sweep: ${res.scanned_count} checked, ${res.calls_attempted} voice call attempts (${res.calls_sent} sent, ${res.calls_unconfigured} unconfigured), ${res.expired_count} expired.`,
      })
      await loadWorkspace()
    } catch (err) {
      setNotice({
        kind: 'error',
        text: err instanceof Error ? err.message : 'Timeout sweep failed.',
      })
    } finally {
      setBusy(false)
    }
  }

  return (
    <section
      aria-label="Contractor Assignment & Multi-Channel Automation"
      className="space-y-4 rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface)] p-5 shadow-xs"
    >
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="text-sm font-semibold text-[var(--ls-ink)]">
            Contractor Assignment &amp; Multi-Channel Automation
          </h2>
        </div>
        <button
          type="button"
          disabled={busy}
          onClick={() => void handleSweepTimeouts()}
          className="rounded border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-3 py-1.5 text-xs font-medium text-[var(--ls-ink)] hover:bg-[var(--ls-surface-subtle)] disabled:opacity-50"
        >
          Run Confirmation &amp; Voice Fallback Check
        </button>
      </div>

      {/* Honest Runtime Channel Readiness */}
      {workspace ? (
        <div className="grid grid-cols-1 gap-2 sm:grid-cols-3 text-xs">
          {[workspace.readiness.email, workspace.readiness.whatsapp, workspace.readiness.voice_call].map(
            (ch) => (
              <div
                key={ch.channel}
                className={`rounded border p-2.5 ${
                  ch.configured
                    ? 'border-[var(--ls-state-success-border)] bg-[var(--ls-state-success-bg)] text-[var(--ls-state-success-fg)]'
                    : 'border-[var(--ls-state-warning-border)] bg-[var(--ls-state-warning-bg)] text-[var(--ls-state-warning-fg)]'
                }`}
              >
                <div className="flex flex-wrap items-center justify-between gap-2 min-w-0">
                  <span className="font-semibold">{ch.channel}</span>
                  <StatusBadge
                    label={ch.configured ? 'Configured' : 'Unconfigured'}
                    tone={ch.configured ? 'success' : 'warning'}
                  />
                </div>
              </div>
            ),
          )}
        </div>
      ) : null}

      {/* Summary KPIs (Dashboard overview) */}
      {workspace && !grievanceRefOrId ? (
        <div className="grid grid-cols-2 gap-2.5 sm:grid-cols-3 lg:grid-cols-6 text-xs">
          {[
            { label: 'Active Assignments', val: workspace.summary.total_active },
            { label: 'Pending Confirm', val: workspace.summary.pending_confirmation },
            { label: 'In Progress', val: workspace.summary.in_progress },
            { label: 'Evidence Review', val: workspace.summary.awaiting_evidence_verification },
            { label: 'Overdue Confirms', val: workspace.summary.overdue_confirmations },
            { label: 'Failed Alerts', val: workspace.summary.failed_notifications },
          ].map((k) => (
            <div key={k.label} className="rounded border border-[var(--ls-border)] bg-[var(--ls-surface-subtle)] p-2.5">
              <span className="block text-[11px] text-[var(--ls-muted)]">{k.label}</span>
              <span className="font-mono text-lg font-semibold text-[var(--ls-heading)]">{k.val}</span>
            </div>
          ))}
        </div>
      ) : null}

      {notice ? (
        <p
          role={notice.kind === 'error' ? 'alert' : 'status'}
          className={`rounded border px-3 py-2 text-xs ${
            notice.kind === 'error'
              ? 'border-[var(--ls-state-danger-border)] bg-[var(--ls-state-danger-bg)] text-[var(--ls-state-danger-fg)]'
              : 'border-[var(--ls-state-success-border)] bg-[var(--ls-state-success-bg)] text-[var(--ls-state-success-fg)]'
          }`}
        >
          {notice.text}
        </p>
      ) : null}

      {latestPortalLink ? (
        <div className="rounded border border-[var(--ls-state-info-border)] bg-[var(--ls-state-info-bg)] p-3 text-xs text-[var(--ls-state-info-fg)]">
          <p className="font-semibold">Secure Contractor Confirmation &amp; Upload Link:</p>
          <a
            href={latestPortalLink}
            target="_blank"
            rel="noreferrer"
            className="mt-1 block break-all font-mono text-[11px] text-[var(--ls-brand)] underline"
          >
            {latestPortalLink}
          </a>
        </div>
      ) : null}

      {/* Create Assignment Form (when scoped to a grievance without an active contractor assignment) */}
      {allowCreate && grievanceRefOrId && !hasActiveAssignment ? (
        <form
          onSubmit={(e) => void handleCreate(e)}
          className="grid grid-cols-1 gap-3 rounded border border-[var(--ls-border)] bg-[var(--ls-surface-subtle)] p-3.5 text-xs sm:grid-cols-2 lg:grid-cols-3"
        >
          <div>
            <label className="block font-medium text-[var(--ls-ink)]" htmlFor="g3-con-sel">
              Available Contractor / Field Contact
            </label>
            <select
              id="g3-con-sel"
              value={selectedContactId}
              onChange={(e) => setSelectedContactId(e.target.value)}
              className="mt-1 w-full rounded border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-2.5 py-1.5 text-xs"
            >
              <option value="">Select active contractor...</option>
              {contacts.map((c) => (
                <option key={c.id} value={c.id}>
                  {c.full_name || c.email} ({c.field_team || 'Field Team'})
                </option>
              ))}
            </select>
          </div>

          <div>
            <label className="block font-medium text-[var(--ls-ink)]" htmlFor="g3-vdate">
              Visit Date
            </label>
            <input
              id="g3-vdate"
              type="date"
              required
              value={visitDate}
              onChange={(e) => setVisitDate(e.target.value)}
              className="mt-1 w-full rounded border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-2.5 py-1.5 text-xs"
            />
          </div>

          <div className="grid grid-cols-2 gap-1.5">
            <div>
              <label className="block font-medium text-[var(--ls-ink)]" htmlFor="g3-ws">
                Window Start
              </label>
              <input
                id="g3-ws"
                type="time"
                required
                value={startTime}
                onChange={(e) => setStartTime(e.target.value)}
                className="mt-1 w-full rounded border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-2 py-1.5 text-xs"
              />
            </div>
            <div>
              <label className="block font-medium text-[var(--ls-ink)]" htmlFor="g3-we">
                Window End
              </label>
              <input
                id="g3-we"
                type="time"
                required
                value={endTime}
                onChange={(e) => setEndTime(e.target.value)}
                className="mt-1 w-full rounded border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-2 py-1.5 text-xs"
              />
            </div>
          </div>

          <div>
            <label className="block font-medium text-[var(--ls-ink)]" htmlFor="g3-conf-dl">
              Confirmation Deadline
            </label>
            <input
              id="g3-conf-dl"
              type="datetime-local"
              required
              value={confirmDeadline}
              onChange={(e) => setConfirmDeadline(e.target.value)}
              className="mt-1 w-full rounded border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-2.5 py-1.5 text-xs"
            />
          </div>

          <div>
            <label className="block font-medium text-[var(--ls-ink)]" htmlFor="g3-res-dl">
              Resolution Deadline
            </label>
            <input
              id="g3-res-dl"
              type="datetime-local"
              required
              value={resolutionDeadline}
              onChange={(e) => setResolutionDeadline(e.target.value)}
              className="mt-1 w-full rounded border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-2.5 py-1.5 text-xs"
            />
          </div>

          <div className="sm:col-span-2 lg:col-span-3">
            <label className="block font-medium text-[var(--ls-ink)]" htmlFor="g3-inst">
              Work Instructions
            </label>
            <textarea
              id="g3-inst"
              rows={2}
              value={instructions}
              onChange={(e) => setInstructions(e.target.value)}
              placeholder="Inspect pipeline blockage, clear chamber, and upload before/after photographs..."
              className="mt-1 w-full rounded border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] p-2 text-xs"
            />
          </div>

          <div className="sm:col-span-2 lg:col-span-3 flex justify-end">
            <button
              type="submit"
              disabled={busy || contacts.length === 0}
              className="rounded bg-[var(--ls-brand)] px-4 py-1.5 text-xs font-medium text-[var(--ls-on-brand)] hover:bg-[var(--ls-brand-hover)] disabled:opacity-50"
            >
              {busy ? 'Assigning & Dispatching...' : 'Assign Contractor & Dispatch Notifications'}
            </button>
          </div>
        </form>
      ) : null}

      {loading ? (
        <div className="h-20 animate-pulse rounded bg-[var(--ls-surface-subtle)]" />
      ) : error ? (
        <div role="alert" className="rounded border border-[var(--ls-state-danger-border)] bg-[var(--ls-state-danger-bg)] p-3 text-xs text-[var(--ls-state-danger-fg)]">
          {error}
        </div>
      ) : workspace && workspace.assignments.length === 0 ? (
        <p className="rounded border border-dashed border-[var(--ls-border)] p-4 text-center text-xs text-[var(--ls-muted)]">
          No contractor assignments created yet.
        </p>
      ) : workspace ? (
        <div className="space-y-3">
          {workspace.assignments.map((a) => (
            <div key={a.id} className="space-y-3 rounded border border-[var(--ls-border)] p-3.5 text-xs">
              <div className="flex flex-wrap items-start justify-between gap-2">
                <div>
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="font-mono font-semibold text-[var(--ls-brand)]">{a.tracking_ref}</span>
                    <StatusBadge label={a.assignment_status} tone={statusTone(a.assignment_status)} />
                    {a.phone_fallback_attempts > 0 ? (
                      <StatusBadge
                        label={`Phone Fallback ${a.phone_fallback_attempts}/${a.phone_fallback_max_attempts} (${a.phone_fallback_last_status ?? 'LOGGED'})`}
                        tone={a.phone_fallback_last_status === 'SENT' ? 'info' : 'warning'}
                      />
                    ) : null}
                  </div>
                  <p className="mt-1 font-medium text-[var(--ls-heading)]">
                    Contractor: {a.contractor_name || 'Unlabeled'} ({a.contractor_email_masked || 'No email'} ·{' '}
                    {a.contractor_phone_masked || 'No phone'})
                  </p>
                  <p className="text-[11px] text-[var(--ls-ink-secondary)]">
                    Visit: {a.visit_date} ({a.visit_window_start.slice(0, 5)}–{a.visit_window_end.slice(0, 5)}) · Confirm By:{' '}
                    {formatDateTime(a.confirmation_deadline)} · Resolve By: {formatDateTime(a.resolution_deadline)}
                  </p>
                  <p className="mt-1 text-[var(--ls-ink-secondary)]">{a.work_instructions}</p>
                </div>

                {['PENDING_CONFIRMATION', 'REJECTED', 'EXPIRED', 'ACCEPTED', 'IN_PROGRESS'].includes(
                  a.assignment_status,
                ) ? (
                  <button
                    type="button"
                    onClick={() => {
                      setReassignTarget(a)
                      setReassignReason('')
                      setReassignContactId('')
                    }}
                    className="rounded border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-2.5 py-1 text-[11px] font-medium text-[var(--ls-ink)] hover:bg-[var(--ls-surface-subtle)]"
                  >
                    Reassign
                  </button>
                ) : null}
              </div>

              {/* Evidence & Officer Verification */}
              {a.evidence.length > 0 ? (
                <div className="space-y-2 rounded border border-[var(--ls-border)] bg-[var(--ls-surface-subtle)] p-2.5">
                  <p className="font-semibold text-[var(--ls-ink)]">
                    Completion Evidence ({a.evidence.length})
                  </p>
                  {a.evidence.map((ev) => (
                    <div
                      key={ev.id}
                      className="flex flex-wrap items-center justify-between gap-2 rounded border border-[var(--ls-border)] bg-[var(--ls-surface)] p-2"
                    >
                      <div className="min-w-0">
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="rounded border border-[var(--ls-border)] bg-[var(--ls-surface-subtle)] px-1.5 py-0.5 font-mono text-[10px] font-semibold text-[var(--ls-ink-secondary)]">
                            {ev.evidence_role || 'AFTER'}
                          </span>
                          <span className="font-medium text-[var(--ls-heading)]">{ev.original_filename}</span>
                          <StatusBadge
                            label={ev.verification_status}
                            tone={statusTone(ev.verification_status)}
                          />
                        </div>
                        <p className="text-[11px] text-[var(--ls-muted)]">
                          Submitted {formatDateTime(ev.submitted_at)} ·{' '}
                          {ev.gps_verification_status
                            ? `${ev.gps_verification_status}${typeof ev.gps_distance_meters === 'number' ? ` (${Math.round(ev.gps_distance_meters)}m / 150m)` : ''}`
                            : ev.gps_latitude !== null && ev.gps_longitude !== null
                              ? `GPS: ${ev.gps_latitude}, ${ev.gps_longitude} (${ev.gps_source})`
                              : 'GPS metadata unavailable'}
                        </p>
                        {ev.review_reason ? (
                          <p className="text-[11px] text-[var(--ls-ink-secondary)]">Review note: {ev.review_reason}</p>
                        ) : null}
                      </div>

                      <div className="flex flex-wrap items-center gap-1.5">
                        <button
                          type="button"
                          onClick={() => void handleOpenEvidencePhoto(ev.id)}
                          className="rounded border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-2.5 py-1 text-[11px] font-medium"
                        >
                          View Photo
                        </button>
                        {ev.verification_status === 'PENDING_REVIEW' ? (
                          <>
                            <button
                              type="button"
                              disabled={busy}
                              onClick={() => void handleVerifyEvidence(ev.id, 'APPROVE')}
                              className="rounded bg-[var(--ls-green-700)] px-2.5 py-1 text-[11px] font-medium text-white hover:opacity-90"
                            >
                              {(ev.evidence_role || 'AFTER') === 'BEFORE'
                                ? 'Approve BEFORE'
                                : 'Approve & Resolve'}
                            </button>
                            <button
                              type="button"
                              disabled={busy}
                              onClick={() => {
                                setRejectEvidenceId(ev.id)
                                setRejectReason('')
                              }}
                              className="rounded border border-[var(--ls-state-danger-border)] bg-[var(--ls-state-danger-bg)] px-2.5 py-1 text-[11px] font-medium text-[var(--ls-state-danger-fg)]"
                            >
                              Reject to Rework
                            </button>
                          </>
                        ) : null}
                      </div>
                    </div>
                  ))}
                </div>
              ) : null}

              {/* Communication & Citizen Notification Delivery History */}
              {a.communications.length > 0 ? (
                <details>
                  <summary className="cursor-pointer font-medium text-[var(--ls-ink-secondary)]">
                    Communication &amp; Citizen Notification Log ({a.communications.length})
                  </summary>
                  <ul className="mt-1.5 space-y-1 text-[11px]">
                    {a.communications.map((c) => (
                      <li
                        key={c.id}
                        className="flex flex-wrap items-center justify-between gap-2 rounded bg-[var(--ls-surface-subtle)] px-2.5 py-1.5"
                      >
                        <span>
                          <span className="font-semibold">{c.audience}</span> · {c.channel} ({c.event_stage}) →{' '}
                          <span className="font-mono">{c.recipient_masked}</span>
                          {c.error_detail ? ` · ${c.error_detail}` : ''}
                        </span>
                        <div className="flex items-center gap-1.5">
                          <StatusBadge label={c.delivery_status} tone={statusTone(c.delivery_status)} />
                          <span className="font-mono text-[10px] text-[var(--ls-muted)]">
                            {formatDateTime(c.attempted_at)}
                          </span>
                        </div>
                      </li>
                    ))}
                  </ul>
                </details>
              ) : null}
            </div>
          ))}
        </div>
      ) : null}

      {reassignTarget ? (
        <form
          onSubmit={(e) => void handleReassign(e)}
          className="space-y-2 rounded border border-[var(--ls-state-warning-border)] bg-[var(--ls-state-warning-bg)] p-3 text-xs"
        >
          <p className="font-semibold text-[var(--ls-state-warning-fg)]">Reassign {reassignTarget.tracking_ref}</p>
          <select
            value={reassignContactId}
            onChange={(e) => setReassignContactId(e.target.value)}
            className="w-full rounded border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-2.5 py-1.5 text-xs"
          >
            <option value="">Select replacement contractor...</option>
            {contacts
              .filter((c) => c.id !== reassignTarget.contractor_contact_id)
              .map((c) => (
                <option key={c.id} value={c.id}>
                  {c.full_name || c.email} ({c.field_team || 'Field'})
                </option>
              ))}
          </select>
          <textarea
            rows={2}
            value={reassignReason}
            onChange={(e) => setReassignReason(e.target.value)}
            placeholder="Mandatory reason for reassignment (min 5 chars)..."
            className="w-full rounded border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] p-2 text-xs"
          />
          <div className="flex gap-2">
            <button
              type="submit"
              disabled={busy}
              className="rounded bg-[var(--ls-heading)] px-3 py-1.5 text-xs font-medium text-[var(--ls-on-brand)]"
            >
              Confirm Reassignment
            </button>
            <button
              type="button"
              onClick={() => setReassignTarget(null)}
              className="rounded border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-2.5 py-1.5 text-xs"
            >
              Cancel
            </button>
          </div>
        </form>
      ) : null}

      {rejectEvidenceId ? (
        <div className="space-y-2 rounded border border-[var(--ls-state-danger-border)] bg-[var(--ls-state-danger-bg)] p-3 text-xs">
          <p className="font-semibold text-[var(--ls-state-danger-fg)]">Reject Completion Evidence (Return for Rework)</p>
          <textarea
            rows={2}
            value={rejectReason}
            onChange={(e) => setRejectReason(e.target.value)}
            placeholder="Specify missing proof or corrective work required (min 5 chars)..."
            className="w-full rounded border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] p-2 text-xs"
          />
          <div className="flex gap-2">
            <button
              type="button"
              disabled={busy}
              onClick={() => void handleVerifyEvidence(rejectEvidenceId, 'REJECT')}
              className="rounded bg-[var(--ls-red-700)] px-3 py-1.5 text-xs font-medium text-white"
            >
              Confirm Rejection
            </button>
            <button
              type="button"
              onClick={() => setRejectEvidenceId(null)}
              className="rounded border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-2.5 py-1.5 text-xs"
            >
              Cancel
            </button>
          </div>
        </div>
      ) : null}
    </section>
  )
}
