'use client'
import React, { useState } from 'react'
import { Button, StatusBadge } from '../../components/ui'
import {
  submitWorkOrderDecision,
  type V4CoordinationSnapshotDto,
  type WorkOrderDecisionKind,
} from '../v4-portals/v4ApiClient'
import { humanize } from './operations/format'

interface Props {
  caseId: string
  role: 'officer' | 'admin'
  authToken: string
  snapshot: V4CoordinationSnapshotDto
  hasOfficer: boolean
  onDecided: () => void
}

const DONE: Record<WorkOrderDecisionKind, string> = {
  APPROVE: 'Work order approved. The message to the contractor is being prepared for your approval.',
  REQUEST_CHANGES: 'Changes requested.',
  CANCEL: 'Work order cancelled.',
}

/** The server accepts a decision only in these states. */
export const awaitsWorkOrderDecision = (s: V4CoordinationSnapshotDto | null) =>
  Boolean(s?.workOrderTaskId && ['PLANNED', 'REWORK_REQUIRED'].includes(s.workOrderStatus ?? ''))

/** The officer's decision on the planned work order. Approval prepares the dispatch, it sends nothing. */
export const WorkOrderDecisionCard: React.FC<Props> = ({ caseId, role, authToken, snapshot, hasOfficer, onDecided }) => {
  const [reason, setReason] = useState('')
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState<{ error: boolean; text: string } | null>(null)
  const open = awaitsWorkOrderDecision(snapshot)
  if (!snapshot.workOrderTaskId || (!open && !message)) return null

  const decide = async (decision: WorkOrderDecisionKind) => {
    if (reason.trim().length < 3) {
      setMessage({ error: true, text: 'Write a short reason first (at least 3 characters).' })
      return
    }
    setBusy(true)
    setMessage(null)
    const res = await submitWorkOrderDecision({
      role, caseId, authToken, decision,
      taskId: snapshot.workOrderTaskId as string,
      expectedTaskRevision: snapshot.workOrderRevision,
      expectedEpoch: snapshot.epoch,
      rationale: reason.trim(),
    })
    setBusy(false)
    if (!res.ok) {
      setMessage({ error: true, text: res.message })
      return
    }
    setReason('')
    setMessage({ error: false, text: DONE[decision] })
    onDecided()
  }

  return (
    <section aria-labelledby="work-order-decision" className="space-y-3 rounded-xl border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 id="work-order-decision" className="text-base font-semibold text-[var(--ls-ink)]">Work order approval</h3>
        <StatusBadge label={humanize(snapshot.workOrderStatus ?? 'UNKNOWN')} tone={open ? 'warning' : 'info'} />
      </div>
      <p className="text-sm text-[var(--ls-ink)]">{snapshot.workOrderTitle}</p>
      {snapshot.workOrderBlockerReasons?.length ? (
        <p className="text-sm text-[var(--ls-muted)]">Notes: {snapshot.workOrderBlockerReasons.map(humanize).join(', ')}</p>
      ) : null}
      {open ? (
        <>
          <label className="block text-sm font-medium text-[var(--ls-ink)]">
            Reason
            <input
              type="text" value={reason} maxLength={600} disabled={busy}
              onChange={(e) => setReason(e.target.value)}
              className="mt-1 block w-full rounded-lg border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-3 py-2 text-sm font-normal text-[var(--ls-ink)]"
            />
          </label>
          <div className="flex flex-wrap gap-2">
            <Button size="sm" disabled={busy || !hasOfficer} loading={busy} onClick={() => void decide('APPROVE')}>Approve work order</Button>
            <Button size="sm" variant="secondary" disabled={busy} onClick={() => void decide('REQUEST_CHANGES')}>Request changes</Button>
            <Button size="sm" variant="secondary" disabled={busy} onClick={() => void decide('CANCEL')}>Cancel work order</Button>
          </div>
          {!hasOfficer ? <p className="text-sm text-[var(--ls-state-warning-fg)]">Assign an officer in Overview before you approve.</p> : null}
        </>
      ) : null}
      {message ? (
        <p role={message.error ? 'alert' : 'status'} className={`text-sm font-medium ${message.error ? 'text-[var(--ls-state-danger-fg)]' : 'text-[var(--ls-state-success-fg)]'}`}>{message.text}</p>
      ) : null}
    </section>
  )
}
