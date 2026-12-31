import React, { useEffect, useState } from 'react'
import { X } from 'lucide-react'
import { StatusBadge } from '../../components/ui'
import { useLocale } from '../../i18n/localeContextState'
import {
  fetchWorkOrderEvents,
  recordWorkOrderAcknowledgement,
  type WorkOrderDomainEventItem,
  type WorkOrderItem,
} from './workOrdersApi'

interface WorkOrderDetailDrawerProps {
  workOrder: WorkOrderItem | null
  onClose: () => void
  onUpdated: (updated: WorkOrderItem) => void
}

export const WorkOrderDetailDrawer: React.FC<WorkOrderDetailDrawerProps> = ({
  workOrder,
  onClose,
  onUpdated,
}) => {
  const { formatDateTime } = useLocale()
  const [events, setEvents] = useState<WorkOrderDomainEventItem[]>([])
  const [loadingEvents, setLoadingEvents] = useState(false)
  const [ackNote, setAckNote] = useState('')
  const [ackBusy, setAckBusy] = useState(false)
  const [ackError, setAckError] = useState<string | null>(null)

  useEffect(() => {
    if (!workOrder) return
    let active = true
    setLoadingEvents(true)
    setAckError(null)
    void fetchWorkOrderEvents(workOrder.id)
      .then((res) => {
        if (active) setEvents(res.events)
      })
      .catch(() => {
        if (active) setEvents([])
      })
      .finally(() => {
        if (active) setLoadingEvents(false)
      })
    return () => {
      active = false
    }
  }, [workOrder])

  if (!workOrder) return null

  const canRecordAck =
    workOrder.status === 'ASSIGNED' || workOrder.status === 'AWAITING_CONFIRMATION'

  const handleAck = async (decision: 'ACCEPTED' | 'DECLINED') => {
    setAckBusy(true)
    setAckError(null)
    try {
      const updated = await recordWorkOrderAcknowledgement(workOrder.id, {
        decision,
        channel: 'OFFICER_RECORDED',
        note: ackNote.trim() || `Recorded ${decision.toLowerCase()} acknowledgement`,
      })
      onUpdated(updated)
      const evResp = await fetchWorkOrderEvents(workOrder.id)
      setEvents(evResp.events)
    } catch (err) {
      setAckError(err instanceof Error ? err.message : 'Unable to record acknowledgement.')
    } finally {
      setAckBusy(false)
    }
  }

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-label="Work Order Details & Event Contracts"
      className="fixed inset-0 z-50 flex justify-end bg-black/40"
    >
      <div className="h-full w-full max-w-xl overflow-y-auto border-l border-[var(--ls-border)] bg-[var(--ls-surface)] p-6 shadow-[var(--ls-shadow-popover)] space-y-4">
        <div className="flex items-start justify-between border-b border-[var(--ls-border)] pb-3">
          <div>
            <span className="font-mono text-xs font-semibold text-[var(--ls-ink)]">
              {workOrder.work_order_number} · {workOrder.tracking_ref}
            </span>
            <h2 className="text-base font-semibold text-[var(--ls-heading)]">{workOrder.title}</h2>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="inline-flex items-center gap-1 rounded-[var(--ls-radius-button)] border border-[var(--ls-border-strong)] px-2.5 py-1 text-xs font-medium text-[var(--ls-ink-secondary)] hover:bg-[var(--ls-surface-subtle)]"
          >
            <X className="h-3.5 w-3.5 shrink-0" strokeWidth={1.75} aria-hidden="true" />
            Close
          </button>
        </div>

        <div className="grid grid-cols-2 gap-2 rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface-subtle)] p-3 text-xs">
          <div>
            <span className="font-medium">Status:</span> {workOrder.status} (v{workOrder.version})
          </div>
          <div>
            <span className="font-medium">Priority:</span> {workOrder.priority}
          </div>
          <div>
            <span className="font-medium">Department:</span> {workOrder.department_name}
          </div>
          <div>
            <span className="font-medium">Contractor:</span>{' '}
            {workOrder.contractor_name ?? 'Unassigned'}
          </div>
          <div>
            <span className="font-medium">Assignment State:</span>{' '}
            {workOrder.contractor_assignment_status ?? 'Not created'}
          </div>
          <div>
            <span className="font-medium">Required Skills:</span>{' '}
            {workOrder.required_skills.join(', ') || 'Unspecified'}
          </div>
        </div>

        {canRecordAck ? (
          <section className="rounded-lg border border-[var(--ls-state-warning-border)] bg-[var(--ls-state-warning-bg)]/50 p-3.5 text-xs space-y-2">
            <h3 className="font-semibold text-[var(--ls-heading)]">
              Contractor Acknowledgement (Separate from Communication Delivery)
            </h3>
            <p className="text-[var(--ls-ink-secondary)]">
              Sending Email/WhatsApp does not mark a work order accepted. Record explicit
              contractor acceptance or decline here when confirmed outside the portal.
            </p>
            {ackError ? <p className="text-[var(--ls-state-danger-fg)]">{ackError}</p> : null}
            <input
              type="text"
              value={ackNote}
              onChange={(e) => setAckNote(e.target.value)}
              placeholder="Acknowledgement note (min 5 chars if declining)..."
              className="w-full rounded border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-2.5 py-1.5"
            />
            <div className="flex gap-2">
              <button
                type="button"
                disabled={ackBusy}
                onClick={() => void handleAck('ACCEPTED')}
                className="rounded-[var(--ls-radius-button)] bg-[var(--ls-green-700)] px-3 py-1 font-medium text-white hover:opacity-90 disabled:opacity-50"
              >
                Record Accepted
              </button>
              <button
                type="button"
                disabled={ackBusy}
                onClick={() => void handleAck('DECLINED')}
                className="rounded-[var(--ls-radius-button)] bg-[var(--ls-red-700)] px-3 py-1 font-medium text-white hover:opacity-90 disabled:opacity-50"
              >
                Record Declined
              </button>
            </div>
          </section>
        ) : null}

        <section className="space-y-2 text-xs">
          <h3 className="font-semibold text-[var(--ls-heading)]">
            Reassignment &amp; Status History ({workOrder.history.length})
          </h3>
          {workOrder.history.length === 0 ? (
            <p className="text-[var(--ls-muted)]">No history entries yet.</p>
          ) : (
            <ul className="space-y-1.5">
              {workOrder.history.map((h) => (
                <li key={h.id} className="rounded border border-[var(--ls-border)] p-2">
                  <div className="flex justify-between">
                    <span className="font-medium text-[var(--ls-heading)]">
                      {h.event_type}: {h.from_status ?? '—'} → {h.to_status ?? '—'}
                    </span>
                    <span className="text-[11px] text-[var(--ls-muted)]">
                      {formatDateTime(h.created_at)}
                    </span>
                  </div>
                  {h.reason ? <p className="text-[var(--ls-ink-secondary)]">{h.reason}</p> : null}
                </li>
              ))}
            </ul>
          )}
        </section>

        <section className="space-y-2 text-xs">
          <h3 className="font-semibold text-[var(--ls-heading)]">
            Published Domain Events (Group 3 / n8n Contracts)
          </h3>
          {loadingEvents ? (
            <p className="text-[var(--ls-muted)]">Loading domain events...</p>
          ) : events.length === 0 ? (
            <p className="text-[var(--ls-muted)]">No assignment events published yet.</p>
          ) : (
            <ul className="space-y-1.5">
              {events.map((ev) => (
                <li key={ev.id} className="rounded border border-[var(--ls-border)] bg-[var(--ls-surface-subtle)] p-2">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <StatusBadge label={ev.event_type} tone="info" />
                    <span className="font-mono text-[11px] text-[var(--ls-muted)]">
                      corr={ev.correlation_id.slice(0, 8)} · {formatDateTime(ev.occurred_at)}
                    </span>
                  </div>
                  <div className="mt-1 text-[11px] text-[var(--ls-ink-secondary)]">
                    Delivery: <code>{ev.delivery_status ?? 'N/A'}</code> · Response:{' '}
                    <code>{ev.contractor_response ?? 'NONE'}</code>
                  </div>
                </li>
              ))}
            </ul>
          )}
        </section>
      </div>
    </div>
  )
}
