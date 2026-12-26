import React, { useCallback, useEffect, useState } from 'react'
import { Button, InlineNotice, StatusBadge, type BadgeTone } from '../../../components/ui'
import {
  createFieldWorkTask,
  dispatchFieldworkEmail,
  draftFieldworkEmail,
  fetchActiveFieldContacts,
  fetchFieldworkReadiness,
  fetchFieldWorkTasks,
  runFieldWorkTaskAction,
  type FieldContactRecord,
  type FieldWorkTask,
  type MailboxReadiness,
} from '../fieldworkApi'

interface FieldWorkTasksPanelProps {
  grievanceId: string
  departmentId: string
  trackingRef: string
  onCaseUpdated?: () => void
}

function taskTone(state: string): BadgeTone {
  switch (state) {
    case 'COMPLETED':
      return 'success'
    case 'READY_FOR_VERIFICATION':
    case 'WAITING_APPROVAL':
    case 'WAITING_FIELD_RESPONSE':
      return 'warning'
    case 'WAITING_HUMAN_ACTION':
      return 'info'
    case 'BLOCKED':
    case 'CANCELLED':
      return 'danger'
    default:
      return 'neutral'
  }
}

export const FieldWorkTasksPanel: React.FC<FieldWorkTasksPanelProps> = ({
  grievanceId,
  departmentId,
  trackingRef,
  onCaseUpdated,
}) => {
  const [tasks, setTasks] = useState<FieldWorkTask[]>([])
  const [contacts, setContacts] = useState<FieldContactRecord[]>([])
  const [readiness, setReadiness] = useState<MailboxReadiness | null>(null)
  const [loading, setLoading] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)

  const [newAction, setNewAction] = useState('')
  const [newEvidence, setNewEvidence] = useState('')
  const [newContactId, setNewContactId] = useState('')
  const [actionNote, setActionNote] = useState('')

  const load = useCallback(async () => {
    setLoading(true)
    setError(null)
    try {
      const [ts, cs, rd] = await Promise.all([
        fetchFieldWorkTasks({ grievanceId }),
        fetchActiveFieldContacts(departmentId),
        fetchFieldworkReadiness(),
      ])
      setTasks(Array.isArray(ts) ? ts : [])
      setContacts(Array.isArray(cs) ? cs : [])
      setReadiness(rd && typeof rd === 'object' ? rd : null)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to load field tasks.')
    } finally {
      setLoading(false)
    }
  }, [departmentId, grievanceId])

  useEffect(() => {
    const timer = window.setTimeout(() => {
      void load()
    }, 0)
    return () => {
      window.clearTimeout(timer)
    }
  }, [load])

  const handleCreate = async () => {
    if (newAction.trim().length < 3) return
    setBusy(true)
    setError(null)
    setNotice(null)
    try {
      await createFieldWorkTask({
        grievance_id: grievanceId,
        department_id: departmentId,
        action_required: newAction.trim(),
        required_evidence: newEvidence.trim(),
        owner_role: newContactId ? 'field_team' : 'officer',
        contact_id: newContactId || null,
      })
      setNewAction('')
      setNewEvidence('')
      setNotice('Field work task created.')
      await load()
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to create task.')
    } finally {
      setBusy(false)
    }
  }

  const handleTaskAction = async (
    taskId: string,
    action: 'complete' | 'add_evidence' | 'request_changes' | 'cancel',
  ) => {
    setBusy(true)
    setError(null)
    setNotice(null)
    try {
      const updated = await runFieldWorkTaskAction(taskId, {
        action,
        note: actionNote.trim(),
      })
      setActionNote('')
      setNotice(
        action === 'complete'
          ? updated.continuation_job_id
            ? 'Task completed and single AI continuation job queued.'
            : 'Task marked complete.'
          : `Task updated: ${updated.ui_state_label}.`,
      )
      await load()
      onCaseUpdated?.()
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Task update failed.')
    } finally {
      setBusy(false)
    }
  }

  const handleDraftAndCopy = async (task: FieldWorkTask) => {
    const contactId = task.contact_id || newContactId
    if (!contactId) {
      setError('Select an active directory contact before drafting a fieldwork email.')
      return
    }
    setBusy(true)
    setError(null)
    setNotice(null)
    try {
      const draft = await draftFieldworkEmail(task.id, {
        contact_id: contactId,
        subject: `[${trackingRef}] Field action requested`,
        body_text: `Action required: ${task.action_required}\n${task.required_evidence ? `Required evidence: ${task.required_evidence}` : ''}`,
        require_approval: true,
      })
      const dispatched = await dispatchFieldworkEmail(draft.id)
      setNotice(
        dispatched.delivery_status === 'MANUAL_COPY'
          ? 'Email prepared in MANUAL_COPY mode (not sent automatically). Copy the draft from the task thread below.'
          : `Email status: ${dispatched.delivery_status}.`,
      )
      await load()
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to prepare fieldwork email.')
    } finally {
      setBusy(false)
    }
  }

  return (
    <section className="space-y-3 rounded-lg border border-[var(--ls-border)] bg-white p-4 shadow-sm lg:col-span-2">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--ls-divider)] pb-2">
        <div>
          <h3 className="text-sm font-semibold text-[var(--ls-ink)]">
            Field Work &amp; Human Actions
          </h3>
          <p className="text-[11px] text-[var(--ls-muted)]">
            Pause on real-world work, coordinate with verified directory contacts, and resume investigation when completed.
          </p>
        </div>
        {readiness && !readiness.automated_send_ready ? (
          <StatusBadge label="Manual copy mode" tone="warning" />
        ) : null}
      </div>

      {error ? <InlineNotice tone="danger" description={error} /> : null}
      {notice ? <InlineNotice tone="success" description={notice} /> : null}

      <div className="grid grid-cols-1 gap-2 md:grid-cols-[1.5fr_1fr_1fr_auto]">
        <input
          type="text"
          aria-label="Next physical action required"
          value={newAction}
          onChange={(e) => setNewAction(e.target.value)}
          placeholder="Next physical action required"
          className="rounded border border-[var(--ls-divider)] px-2.5 py-1.5 text-xs text-[var(--ls-ink)]"
        />
        <input
          type="text"
          aria-label="Required evidence"
          value={newEvidence}
          onChange={(e) => setNewEvidence(e.target.value)}
          placeholder="Required evidence (optional)"
          className="rounded border border-[var(--ls-divider)] px-2.5 py-1.5 text-xs text-[var(--ls-ink)]"
        />
        <select
          aria-label="Field task assignee"
          value={newContactId}
          onChange={(e) => setNewContactId(e.target.value)}
          className="rounded border border-[var(--ls-divider)] bg-white px-2.5 py-1.5 text-xs text-[var(--ls-ink)]"
        >
          <option value="">Internal officer task</option>
          {contacts.map((c) => (
            <option key={c.id} value={c.id}>
              {c.full_name || c.email} ({c.field_team || c.sheet_name})
            </option>
          ))}
        </select>
        <Button
          variant="primary"
          size="sm"
          disabled={busy || newAction.trim().length < 3}
          onClick={() => void handleCreate()}
        >
          Add Task
        </Button>
      </div>

      {loading ? (
        <p className="text-xs text-[var(--ls-muted)]">Loading field tasks…</p>
      ) : tasks.length === 0 ? (
        <p className="text-xs text-[var(--ls-muted)]">
          No standalone manual tasks recorded yet. Automated V4 work orders and email coordination appear in the Case v4 workflow panel below.
        </p>
      ) : (
        <div className="space-y-2">
          <input
            type="text"
            value={actionNote}
            onChange={(e) => setActionNote(e.target.value)}
            placeholder="Optional officer note for completion, changes, or cancellation"
            className="w-full rounded border border-[var(--ls-divider)] px-2.5 py-1.5 text-xs text-[var(--ls-ink)]"
          />
          <ul className="divide-y divide-[var(--ls-divider)] rounded border border-[var(--ls-divider)]">
            {tasks.map((task) => (
              <li key={task.id} className="space-y-2 p-3 text-xs">
                <div className="flex flex-wrap items-start justify-between gap-2">
                  <div className="space-y-0.5">
                    <div className="font-medium text-[var(--ls-ink)]">{task.action_required}</div>
                    <div className="text-[11px] text-[var(--ls-muted)]">
                      {task.owner_role}
                      {task.contact_email_snapshot ? ` · ${task.contact_email_snapshot}` : ''}
                      {task.required_evidence ? ` · Evidence: ${task.required_evidence}` : ''}
                    </div>
                  </div>
                  <div className="flex flex-wrap items-center gap-1.5">
                    <StatusBadge label={task.ui_state_label} tone={taskTone(task.workflow_state)} />
                    {task.needs_recipient_review ? (
                      <StatusBadge label="Recipient review needed" tone="danger" />
                    ) : null}
                  </div>
                </div>

                {task.communications.length > 0 ? (
                  <div className="space-y-1 rounded bg-[var(--ls-surface-paper)] p-2 text-[11px]">
                    {task.communications.map((c) => (
                      <div key={c.id} className="flex flex-wrap items-center justify-between gap-2">
                        <span className="text-[var(--ls-ink-secondary)]">
                          {c.direction}: {c.subject}
                          {c.interpretation ? ` · ${c.interpretation}` : ''}
                        </span>
                        <StatusBadge
                          label={c.delivery_status}
                          tone={
                            c.delivery_status === 'SENT'
                              ? 'success'
                              : c.delivery_status === 'QUARANTINED'
                                ? 'danger'
                                : 'warning'
                          }
                        />
                      </div>
                    ))}
                  </div>
                ) : null}

                {task.workflow_state !== 'COMPLETED' && task.workflow_state !== 'CANCELLED' ? (
                  <div className="flex flex-wrap gap-2">
                    <Button
                      variant="primary"
                      size="sm"
                      disabled={busy}
                      onClick={() => void handleTaskAction(task.id, 'complete')}
                    >
                      Mark Complete &amp; Continue
                    </Button>
                    <Button
                      variant="secondary"
                      size="sm"
                      disabled={busy}
                      onClick={() => void handleDraftAndCopy(task)}
                    >
                      Prepare Field Email
                    </Button>
                    <Button
                      variant="secondary"
                      size="sm"
                      disabled={busy}
                      onClick={() => void handleTaskAction(task.id, 'request_changes')}
                    >
                      Request Changes
                    </Button>
                    <Button
                      variant="secondary"
                      size="sm"
                      disabled={busy}
                      onClick={() => void handleTaskAction(task.id, 'cancel')}
                    >
                      Cancel
                    </Button>
                  </div>
                ) : null}
              </li>
            ))}
          </ul>
        </div>
      )}
    </section>
  )
}
