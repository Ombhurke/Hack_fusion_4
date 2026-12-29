import React, { useEffect, useState } from 'react'
import { fetchCategoryCatalog } from '../../services/loksunoApi'
import type { CategoryMasterItem } from '../../types/citizen'
import { commitStatusTransition } from '../status-transitions/api'
import {
  escalateGrievanceManually,
  forwardGrievanceDepartment,
  rejectInvalidGrievance,
} from './group2Api'

export interface OfficerReviewDecisionBarProps {
  grievanceRefOrId: string
  canonicalStatus: string
  departmentId: string | null
  caseVersion?: number
  onDecisionCommitted?: () => void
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
  onDecisionCommitted,
}) => {
  const [drawer, setDrawer] = useState<ActiveDecisionDrawer>(null)
  const [reason, setReason] = useState('')
  const [categories, setCategories] = useState<CategoryMasterItem[]>([])
  const [targetDeptId, setTargetDeptId] = useState('')
  const [targetCategoryId, setTargetCategoryId] = useState('')
  const [escTier, setEscTier] = useState<'L1_WARNING' | 'L2_OVERDUE' | 'L2_CRITICAL_ACK'>(
    'L2_OVERDUE',
  )
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState<{ kind: 'error' | 'success'; text: string } | null>(null)

  const isTerminal = canonicalStatus === 'RESOLVED' || canonicalStatus === 'CLOSED'
  const canAccept =
    canonicalStatus === 'SUBMITTED' ||
    canonicalStatus === 'TRIAGE_PENDING' ||
    canonicalStatus === 'NEEDS_CLARIFICATION' ||
    canonicalStatus === 'ASSIGNED'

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

  const handleAccept = async () => {
    setBusy(true)
    setMessage(null)
    try {
      const targetStatus = canonicalStatus === 'ASSIGNED' ? 'IN_PROGRESS' : 'ASSIGNED'
      await commitStatusTransition(grievanceRefOrId, {
        to_status: targetStatus,
        reason_code: 'OFFICER_ACCEPTED_FOR_PROCESSING',
        safe_note: reason.trim() || 'Accepted for processing by officer review.',
        expected_version: caseVersion,
      })
      resetDrawer()
      setMessage({ kind: 'success', text: `Grievance accepted and moved to ${targetStatus}.` })
      onDecisionCommitted?.()
    } catch (err) {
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
        expected_version: caseVersion,
      })
      resetDrawer()
      setMessage({ kind: 'success', text: 'Marked as requiring additional information.' })
      onDecisionCommitted?.()
    } catch (err) {
      setMessage({
        kind: 'error',
        text: err instanceof Error ? err.message : 'Unable to request additional information.',
      })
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
        expected_version: caseVersion,
      })
      resetDrawer()
      setMessage({ kind: 'success', text: 'Invalid grievance rejected and archived with audit trail.' })
      onDecisionCommitted?.()
    } catch (err) {
      setMessage({
        kind: 'error',
        text: err instanceof Error ? err.message : 'Unable to reject grievance.',
      })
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
        expected_version: caseVersion,
      })
      resetDrawer()
      setMessage({
        kind: 'success',
        text: `Forwarded to ${res.department_name || 'target department'} cleanly.`,
      })
      onDecisionCommitted?.()
    } catch (err) {
      setMessage({
        kind: 'error',
        text: err instanceof Error ? err.message : 'Unable to forward grievance.',
      })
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

  return (
    <section
      aria-label="Officer Decision Controls"
      className="rounded-lg border border-slate-200 bg-white p-4 space-y-3"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h3 className="text-xs font-semibold uppercase tracking-wide text-slate-800">
            Officer Review &amp; Decision Actions
          </h3>
          <p className="text-[11px] text-slate-500">
            All decisions are jurisdictional, persisted, and recorded in immutable audit history.
          </p>
        </div>
        {!isTerminal ? (
          <div className="flex flex-wrap gap-2">
            {canAccept ? (
              <button
                type="button"
                onClick={() => {
                  setDrawer(drawer === 'accept' ? null : 'accept')
                  setMessage(null)
                }}
                className="rounded bg-[#24586D] px-3 py-1.5 text-xs font-medium text-white hover:bg-[#1E4B5D]"
              >
                Accept for Processing
              </button>
            ) : null}
            <button
              type="button"
              onClick={() => {
                setDrawer(drawer === 'request_info' ? null : 'request_info')
                setMessage(null)
              }}
              className="rounded border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-800 hover:bg-slate-50"
            >
              Request Info
            </button>
            <button
              type="button"
              onClick={() => {
                setDrawer(drawer === 'forward' ? null : 'forward')
                setMessage(null)
              }}
              className="rounded border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-800 hover:bg-slate-50"
            >
              Forward Department
            </button>
            <button
              type="button"
              onClick={() => {
                setDrawer(drawer === 'escalate' ? null : 'escalate')
                setMessage(null)
              }}
              className="rounded border border-amber-300 bg-amber-50 px-3 py-1.5 text-xs font-medium text-amber-950 hover:bg-amber-100"
            >
              Escalate SLA
            </button>
            <button
              type="button"
              onClick={() => {
                setDrawer(drawer === 'reject' ? null : 'reject')
                setMessage(null)
              }}
              className="rounded border border-red-200 bg-red-50 px-3 py-1.5 text-xs font-medium text-red-900 hover:bg-red-100"
            >
              Reject Invalid
            </button>
          </div>
        ) : (
          <span className="text-xs font-medium text-slate-500">
            Case in terminal state ({canonicalStatus})
          </span>
        )}
      </div>

      {message ? (
        <p
          role={message.kind === 'error' ? 'alert' : 'status'}
          className={`rounded border px-3 py-2 text-xs ${
            message.kind === 'error'
              ? 'border-red-200 bg-red-50 text-red-900'
              : 'border-emerald-200 bg-emerald-50 text-emerald-900'
          }`}
        >
          {message.text}
        </p>
      ) : null}

      {drawer ? (
        <div className="space-y-2.5 rounded border border-slate-200 bg-slate-50 p-3 text-xs">
          {drawer === 'forward' ? (
            <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
              <div>
                <label className="block font-medium text-slate-800" htmlFor="forward-dept-sel">
                  Target Department
                </label>
                <select
                  id="forward-dept-sel"
                  value={targetDeptId}
                  onChange={(e) => {
                    setTargetDeptId(e.target.value)
                    setTargetCategoryId('')
                  }}
                  className="mt-1 w-full rounded border border-slate-300 bg-white px-2.5 py-1.5 text-xs"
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
                <label className="block font-medium text-slate-800" htmlFor="forward-cat-sel">
                  Category (optional)
                </label>
                <select
                  id="forward-cat-sel"
                  value={targetCategoryId}
                  onChange={(e) => setTargetCategoryId(e.target.value)}
                  className="mt-1 w-full rounded border border-slate-300 bg-white px-2.5 py-1.5 text-xs"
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
              <label className="block font-medium text-slate-800" htmlFor="manual-esc-tier">
                Escalation Tier
              </label>
              <select
                id="manual-esc-tier"
                value={escTier}
                onChange={(e) =>
                  setEscTier(e.target.value as 'L1_WARNING' | 'L2_OVERDUE' | 'L2_CRITICAL_ACK')
                }
                className="mt-1 w-full rounded border border-slate-300 bg-white px-2.5 py-1.5 text-xs"
              >
                <option value="L1_WARNING">L1 Warning Escalation</option>
                <option value="L2_OVERDUE">L2 Overdue / Urgent Escalation</option>
                <option value="L2_CRITICAL_ACK">L2 Critical Public Safety Escalation</option>
              </select>
            </div>
          ) : null}

          <div>
            <label className="block font-medium text-slate-800" htmlFor="decision-reason-box">
              {drawer === 'accept'
                ? 'Acceptance / Processing Note (optional)'
                : drawer === 'reject'
                  ? 'Mandatory Rejection Reason (min 10 chars)'
                  : 'Mandatory Reason / Remarks (min 5 chars)'}
            </label>
            <textarea
              id="decision-reason-box"
              rows={2}
              value={reason}
              onChange={(e) => setReason(e.target.value)}
              placeholder="Enter official remarks for citizen / audit timeline..."
              className="mt-1 w-full rounded border border-slate-300 bg-white p-2 text-xs"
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
              className={`rounded px-3 py-1.5 text-xs font-medium text-white disabled:opacity-50 ${
                drawer === 'reject' ? 'bg-red-700 hover:bg-red-800' : 'bg-[#14213d] hover:bg-[#1e325c]'
              }`}
            >
              {busy ? 'Processing...' : 'Confirm Decision'}
            </button>
            <button
              type="button"
              disabled={busy}
              onClick={resetDrawer}
              className="rounded border border-slate-300 bg-white px-2.5 py-1.5 text-xs text-slate-700"
            >
              Cancel
            </button>
          </div>
        </div>
      ) : null}
    </section>
  )
}
