import React, { useState } from 'react'
import { Button } from '../../components/ui'
import {
  submitWorkOrderDecision,
  type V4CoordinationSnapshotDto,
  type WorkOrderDecisionKind,
} from '../v4-portals/v4ApiClient'
import { awaitsWorkOrderDecision } from './officerWorkflowStage'
import { humanize } from './operations/format'

type OrderSnapshot = Pick<V4CoordinationSnapshotDto,
  'workOrderTaskId' | 'workOrderTitle' | 'workOrderRevision' | 'workOrderStatus' | 'workOrderBlockerReasons' | 'epoch'
>

interface Props {
  caseId: string
  role: 'officer' | 'admin'
  authToken: string
  apiBaseUrl?: string
  snapshot: OrderSnapshot
  hasOfficer: boolean
  onDecided: () => void
}

const DONE: Record<WorkOrderDecisionKind, string> = {
  APPROVE: 'Work order approved. The department agent will check eligibility and contact the field team.',
  REQUEST_CHANGES: 'Changes requested.',
  CANCEL: 'Work order cancelled.',
}

/** One revision-bound decision starts the department worker. */
export const WorkOrderDecisionCard: React.FC<Props> = ({ caseId, role, authToken, apiBaseUrl, snapshot, hasOfficer, onDecided }) => {
  const [reason, setReason] = useState('')
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState<{ error: boolean; text: string } | null>(null)
  const [alternative, setAlternative] = useState<'REQUEST_CHANGES' | 'CANCEL' | null>(null)
  const open = awaitsWorkOrderDecision(snapshot) && (!message || message.error)
  const canTakeCase = hasOfficer || role === 'officer'
  if (!snapshot.workOrderTaskId || (!open && !message)) return null

  const decide = async (decision: WorkOrderDecisionKind) => {
    if (busy || !open) return
    if (decision !== 'APPROVE' && reason.trim().length < 3) {
      setMessage({ error: true, text: 'Write a short reason first (at least 3 characters).' })
      return
    }
    setBusy(true)
    setMessage(null)
    const res = await submitWorkOrderDecision({
      role, caseId, authToken, apiBaseUrl, decision,
      taskId: snapshot.workOrderTaskId as string,
      expectedTaskRevision: snapshot.workOrderRevision,
      expectedEpoch: snapshot.epoch,
      rationale: decision === 'APPROVE'
        ? 'Approved field inspection and policy-permitted contact with a verified worker.'
        : reason.trim(),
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
    <section aria-labelledby="work-order-decision" className="space-y-3 rounded-xl border border-[var(--ls-state-info-border)] bg-[var(--ls-canvas)] p-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="min-w-0 flex-1 basis-64">
          <h2 id="work-order-decision" className="text-base font-semibold text-[var(--ls-ink)]">
            {snapshot.workOrderTitle || 'Field inspection'}
          </h2>
          {open && (
            <p className="mt-1 text-sm text-[var(--ls-muted)]">
              {!canTakeCase ? 'Assign an officer in Overview before approving.' : (
                <>{!hasOfficer && 'Approving assigns this case to you. '}The agent selects a verified worker and sends the inspection request when policy permits. You review the result.</>
              )}
            </p>
          )}
        </div>
        {open && !alternative && (
          <div className="flex flex-wrap gap-2">
            <Button variant="secondary" disabled={busy} onClick={() => setAlternative('REQUEST_CHANGES')}>Request changes</Button>
            <Button disabled={busy || !canTakeCase} loading={busy} onClick={() => void decide('APPROVE')}>Approve</Button>
          </div>
        )}
      </div>
      {open && alternative && (
        <form className="space-y-2" onSubmit={(event) => { event.preventDefault(); void decide(alternative) }}>
          <label className="block text-sm font-medium text-[var(--ls-ink)]">
            Reason
            <input type="text" value={reason} maxLength={600} disabled={busy}
              onChange={(event) => setReason(event.target.value)}
              className="mt-1 block w-full rounded-lg border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-3 py-2 text-sm" />
          </label>
          <div className="flex gap-2">
            <Button type="submit" size="sm" disabled={busy}>{alternative === 'CANCEL' ? 'Confirm cancellation' : 'Send changes'}</Button>
            <Button type="button" size="sm" variant="secondary" disabled={busy} onClick={() => { setAlternative(null); setReason(''); setMessage(null) }}>Back</Button>
          </div>
        </form>
      )}
      {open && !alternative && (
        <details className="text-sm text-[var(--ls-muted)]">
          <summary className="cursor-pointer">Order details and cancellation</summary>
          <p className="mt-2">Revision {snapshot.workOrderRevision} · {humanize(snapshot.workOrderStatus || 'Planned')}</p>
          {snapshot.workOrderBlockerReasons?.map(reason => <p key={reason}>{humanize(reason)}</p>)}
          <button type="button" disabled={busy} className="mt-2 font-medium text-[var(--ls-state-danger-fg)]" onClick={() => setAlternative('CANCEL')}>Cancel work order</button>
        </details>
      )}
      {message ? (
        <p role={message.error ? 'alert' : 'status'} className={`text-sm font-medium ${message.error ? 'text-[var(--ls-state-danger-fg)]' : 'text-[var(--ls-state-success-fg)]'}`}>{message.text}</p>
      ) : null}
    </section>
  )
}
