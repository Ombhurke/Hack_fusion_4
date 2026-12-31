import React, { useCallback, useEffect, useState } from 'react'
import { StatusBadge, type BadgeTone } from '../../components/ui'
import { useLocale } from '../../i18n/localeContextState'
import { fetchDepartmentStaff } from '../assignments/api'
import {
  fetchActiveFieldContacts,
  type FieldContactRecord,
} from '../department-ai/fieldworkApi'
import {
  createFieldVisitSchedule,
  fetchScheduleWorkspace,
  rescheduleFieldVisit,
  type ContractorResponseStatus,
  type FieldVisitScheduleItem,
  type ScheduleWorkspaceResponse,
} from './group2Api'
import { SchedulingSelect } from './SchedulingSelect'

export interface OfficerSchedulingPanelProps {
  departmentId?: string
  grievanceId?: string
  defaultTrackingRef?: string
  onScheduleChanged?: () => void
}

function contractorTone(status: ContractorResponseStatus): BadgeTone {
  switch (status) {
    case 'ACCEPTED':
      return 'success'
    case 'AWAITING_RESPONSE':
      return 'info'
    case 'REASSIGNED':
      return 'warning'
    case 'DECLINED':
    case 'FAILED_TO_RESPOND':
      return 'danger'
    default:
      return 'neutral'
  }
}

function todayIso(): string {
  return new Date().toISOString().slice(0, 10)
}

function formatContractorOptionLabel(c: FieldContactRecord): { label: string; hint?: string } {
  const primary = (c.full_name || c.email || 'Field Contact').trim()
  const team = (c.field_team || c.designation || '').trim()
  if (team && !primary.toLowerCase().includes(team.toLowerCase())) {
    return { label: `${primary} — ${team}` }
  }
  return { label: primary }
}

