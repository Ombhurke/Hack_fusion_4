import React, { useEffect, useRef, useState } from 'react'
import { fetchCategoryCatalog } from '../../services/loksunoApi'
import type { CategoryMasterItem } from '../../types/citizen'
import { commitStatusTransition, fetchAllowedTransitions } from '../status-transitions/api'
import {
  escalateGrievanceManually,
  forwardGrievanceDepartment,
  rejectInvalidGrievance,
} from './group2Api'
import { IconDots, IconMessageSquare } from './officerQueueVisuals'

function extractHttpStatus(err: unknown): number {
  if (err && typeof err === 'object' && 'status' in err) {
    return Number((err as { status: unknown }).status) || 0
  }
  return 0
}

export interface OfficerReviewDecisionBarProps {
  grievanceRefOrId: string
  canonicalStatus: string
  departmentId: string | null
  caseVersion?: number
  variant?: 'card' | 'footer'
  onDecisionCommitted?: () => void
  onConflictRefreshed?: () => void
}

type ActiveDecisionDrawer =
  | null
  | 'accept'
  | 'request_info'
  | 'reject'
  | 'forward'
  | 'escalate'

export const OfficerReviewDecisionBar: React.FC<OfficerReviewDecisionBarProps> = ({
  grievanceRefOrId,
  canonicalStatus,
  departmentId,
  caseVersion,
  variant = 'card',
  onDecisionCommitted,
  onConflictRefreshed,
}) => {
  const [drawer, setDrawer] = useState<ActiveDecisionDrawer>(null)
  const [moreOpen, setMoreOpen] = useState(false)
  const [reason, setReason] = useState('')
  const [categories, setCategories] = useState<CategoryMasterItem[]>([])
  const [targetDeptId, setTargetDeptId] = useState('')
  const [targetCategoryId, setTargetCategoryId] = useState('')
  const [escTier, setEscTier] = useState<'L1_WARNING' | 'L2_OVERDUE' | 'L2_CRITICAL_ACK'>(
    'L2_OVERDUE',
  )
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState<{ kind: 'error' | 'success'; text: string } | null>(null)
  const [syncedVersion, setSyncedVersion] = useState<number | null>(null)
  const moreMenuRef = useRef<HTMLDivElement | null>(null)
  const activeRefRef = useRef(grievanceRefOrId)

  useEffect(() => {
    activeRefRef.current = grievanceRefOrId
    setSyncedVersion(null)
    setDrawer(null)
    setReason('')
    setMessage(null)
  }, [grievanceRefOrId])

  const effectiveVersion =
    syncedVersion !== null && caseVersion !== undefined
      ? Math.max(caseVersion, syncedVersion)
      : (syncedVersion ?? caseVersion)

  useEffect(() => {
    if (!moreOpen) return
    const handleOutside = (e: MouseEvent) => {
      if (moreMenuRef.current && !moreMenuRef.current.contains(e.target as Node)) {
        setMoreOpen(false)
      }
    }
    const handleEsc = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setMoreOpen(false)
    }
    document.addEventListener('mousedown', handleOutside)
    document.addEventListener('keydown', handleEsc)
    return () => {
      document.removeEventListener('mousedown', handleOutside)
      document.removeEventListener('keydown', handleEsc)
    }
  }, [moreOpen])

  const isTerminal = canonicalStatus === 'RESOLVED' || canonicalStatus === 'CLOSED'
  const isAlreadyAccepted = canonicalStatus === 'ASSIGNED' || canonicalStatus === 'IN_PROGRESS'
  const canAccept =
    canonicalStatus === 'SUBMITTED' ||
    canonicalStatus === 'TRIAGE_PENDING' ||
    canonicalStatus === 'NEEDS_CLARIFICATION'

  useEffect(() => {
    if (drawer !== 'forward' || categories.length > 0) return
    void fetchCategoryCatalog()
      .then((res: CategoryMasterItem[]) => {
        setCategories(res)
      })
      .catch(() => {})
  }, [categories.length, drawer])

  const uniqueDepts = React.useMemo(() => {
    const map = new Map<string, string>()
    for (const c of categories) {
      if (c.responsible_department_id !== departmentId && !map.has(c.responsible_department_id)) {
        map.set(c.responsible_department_id, c.responsible_department_name)
      }
    }
    return Array.from(map.entries()).map(([id, name]) => ({ id, name }))
  }, [categories, departmentId])

  const deptCategories = React.useMemo(
    () => categories.filter((c) => c.responsible_department_id === targetDeptId),
    [categories, targetDeptId],
  )

  const resetDrawer = () => {
    setDrawer(null)
    setReason('')
  }

  const toggleDrawer = (next: Exclude<ActiveDecisionDrawer, null>) => {
    const willOpen = drawer !== next
    setDrawer(willOpen ? next : null)
    setMessage(null)
    if (willOpen && next !== 'escalate') {
      const refAtClick = grievanceRefOrId
      void fetchAllowedTransitions(refAtClick)
        .then((latest) => {
          if (activeRefRef.current !== refAtClick) return
          if (Number.isFinite(latest.version) && latest.version >= 1) {
            setSyncedVersion((prev) =>
              prev === null ? latest.version : Math.max(prev, latest.version),
            )
          }
        })
        .catch(() => undefined)
    }
  }

  const refreshAfterConflict = async (err: unknown, fallbackText: string) => {
    if (extractHttpStatus(err) === 409) {
      const refAtClick = grievanceRefOrId
      try {
        const latest = await fetchAllowedTransitions(refAtClick)
        if (activeRefRef.current === refAtClick && Number.isFinite(latest.version)) {
          setSyncedVersion((prev) =>
            prev === null ? latest.version : Math.max(prev, latest.version),
          )
        }
        onConflictRefreshed?.()
        setMessage({
          kind: 'error',
          text: `Case updated concurrently (now ${latest.current_label}, v${latest.version}). Latest version loaded — review and confirm again.`,
        })
        return
      } catch {
        onConflictRefreshed?.()
      }
    }
    setMessage({
      kind: 'error',
      text: err instanceof Error ? err.message : fallbackText,
    })
  }

  const handleAccept = async () => {
    setBusy(true)
    setMessage(null)
    const refAtClick = grievanceRefOrId
    const safeNote = reason.trim() || 'Accepted for processing by officer review.'
    const targetStatus = canonicalStatus === 'ASSIGNED' ? 'IN_PROGRESS' : 'ASSIGNED'
    try {
      await commitStatusTransition(refAtClick, {
        to_status: targetStatus,
        reason_code: 'OFFICER_ACCEPTED_FOR_PROCESSING',
        safe_note: safeNote,
        expected_version: effectiveVersion,
      })
      resetDrawer()
      setMessage({ kind: 'success', text: `Grievance accepted and moved to ${targetStatus}.` })
      onDecisionCommitted?.()
    } catch (err) {
      if (extractHttpStatus(err) === 409) {
        try {
          const latest = await fetchAllowedTransitions(refAtClick)
          if (activeRefRef.current !== refAtClick) return
          if (Number.isFinite(latest.version)) {
            setSyncedVersion((prev) =>
              prev === null ? latest.version : Math.max(prev, latest.version),
            )
          }
          // Safe single retry when only the automatic background v4 triage step moved
          // SUBMITTED -> TRIAGE_PENDING ("Under review" -> "Under review") while waiting
          // for officer approval. Any other concurrent change stops and asks for review.
          const isBenignV4TriageBump =
            targetStatus === 'ASSIGNED' &&
            (canonicalStatus === 'SUBMITTED' || canonicalStatus === 'TRIAGE_PENDING') &&
            (latest.current_status === 'SUBMITTED' || latest.current_status === 'TRIAGE_PENDING') &&
            latest.allowed_transitions.some((o) => o.to_status === 'ASSIGNED')
          if (isBenignV4TriageBump) {
            await commitStatusTransition(refAtClick, {
              to_status: 'ASSIGNED',
              reason_code: 'OFFICER_ACCEPTED_FOR_PROCESSING',
              safe_note: safeNote,
              expected_version: latest.version,
            })
            resetDrawer()
            setMessage({
              kind: 'success',
              text: 'Grievance accepted and moved to ASSIGNED.',
            })
            onDecisionCommitted?.()
            return
          }
          onConflictRefreshed?.()
          setMessage({
            kind: 'error',
            text: `Case updated concurrently (now ${latest.current_label}, v${latest.version}). Latest version loaded — review and confirm again.`,
          })
          return
        } catch (retryErr) {
          await refreshAfterConflict(retryErr, 'Unable to accept grievance.')
          return
        }
      }
      setMessage({
        kind: 'error',
        text: err instanceof Error ? err.message : 'Unable to accept grievance.',
      })
    } finally {
      setBusy(false)
    }
  }

  const handleRequestInfo = async () => {
    if (reason.trim().length < 5) {
      setMessage({ kind: 'error', text: 'Specify what clarification/info is required (min 5 chars).' })
      return
    }
    setBusy(true)
    setMessage(null)
    try {
      await commitStatusTransition(grievanceRefOrId, {
        to_status: 'NEEDS_CLARIFICATION',
        reason_code: 'ADDITIONAL_INFO_REQUIRED',
        safe_note: reason.trim(),
        expected_version: effectiveVersion,
      })
      resetDrawer()
      setMessage({ kind: 'success', text: 'Marked as requiring additional information.' })
      onDecisionCommitted?.()
    } catch (err) {
      await refreshAfterConflict(err, 'Unable to request additional information.')
    } finally {
      setBusy(false)
    }
  }

  const handleReject = async () => {
    if (reason.trim().length < 10) {
      setMessage({ kind: 'error', text: 'Mandatory rejection reason must be at least 10 characters.' })
      return
    }
    setBusy(true)
    setMessage(null)
    try {
      await rejectInvalidGrievance(grievanceRefOrId, {
        reason: reason.trim(),
        expected_version: effectiveVersion,
      })
      resetDrawer()
      setMessage({ kind: 'success', text: 'Invalid grievance rejected and archived with audit trail.' })
      onDecisionCommitted?.()
    } catch (err) {
      await refreshAfterConflict(err, 'Unable to reject grievance.')
    } finally {
      setBusy(false)
    }
  }

  const handleForward = async () => {
    if (!targetDeptId || reason.trim().length < 5) {
      setMessage({
        kind: 'error',
        text: 'Select a target department and provide a forwarding reason (min 5 chars).',
      })
      return
    }
    setBusy(true)
    setMessage(null)
    try {
      const res = await forwardGrievanceDepartment(grievanceRefOrId, {
        target_department_id: targetDeptId,
        target_category_id: targetCategoryId || undefined,
        reason: reason.trim(),
        expected_version: effectiveVersion,
      })
      resetDrawer()
      setMessage({
        kind: 'success',
        text: `Forwarded to ${res.department_name || 'target department'} cleanly.`,
      })
      onDecisionCommitted?.()
    } catch (err) {
      await refreshAfterConflict(err, 'Unable to forward grievance.')
    } finally {
      setBusy(false)
    }
  }

  const handleEscalate = async () => {
    if (reason.trim().length < 5) {
      setMessage({ kind: 'error', text: 'Escalation reason (min 5 chars) is required.' })
      return
    }
    setBusy(true)
    setMessage(null)
    try {
      await escalateGrievanceManually(grievanceRefOrId, {
        tier: escTier,
        reason: reason.trim(),
      })
      resetDrawer()
      setMessage({ kind: 'success', text: `Escalated grievance (${escTier}) with audit trail.` })
      onDecisionCommitted?.()
    } catch (err) {
      setMessage({
        kind: 'error',
        text: err instanceof Error ? err.message : 'Unable to escalate grievance.',
      })
    } finally {
      setBusy(false)
    }
  }

  const drawerContent = drawer ? (
    <div className="space-y-2.5 rounded-lg border border-[var(--ls-divider)] bg-[var(--ls-canvas)] p-3.5 text-xs">
      <div className="flex items-center justify-between gap-2">
        <span className="text-xs font-semibold text-[var(--ls-ink)]">
          {drawer === 'accept'
            ? (canonicalStatus === 'ASSIGNED' ? 'Start processing' : 'Accept for processing')
            : drawer === 'request_info'
              ? 'Request information from citizen'
              : drawer === 'forward'
                ? 'Send to another department'
                : drawer === 'escalate'
                  ? 'Escalate grievance'
                  : 'Reject invalid grievance'}
        </span>
        <button
          type="button"
          onClick={resetDrawer}
          className="text-xs font-medium text-[var(--ls-muted)] hover:text-[var(--ls-ink)]"
        >
          Close
        </button>
      </div>

      {drawer === 'forward' ? (
        <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
          <div>
            <label className="block font-medium text-[var(--ls-ink)]" htmlFor="forward-dept-sel">
              Target Department
            </label>
            <select
              id="forward-dept-sel"
              value={targetDeptId}
              onChange={(e) => {
                setTargetDeptId(e.target.value)
                setTargetCategoryId('')
              }}
              className="mt-1 w-full rounded-md border border-[var(--ls-divider)] bg-[var(--ls-surface)] px-2.5 py-1.5 text-xs text-[var(--ls-ink)]"
            >
              <option value="">Select department...</option>
              {uniqueDepts.map((d) => (
                <option key={d.id} value={d.id}>
                  {d.name}
                </option>
              ))}
            </select>
          </div>
          <div>
            <label className="block font-medium text-[var(--ls-ink)]" htmlFor="forward-cat-sel">
              Category (optional)
            </label>
            <select
              id="forward-cat-sel"
              value={targetCategoryId}
              onChange={(e) => setTargetCategoryId(e.target.value)}
              className="mt-1 w-full rounded-md border border-[var(--ls-divider)] bg-[var(--ls-surface)] px-2.5 py-1.5 text-xs text-[var(--ls-ink)]"
            >
              <option value="">Department default category</option>
              {deptCategories.map((c) => (
                <option key={c.category_id} value={c.category_id}>
                  {c.category_name} — {c.subcategory}
                </option>
              ))}
            </select>
          </div>
        </div>
      ) : null}

      {drawer === 'escalate' ? (
        <div>
          <label className="block font-medium text-[var(--ls-ink)]" htmlFor="manual-esc-tier">
            Escalation Tier
          </label>
          <select
            id="manual-esc-tier"
            value={escTier}
            onChange={(e) =>
              setEscTier(e.target.value as 'L1_WARNING' | 'L2_OVERDUE' | 'L2_CRITICAL_ACK')
            }
            className="mt-1 w-full rounded-md border border-[var(--ls-divider)] bg-[var(--ls-surface)] px-2.5 py-1.5 text-xs text-[var(--ls-ink)]"
          >
            <option value="L1_WARNING">L1 Warning Escalation</option>
            <option value="L2_OVERDUE">L2 Overdue / Urgent Escalation</option>
            <option value="L2_CRITICAL_ACK">L2 Critical Public Safety Escalation</option>
          </select>
        </div>
      ) : null}

      <div>
        <label className="block font-medium text-[var(--ls-ink)]" htmlFor="decision-reason-box">
          {drawer === 'accept'
            ? 'Note (optional)'
            : drawer === 'reject'
              ? 'Reason for rejecting (10 characters or more)'
              : 'Reason (5 characters or more)'}
        </label>
        <textarea
          id="decision-reason-box"
          rows={2}
          value={reason}
          onChange={(e) => setReason(e.target.value)}
          placeholder="The citizen may see this"
          className="mt-1 w-full rounded-md border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-2 text-xs text-[var(--ls-ink)]"
        />
      </div>

      <div className="flex flex-wrap gap-2">
        <button
          type="button"
          disabled={busy}
          onClick={() => {
            if (drawer === 'accept') void handleAccept()
            else if (drawer === 'request_info') void handleRequestInfo()
            else if (drawer === 'reject') void handleReject()
            else if (drawer === 'forward') void handleForward()
            else if (drawer === 'escalate') void handleEscalate()
          }}
          className={`rounded-md px-3.5 py-1.5 text-xs font-semibold disabled:opacity-50 ${
            drawer === 'reject'
              ? 'bg-[var(--ls-red-700)] text-white hover:opacity-90'
              : 'bg-[var(--ls-brand)] text-[var(--ls-on-brand)] hover:bg-[var(--ls-brand-hover)]'
          }`}
        >
          {busy ? 'Processing...' : 'Confirm'}
        </button>
        <button
          type="button"
          disabled={busy}
          onClick={resetDrawer}
          className="rounded-md border border-[var(--ls-divider)] bg-[var(--ls-surface)] px-3 py-1.5 text-xs font-medium text-[var(--ls-ink-secondary)] hover:bg-[var(--ls-hover)]"
        >
          Cancel
        </button>
      </div>
    </div>
  ) : null

  if (variant === 'footer') {
    return (
      <section
        aria-label="Officer Decision Controls"
        className="sticky bottom-0 z-20 rounded-b-xl border-t border-[var(--ls-divider)] bg-[var(--ls-surface)]/95 px-5 py-3.5 backdrop-blur-sm sm:px-6"
      >
        {(message || drawerContent) ? (
          <div className="mb-3 space-y-2">
            {message ? (
              <p
                role={message.kind === 'error' ? 'alert' : 'status'}
                className={`rounded-lg border px-3 py-2 text-xs ${
                  message.kind === 'error'
                    ? 'border-[var(--ls-state-danger-border)] bg-[var(--ls-state-danger-bg)] text-[var(--ls-state-danger-fg)]'
                    : 'border-[var(--ls-state-success-border)] bg-[var(--ls-state-success-bg)] text-[var(--ls-state-success-fg)]'
                }`}
              >
                {message.text}
              </p>
            ) : null}
            {drawerContent}
          </div>
        ) : null}

        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="min-w-0">
            <h3 className="text-sm font-semibold text-[var(--ls-ink)]">Officer decision</h3>
            <p className="text-xs text-[var(--ls-muted)]">Saved to audit history.</p>
          </div>

          {!isTerminal ? (
            <div className="flex flex-wrap items-center gap-2">
              <div ref={moreMenuRef} className="relative">
                <button
                  type="button"
                  aria-haspopup="menu"
                  aria-expanded={moreOpen}
                  onClick={() => setMoreOpen((v) => !v)}
                  className="inline-flex min-h-10 items-center gap-1.5 rounded-lg border border-[var(--ls-divider)] bg-[var(--ls-surface)] px-3.5 py-2 text-sm font-medium text-[var(--ls-ink)] transition-colors hover:bg-[var(--ls-hover)]"
                >
                  <IconDots className="h-4 w-4 text-[var(--ls-muted)]" />
                  <span>More actions</span>
                </button>
                {moreOpen ? (
                  <div
                    role="menu"
                    className="absolute bottom-full right-0 mb-2 w-56 overflow-hidden rounded-xl border border-[var(--ls-divider)] bg-[var(--ls-surface)] py-1 shadow-[var(--ls-shadow-popover)]"
                  >
                    <button
                      type="button"
                      role="menuitem"
                      onClick={() => {
                        setMoreOpen(false)
                        toggleDrawer('forward')
                      }}
                      className="flex w-full items-center px-3.5 py-2 text-left text-sm text-[var(--ls-ink)] hover:bg-[var(--ls-hover)]"
                    >
                      Send to another department
                    </button>
                    <button
                      type="button"
                      role="menuitem"
                      onClick={() => {
                        setMoreOpen(false)
                        toggleDrawer('escalate')
                      }}
                      className="flex w-full items-center px-3.5 py-2 text-left text-sm text-[var(--ls-state-warning-fg)] hover:bg-[var(--ls-state-warning-bg)]"
                    >
                      Escalate
                    </button>
                    <div className="my-1 border-t border-[var(--ls-divider)]" />
                    <button
                      type="button"
                      role="menuitem"
                      onClick={() => {
                        setMoreOpen(false)
                        toggleDrawer('reject')
                      }}
                      className="flex w-full items-center px-3.5 py-2 text-left text-sm font-medium text-[var(--ls-state-danger-fg)] hover:bg-[var(--ls-state-danger-bg)]"
                    >
                      Reject
                    </button>
                  </div>
                ) : null}
              </div>

              <button
                type="button"
                onClick={() => toggleDrawer('request_info')}
                className="inline-flex min-h-10 items-center gap-1.5 rounded-lg border border-[var(--ls-divider)] bg-[var(--ls-surface)] px-3.5 py-2 text-sm font-medium text-[var(--ls-ink)] transition-colors hover:bg-[var(--ls-hover)]"
              >
                <IconMessageSquare className="h-4 w-4 text-[var(--ls-muted)]" />
                <span>Request information</span>
              </button>

              {canAccept ? (
                <button
                  type="button"
                  onClick={() => toggleDrawer('accept')}
                  className="inline-flex min-h-10 items-center rounded-lg bg-[var(--ls-brand)] px-4 py-2 text-sm font-semibold text-[var(--ls-on-brand)] transition-colors hover:bg-[var(--ls-brand-hover)]"
                >
                  Accept for Processing
                </button>
              ) : isAlreadyAccepted ? (
                <span className="inline-flex min-h-10 items-center rounded-lg border border-[var(--ls-state-success-border)] bg-[var(--ls-state-success-bg)] px-3.5 py-2 text-sm font-medium text-[var(--ls-state-success-fg)]">
                  Accepted
                </span>
              ) : null}
            </div>
          ) : (
            <span className="rounded-full border border-[var(--ls-state-success-border)] bg-[var(--ls-state-success-bg)] px-3 py-1 text-xs font-medium text-[var(--ls-state-success-fg)]">
              This case is finished ({canonicalStatus.toLowerCase()})
            </span>
          )}
        </div>
      </section>
    )
  }

  return (
    <section
      aria-label="Officer Decision Controls"
      className="space-y-4 rounded-lg border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-5"
    >
      <div className="space-y-3">
        <div>
          <h3 className="text-lg font-semibold text-[var(--ls-ink)]">Your decision</h3>
        </div>
        {!isTerminal ? (
          <div className="flex flex-wrap gap-2">
            {canAccept ? (
              <button
                type="button"
                onClick={() => toggleDrawer('accept')}
                className="min-h-11 rounded-md bg-[var(--ls-brand)] px-4 text-base font-semibold text-[var(--ls-on-brand)] hover:bg-[var(--ls-brand-hover)]"
              >
                Accept and start
              </button>
            ) : isAlreadyAccepted ? (
              <span className="inline-flex min-h-11 items-center rounded-md border border-[var(--ls-state-success-border)] bg-[var(--ls-state-success-bg)] px-3.5 text-sm font-medium text-[var(--ls-state-success-fg)]">
                Accepted
              </span>
            ) : null}
            <button
              type="button"
              onClick={() => toggleDrawer('request_info')}
              className="min-h-11 rounded-md border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-4 text-base font-medium text-[var(--ls-ink)] hover:bg-[var(--ls-surface-subtle)]"
            >
              Ask for details
            </button>
            <button
              type="button"
              onClick={() => toggleDrawer('forward')}
              className="min-h-11 rounded-md border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-4 text-base font-medium text-[var(--ls-ink)] hover:bg-[var(--ls-surface-subtle)]"
            >
              Send to another department
            </button>
            <button
              type="button"
              onClick={() => toggleDrawer('escalate')}
              className="min-h-11 rounded-md border border-[var(--ls-state-warning-border)] bg-[var(--ls-state-warning-bg)] px-4 text-base font-medium text-[var(--ls-state-warning-fg)] hover:opacity-90"
            >
              Escalate
            </button>
            <button
              type="button"
              onClick={() => toggleDrawer('reject')}
              className="min-h-11 rounded-md border border-[var(--ls-state-danger-border)] bg-[var(--ls-state-danger-bg)] px-4 text-base font-medium text-[var(--ls-state-danger-fg)] hover:opacity-90"
            >
              Reject
            </button>
          </div>
        ) : (
          <span className="text-xs font-medium text-[var(--ls-muted)]">
            This case is finished ({canonicalStatus.toLowerCase()})
          </span>
        )}
      </div>

      {message ? (
        <p
          role={message.kind === 'error' ? 'alert' : 'status'}
          className={`rounded border px-3 py-2 text-xs ${
            message.kind === 'error'
              ? 'border-[var(--ls-state-danger-border)] bg-[var(--ls-state-danger-bg)] text-[var(--ls-state-danger-fg)]'
              : 'border-[var(--ls-state-success-border)] bg-[var(--ls-state-success-bg)] text-[var(--ls-state-success-fg)]'
          }`}
        >
          {message.text}
        </p>
      ) : null}

      {drawerContent}
    </section>
  )
}