export const OfficerSchedulingPanel: React.FC<OfficerSchedulingPanelProps> = ({
  departmentId,
  grievanceId,
  defaultTrackingRef,
  onScheduleChanged,
}) => {
  const { formatDateTime } = useLocale()
  const [workspace, setWorkspace] = useState<ScheduleWorkspaceResponse | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)

  const [contacts, setContacts] = useState<FieldContactRecord[]>([])
  const [officers, setOfficers] = useState<Array<{ user_id: string; label: string }>>([])

  const [selectedRef, setSelectedRef] = useState(defaultTrackingRef || '')
  const [visitDate, setVisitDate] = useState(todayIso())
  const [startTime, setStartTime] = useState('10:00')
  const [endTime, setEndTime] = useState('12:00')
  const [selectedOfficerId, setSelectedOfficerId] = useState('')
  const [selectedContractorId, setSelectedContractorId] = useState('')
  const [notes, setNotes] = useState('')
  const [allowConflict, setAllowConflict] = useState(false)
  const [busy, setBusy] = useState(false)
  const [banner, setBanner] = useState<{ kind: 'error' | 'success'; text: string } | null>(null)

  const [rescheduleTarget, setRescheduleTarget] = useState<FieldVisitScheduleItem | null>(null)
  const [reschedDate, setReschedDate] = useState('')
  const [reschedStart, setReschedStart] = useState('10:00')
  const [reschedEnd, setReschedEnd] = useState('12:00')
  const [reschedReason, setReschedReason] = useState('')
  const [reschedAllowConflict, setReschedAllowConflict] = useState(false)

  const loadWorkspace = useCallback(async () => {
    setLoading(true)
    setError(null)
    try {
      const ws = await fetchScheduleWorkspace({
        department_id: departmentId || undefined,
        grievance_id: grievanceId || undefined,
      })
      if (!ws || typeof ws !== 'object' || !Array.isArray(ws.schedules)) {
        setWorkspace(null)
        return
      }
      const pending = Array.isArray(ws.pending_field_work) ? ws.pending_field_work : []
      setWorkspace({
        ...ws,
        pending_field_work: pending,
      })
      if (!selectedRef && pending.length > 0 && !defaultTrackingRef) {
        setSelectedRef(pending[0].tracking_ref)
      }
      const activeDept =
        departmentId ||
        pending[0]?.department_id ||
        ws.schedules[0]?.department_id
      if (activeDept) {
        const [cs, st] = await Promise.all([
          fetchActiveFieldContacts(activeDept).catch(() => []),
          fetchDepartmentStaff(activeDept).catch(() => null),
        ])
        setContacts(Array.isArray(cs) ? cs : [])
        setOfficers(
          st?.staff.map((s) => ({
            user_id: s.user_id,
            label: s.display_name || s.role,
          })) ?? [],
        )
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to load scheduling workspace.')
    } finally {
      setLoading(false)
    }
  }, [defaultTrackingRef, departmentId, grievanceId, selectedRef])

  useEffect(() => {
    void loadWorkspace()
  }, [loadWorkspace])

  const handleCreateSchedule = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!selectedRef.trim()) {
      setBanner({ kind: 'error', text: 'Select or enter a grievance tracking reference.' })
      return
    }
    setBusy(true)
    setBanner(null)
    try {
      await createFieldVisitSchedule({
        grievance_ref_or_id: selectedRef.trim(),
        department_id: departmentId || undefined,
        scheduled_date: visitDate,
        time_window_start: `${startTime}:00`,
        time_window_end: `${endTime}:00`,
        assigned_officer_id: selectedOfficerId || null,
        contractor_contact_id: selectedContractorId || null,
        notes,
        allow_conflict_override: allowConflict,
      })
      setNotes('')
      setAllowConflict(false)
      setBanner({
        kind: 'success',
        text: 'Field visit scheduled. Contractor status initialized as Not yet contacted.',
      })
      await loadWorkspace()
      onScheduleChanged?.()
    } catch (err) {
      setBanner({
        kind: 'error',
        text: err instanceof Error ? err.message : 'Unable to schedule field visit.',
      })
    } finally {
      setBusy(false)
    }
  }

  const handleReschedule = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!rescheduleTarget) return
    if (reschedReason.trim().length < 5) {
      setBanner({ kind: 'error', text: 'Mandatory reschedule reason (min 5 chars) is required.' })
      return
    }
    setBusy(true)
    setBanner(null)
    try {
      await rescheduleFieldVisit(rescheduleTarget.id, {
        scheduled_date: reschedDate,
        time_window_start: `${reschedStart}:00`,
        time_window_end: `${reschedEnd}:00`,
        reschedule_reason: reschedReason.trim(),
        allow_conflict_override: reschedAllowConflict,
      })
      setRescheduleTarget(null)
      setReschedReason('')
      setReschedAllowConflict(false)
      setBanner({ kind: 'success', text: 'Field visit rescheduled and logged to audit history.' })
      await loadWorkspace()
      onScheduleChanged?.()
    } catch (err) {
      setBanner({
        kind: 'error',
        text: err instanceof Error ? err.message : 'Unable to reschedule visit.',
      })
    } finally {
      setBusy(false)
    }
  }

  return (
    <section
      aria-label="Field Work Scheduling & Planning"
      className="space-y-4 rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface)] p-5 shadow-xs"
    >
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div>
          <h2 className="text-sm font-semibold text-[var(--ls-ink)]">
            Field Work Scheduling &amp; Contractor Status
          </h2>
          <p className="text-xs text-[var(--ls-muted)]">
            {workspace?.contractor_availability_note ??
              'Schedule field visits, check overlaps, reschedule with mandatory reasons, and monitor honest contractor confirmation state.'}
          </p>
        </div>
        {workspace && workspace.total_conflicts > 0 ? (
          <StatusBadge
            label={`${workspace.total_conflicts} Conflict${workspace.total_conflicts === 1 ? '' : 's'}`}
            tone="danger"
          />
        ) : null}
      </div>

      {banner ? (
        <p
          role={banner.kind === 'error' ? 'alert' : 'status'}
          className={`rounded border px-3 py-2 text-xs ${
            banner.kind === 'error'
              ? 'border-[var(--ls-state-danger-border)] bg-[var(--ls-state-danger-bg)] text-[var(--ls-state-danger-fg)]'
              : 'border-[var(--ls-state-success-border)] bg-[var(--ls-state-success-bg)] text-[var(--ls-state-success-fg)]'
          }`}
        >
          {banner.text}
        </p>
      ) : null}

      <form
        onSubmit={(e) => void handleCreateSchedule(e)}
        className="grid grid-cols-1 gap-3 rounded border border-[var(--ls-border)] bg-[var(--ls-surface-subtle)] p-3.5 text-xs sm:grid-cols-2 lg:grid-cols-12"
      >
        <div className="sm:col-span-2 lg:col-span-5">
          <label id="sched-ref-label" className="block font-medium text-[var(--ls-ink)]" htmlFor="sched-ref">
            Grievance Ref
          </label>
          {workspace && workspace.pending_field_work.length > 0 && !defaultTrackingRef ? (
            <SchedulingSelect
              id="sched-ref"
              labelId="sched-ref-label"
              value={selectedRef}
              onChange={setSelectedRef}
              placeholder="Select grievance reference"
              options={workspace.pending_field_work.map((c) => ({
                value: c.tracking_ref,
                label: `${c.tracking_ref} — ${c.title}`,
              }))}
            />
          ) : (
            <input
              id="sched-ref"
              type="text"
              value={selectedRef}
              onChange={(e) => setSelectedRef(e.target.value)}
              placeholder="LS-2026-..."
              className="mt-1 min-h-[34px] w-full rounded-[var(--ls-radius-control)] border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-2.5 py-1.5 text-xs"
            />
          )}
        </div>

        <div className="lg:col-span-3">
          <label className="block font-medium text-[var(--ls-ink)]" htmlFor="sched-date">
            Field Visit Date
          </label>
          <input
            id="sched-date"
            type="date"
            required
            value={visitDate}
            onChange={(e) => setVisitDate(e.target.value)}
            className="mt-1 min-h-[34px] w-full rounded-[var(--ls-radius-control)] border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-2.5 py-1.5 text-xs"
          />
        </div>

        <div className="grid grid-cols-2 gap-2 lg:col-span-4">
          <div>
            <label className="block font-medium text-[var(--ls-ink)]" htmlFor="sched-start">
              Start Time
            </label>
            <input
              id="sched-start"
              type="time"
              required
              value={startTime}
              onChange={(e) => setStartTime(e.target.value)}
              className="mt-1 min-h-[34px] w-full rounded-[var(--ls-radius-control)] border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-2 py-1.5 text-xs"
            />
          </div>
          <div>
            <label className="block font-medium text-[var(--ls-ink)]" htmlFor="sched-end">
              End Time
            </label>
            <input
              id="sched-end"
              type="time"
              required
              value={endTime}
              onChange={(e) => setEndTime(e.target.value)}
              className="mt-1 min-h-[34px] w-full rounded-[var(--ls-radius-control)] border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-2 py-1.5 text-xs"
            />
          </div>
        </div>

        <div className="lg:col-span-6">
          <label
            id="sched-contractor-label"
            className="block font-medium text-[var(--ls-ink)]"
            htmlFor="sched-contractor"
          >
            Contractor / Field Contact
          </label>
          <SchedulingSelect
            id="sched-contractor"
            labelId="sched-contractor-label"
            value={selectedContractorId}
            onChange={setSelectedContractorId}
            options={[
              { value: '', label: 'Unassigned / Direct Officer' },
              ...contacts.map((c) => {
                const formatted = formatContractorOptionLabel(c)
                return {
                  value: c.id,
                  label: formatted.label,
                  hint: formatted.hint,
                }
              }),
            ]}
          />
        </div>

        <div className="lg:col-span-6">
          <label
            id="sched-officer-label"
            className="block font-medium text-[var(--ls-ink)]"
            htmlFor="sched-officer"
          >
            Supervising Officer
          </label>
          <SchedulingSelect
            id="sched-officer"
            labelId="sched-officer-label"
            value={selectedOfficerId}
            onChange={setSelectedOfficerId}
            options={[
              { value: '', label: 'Current / Case Assignee' },
              ...officers.map((o) => ({
                value: o.user_id,
                label: o.label,
              })),
            ]}
          />
        </div>

        <div className="sm:col-span-2 lg:col-span-8">
          <label className="block font-medium text-[var(--ls-ink)]" htmlFor="sched-notes">
            Visit Instructions / Notes
          </label>
          <input
            id="sched-notes"
            type="text"
            value={notes}
            onChange={(e) => setNotes(e.target.value)}
            placeholder="Inspection scope, required proof, safety access notes..."
            className="mt-1 min-h-[34px] w-full rounded-[var(--ls-radius-control)] border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-2.5 py-1.5 text-xs"
          />
        </div>

        <div className="flex flex-wrap items-end justify-between gap-2 sm:col-span-2 lg:col-span-4">
          <label className="inline-flex min-h-[34px] items-center gap-1.5 text-[11px] text-[var(--ls-ink-secondary)]">
            <input
              type="checkbox"
              checked={allowConflict}
              onChange={(e) => setAllowConflict(e.target.checked)}
            />
            Override overlap
          </label>
          <button
            type="submit"
            disabled={busy}
            className="min-h-[34px] rounded-[var(--ls-radius-control)] bg-[var(--ls-brand)] px-3.5 py-1.5 text-xs font-medium text-[var(--ls-on-brand)] hover:bg-[var(--ls-brand-hover)] disabled:opacity-50"
          >
            {busy ? 'Scheduling...' : 'Schedule Visit'}
          </button>
        </div>
      </form>

      {loading ? (
        <div className="h-24 animate-pulse rounded bg-[var(--ls-surface-subtle)]" />
      ) : error ? (
        <div role="alert" className="flex items-center justify-between rounded border border-[var(--ls-state-danger-border)] bg-[var(--ls-state-danger-bg)] p-3 text-xs text-[var(--ls-state-danger-fg)]">
          <span>{error}</span>
          <button
            type="button"
            onClick={() => void loadWorkspace()}
            className="rounded border border-[var(--ls-state-danger-border)] bg-[var(--ls-surface)] px-2.5 py-1 text-xs"
          >
            Retry
          </button>
        </div>
      ) : workspace && workspace.schedules.length === 0 ? (
        <div className="rounded border border-dashed border-[var(--ls-border)] bg-[var(--ls-surface-subtle)] p-4 text-center text-xs text-[var(--ls-muted)]">
          No field visits scheduled in this date window yet. Use the form above to schedule a visit.
        </div>
      ) : workspace ? (
        <ul className="divide-y divide-[var(--ls-divider)] rounded border border-[var(--ls-border)]">
          {workspace.schedules.map((s) => (
            <li key={s.id} className="space-y-2 p-3 text-xs">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="min-w-0 flex-1">
                  <span translate="no" className="notranslate font-mono font-semibold text-[var(--ls-ink)]">
                    {s.tracking_ref}
                  </span>{' '}
                  <span className="font-medium text-[var(--ls-heading)]">{s.grievance_title}</span>
                  <div className="mt-0.5 text-[11px] text-[var(--ls-ink-secondary)]">
                    {s.scheduled_date} · {s.time_window_start.slice(0, 5)}–{s.time_window_end.slice(0, 5)} ·{' '}
                    {s.department_name}
                    {s.contractor_name ? ` · Contractor: ${s.contractor_name}` : ''}
                    {s.assigned_officer_label ? ` · ${s.assigned_officer_label}` : ''}
                  </div>
                </div>

                <div className="flex flex-wrap items-center gap-1.5">
                  <StatusBadge label={s.schedule_status} tone={s.reschedule_count > 0 ? 'warning' : 'info'} />
                  <StatusBadge
                    label={`Contractor: ${s.contractor_response_label}`}
                    tone={contractorTone(s.contractor_response_status)}
                  />
                  {s.has_conflict ? <StatusBadge label="Schedule Conflict" tone="danger" /> : null}
                  {s.schedule_status !== 'CANCELLED' ? (
                    <button
                      type="button"
                      onClick={() => {
                        setRescheduleTarget(s)
                        setReschedDate(s.scheduled_date)
                        setReschedStart(s.time_window_start.slice(0, 5))
                        setReschedEnd(s.time_window_end.slice(0, 5))
                        setReschedReason('')
                        setReschedAllowConflict(false)
                      }}
                      className="rounded border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-2.5 py-1 text-[11px] font-medium text-[var(--ls-ink)] hover:bg-[var(--ls-surface-subtle)]"
                    >
                      Reschedule
                    </button>
                  ) : null}
                </div>
              </div>

              {s.contractor_response_note ? (
                <p className="text-[11px] text-[var(--ls-muted)]">{s.contractor_response_note}</p>
              ) : null}

              {s.has_conflict ? (
                <div className="rounded border border-[var(--ls-state-danger-border)] bg-[var(--ls-state-danger-bg)] px-2.5 py-1.5 text-[11px] text-[var(--ls-state-danger-fg)]">
                  {s.conflicts.map((c) => c.detail).join(' ')}
                </div>
              ) : null}

              {s.history.length > 0 ? (
                <details className="text-[11px] text-[var(--ls-muted)]">
                  <summary className="cursor-pointer font-medium text-[var(--ls-ink-secondary)]">
                    Schedule Audit Trail ({s.history.length})
                  </summary>
                  <ul className="mt-1 space-y-0.5 pl-3">
                    {s.history.map((h) => (
                      <li key={h.id}>
                        <span className="font-semibold">{h.action}</span> → {h.new_date}{' '}
                        {h.new_window_start.slice(0, 5)}–{h.new_window_end.slice(0, 5)} · {h.reason}{' '}
                        ({h.actor_role}, {formatDateTime(h.created_at)})
                      </li>
                    ))}
                  </ul>
                </details>
              ) : null}
            </li>
          ))}
        </ul>
      ) : null}

      {rescheduleTarget ? (
        <form
          onSubmit={(e) => void handleReschedule(e)}
          className="space-y-2.5 rounded border border-[var(--ls-state-warning-border)] bg-[var(--ls-state-warning-bg)] p-3 text-xs"
        >
          <p className="font-semibold text-[var(--ls-state-warning-fg)]">
            Reschedule {rescheduleTarget.tracking_ref} ({rescheduleTarget.scheduled_date})
          </p>
          <div className="grid grid-cols-1 gap-2 sm:grid-cols-3">
            <input
              type="date"
              required
              value={reschedDate}
              onChange={(e) => setReschedDate(e.target.value)}
              className="rounded border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-2.5 py-1.5 text-xs"
            />
            <input
              type="time"
              required
              value={reschedStart}
              onChange={(e) => setReschedStart(e.target.value)}
              className="rounded border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-2.5 py-1.5 text-xs"
            />
            <input
              type="time"
              required
              value={reschedEnd}
              onChange={(e) => setReschedEnd(e.target.value)}
              className="rounded border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-2.5 py-1.5 text-xs"
            />
          </div>
          <textarea
            rows={2}
            required
            value={reschedReason}
            onChange={(e) => setReschedReason(e.target.value)}
            placeholder="Mandatory reason for rescheduling (min 5 chars)..."
            className="w-full rounded border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] p-2 text-xs"
          />
          <div className="flex flex-wrap items-center justify-between gap-2">
            <label className="inline-flex items-center gap-1.5 text-[11px] text-[var(--ls-ink-secondary)]">
              <input
                type="checkbox"
                checked={reschedAllowConflict}
                onChange={(e) => setReschedAllowConflict(e.target.checked)}
              />
              Override overlap if conflict exists
            </label>
            <div className="flex gap-2">
              <button
                type="submit"
                disabled={busy}
                className="rounded bg-[var(--ls-brand)] px-3 py-1.5 text-xs font-medium text-[var(--ls-on-brand)] disabled:opacity-50"
              >
                {busy ? 'Saving...' : 'Confirm Reschedule'}
              </button>
              <button
                type="button"
                disabled={busy}
                onClick={() => setRescheduleTarget(null)}
                className="rounded border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-2.5 py-1.5 text-xs"
              >
                Cancel
              </button>
            </div>
          </div>
        </form>
      ) : null}
    </section>
  )
}
