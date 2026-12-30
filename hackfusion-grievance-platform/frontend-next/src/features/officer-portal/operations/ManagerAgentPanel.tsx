'use client'
import React, { useEffect, useRef, useState } from 'react'
import { Button, ConfirmDialog, InlineNotice, Select, StatusBadge } from '../../../components/ui'
import { navigateSpa } from '../../ai-support/tourEngine'
import { humanize, SEVERITY_TONE } from './format'
import {
  reconcileIncidents, runIncidentAction,
  type Briefing, type Incident, type IncidentList, type IncidentOperation, type Overview,
} from './operationsApi'
import { ControlsPanel } from './ControlsPanel'
import { Age, Empty, Facts, Panel, SmallButton, SyncBadge, Unavailable } from './parts'

const LEVELS: Record<1 | 2 | 3, string> = {
  1: 'Monitoring only',
  2: 'Bounded recovery, administrator only',
  3: 'Needs an authorised person',
}
const OPERATIONS: Record<IncidentOperation, { label: string; text: string }> = {
  ACKNOWLEDGE: { label: 'Acknowledge', text: 'Records that you have seen this incident. Nothing else changes.' },
  RETRY_JOB: { label: 'Retry the job', text: 'Returns the job to the queue through the existing department service. A job with an uncertain outcome is refused.' },
  STOP_JOB: { label: 'Stop the job', text: 'Moves the job to the dead-letter list through the existing department service, so it no longer runs.' },
  PAUSE_CHANNEL: { label: 'Pause the channel for 1 hour', text: 'Stops new messages on this channel for 60 minutes. Waiting messages are kept, and sending starts again by itself.' },
  LOWER_CONCURRENCY: { label: 'Slow AI jobs for 1 hour', text: 'Runs one AI job at a time for 60 minutes, then the normal limit returns by itself.' },
  ESCALATE: { label: 'Escalate', text: 'Sends one evidence packet to an independent reviewer and shows the page where an authorised person can decide. It does not carry out the decision.' },
  RESOLVE: { label: 'Mark resolved', text: 'Closes the incident record. It is refused while the fault is still detected.' },
}

function allowed(i: Incident): IncidentOperation[] {
  if (i.status === 'RESOLVED') return []
  return [
    ...(i.status === 'OPEN' ? (['ACKNOWLEDGE'] as const) : []),
    ...(i.recovery_operation && i.condition_active ? [i.recovery_operation] : []),
    // A second level opens only when the first reviewer has missed the deadline.
    ...(i.status !== 'ESCALATED' || (i.escalation_level < 2 && i.review_due_at && Date.parse(i.review_due_at) < Date.now()) ? (['ESCALATE'] as const) : []),
    ...(!i.condition_active ? (['RESOLVE'] as const) : []),
  ]
}

const IncidentDetail: React.FC<{ incident: Incident; onAct: (op: IncidentOperation) => void; onSelectCase: (id: string) => void }> = ({ incident: i, onAct, onSelectCase }) => (
  <div className="space-y-3 border-t border-[var(--ls-divider)] bg-[var(--ls-surface-subtle)] p-3">
    <p className="text-xs text-[var(--ls-ink)]"><strong>Recommended:</strong> {i.recommended_action}</p>
    {i.human_intervention_required ? <InlineNotice tone="danger" description="A person must act now. The highest review level is overdue or has no reviewer." /> : null}
    <Facts rows={[
      ['Incident ID', i.incident_id],
      ['Authority', LEVELS[i.authority_level]],
      ['Department', i.department_name],
      ...(i.escalation_level ? [
        ['Review level', `${i.escalation_level} of 2, ${i.assigned_reviewer_role ? humanize(i.assigned_reviewer_role) : 'no reviewer found'}`],
        ['Review due', <Age at={i.review_due_at} />],
      ] as [string, React.ReactNode][] : []),
      ['Workflow', i.workflow_id],
      ['Work order', i.work_order_id],
      ['Source', `${humanize(i.source_table)}: ${humanize(i.source_event)}`],
      ['Detected', <Age at={i.detected_at} />],
      ['Last success', <Age at={i.last_successful_activity_at} />],
      ...i.evidence.map((e): [string, string] => [e.label, e.value]),
    ]} />
    <div className="flex flex-wrap gap-2">
      {allowed(i).map((op) => <SmallButton key={op} onClick={() => onAct(op)}>{OPERATIONS[op].label}</SmallButton>)}
      {i.grievance_id && i.tracking_ref ? <SmallButton onClick={() => onSelectCase(i.grievance_id as string)}>Show in the city</SmallButton> : null}
    </div>
    <div>
      <h4 className="mb-1 text-xs font-semibold text-[var(--ls-ink)]">History</h4>
      {i.history.length ? (
        <ol className="space-y-1 text-xs text-[var(--ls-ink-secondary)]">
          {i.history.map((h) => (
            <li key={h.sequence}>
              <Age at={h.occurred_at} />: {humanize(h.event_type.replace('manager.incident.', ''))} by {humanize(h.actor_kind)}{h.note ? `. ${h.note}` : ''}
              {h.audit_reference ? <span className="font-mono text-[10px] text-[var(--ls-muted)]"> audit {h.audit_reference.slice(0, 8)}</span> : null}
            </li>
          ))}
        </ol>
      ) : <p className="text-xs text-[var(--ls-muted)]">Detected now. The next Manager Agent check will record it.</p>}
    </div>
  </div>
)

interface Outcome { text: string; path?: string | null; packet?: Record<string, unknown> | null }

/** One value of the packet as text. Internal IDs are left out. */
const plain = (value: unknown): string => {
  if (value === null || value === undefined || value === '') return 'Not recorded'
  if (Array.isArray(value)) return value.map(plain).join('; ') || 'None'
  if (typeof value === 'object') return Object.entries(value).filter(([k]) => !k.endsWith('_id')).map(([k, v]) => `${humanize(k)}: ${plain(v)}`).join(', ')
  return /^\d{4}-\d\d-\d\dT/.test(String(value)) ? new Date(String(value)).toLocaleString('en-IN', { dateStyle: 'medium', timeStyle: 'short' })
    : /^\w*[a-z]\w*([._]\w+)+$|^[A-Z][A-Z_]+$/.test(String(value)) ? humanize(String(value)) : String(value)
}
const PacketValue: React.FC<{ value: unknown }> = ({ value }) =>
  Array.isArray(value) && value.length > 1
    ? <ul className="max-h-40 list-disc space-y-1 overflow-y-auto pl-4 font-normal" tabIndex={0}>{value.map((v, i) => <li key={i}>{plain(v)}</li>)}</ul>
    : <>{plain(value)}</>

export const ManagerAgentPanel: React.FC<{
  incidents: IncidentList | null
  briefing: Briefing | null
  overview: Overview | null
  focusId: string | null
  onSelectCase: (id: string) => void
  onChanged: () => Promise<void>
}> = ({ incidents, briefing, overview, focusId, onSelectCase, onChanged }) => {
  const [open, setOpen] = useState<string | null>(focusId)
  const [severity, setSeverity] = useState('')
  const [category, setCategory] = useState('')
  const [showResolved, setShowResolved] = useState(false)
  const [pending, setPending] = useState<{ incident: Incident; op: IncidentOperation } | null>(null)
  const [busy, setBusy] = useState(false)
  const [notice, setNotice] = useState<Outcome & { tone: 'success' | 'danger' } | null>(null)
  const list = useRef<HTMLUListElement | null>(null)

  useEffect(() => { if (focusId) list.current?.querySelector(`[data-incident="${focusId}"]`)?.scrollIntoView?.({ block: 'center' }) }, [focusId])

  const all = incidents?.items ?? []
  const shown = all.filter((i) => (showResolved || i.status !== 'RESOLVED') && (!severity || i.severity === severity) && (!category || i.category === category))

  const attempt = async (work: () => Promise<Outcome>) => {
    setBusy(true)
    setNotice(null)
    try {
      setNotice({ tone: 'success', ...(await work()) })
    } catch (e) {
      setNotice({ tone: 'danger', text: e instanceof Error ? e.message : 'The request failed.' })
    } finally {
      setPending(null)
      setBusy(false)
      await onChanged()
    }
  }

  return (
    <div className="grid gap-4 xl:grid-cols-[minmax(0,7fr)_minmax(0,5fr)]">
      <div className="space-y-4">
        {notice ? (
          <InlineNotice
            tone={notice.tone} description={notice.text} onDismiss={() => setNotice(null)}
            actionLabel={notice.path ? 'Open the authorised page' : undefined} onAction={notice.path ? () => navigateSpa(notice.path as string) : undefined}
          />
        ) : null}
        {notice?.packet ? (
          <Panel title="Escalation packet" note="The evidence recorded for the reviewer at this moment.">
            <Facts rows={Object.entries(notice.packet).map(([k, v]) => [humanize(k), <PacketValue value={v} />])} />
          </Panel>
        ) : null}
        <Panel
          title="Operational incidents"
          note="Found by fixed rules over recorded data. The Manager Agent cannot approve, reject, close or reassign a case."
          action={<Button size="sm" loading={busy} onClick={() => void attempt(async () => {
            const r = await reconcileIncidents()
            return { text: `Check finished: ${r.detected} new, ${r.reopened} reopened, ${r.resolved} cleared, ${r.updated} updated.${r.auto_resolution_skipped ? ' A source was unreadable, so no incident was cleared.' : ''}` }
          })}>Check now</Button>}
        >
          <Unavailable sources={incidents?.unavailable_sources ?? []} />
          <div className="mb-3 flex flex-wrap items-center gap-2">
            <div className="w-40"><Select aria-label="Severity" value={severity} onChange={(e) => setSeverity(e.target.value)}>
              <option value="">All severities</option>
              {['CRITICAL', 'HIGH', 'MEDIUM', 'LOW'].map((s) => <option key={s} value={s}>{humanize(s)}</option>)}
            </Select></div>
            <div className="w-56"><Select aria-label="Incident type" value={category} onChange={(e) => setCategory(e.target.value)}>
              <option value="">All types</option>
              {[...new Set(all.map((i) => i.category))].sort().map((c) => <option key={c} value={c}>{humanize(c)}</option>)}
            </Select></div>
            <label className="flex items-center gap-2 text-xs text-[var(--ls-ink)]"><input type="checkbox" checked={showResolved} onChange={(e) => setShowResolved(e.target.checked)} />Show resolved</label>
            <span className="ml-auto text-xs text-[var(--ls-muted)]">{shown.length} of {all.length}</span>
          </div>
          {!incidents ? <Empty>Incidents have not loaded.</Empty> : !shown.length ? <Empty>No incident matches.</Empty> : (
            <ul ref={list} className="max-h-[640px] divide-y divide-[var(--ls-divider)] overflow-y-auto rounded-[var(--ls-radius-control)] border border-[var(--ls-divider)]">
              {shown.map((i) => (
                <li key={i.incident_id} data-incident={i.incident_id}>
                  <button type="button" aria-expanded={open === i.incident_id} onClick={() => setOpen(open === i.incident_id ? null : i.incident_id)} className="flex w-full items-start justify-between gap-3 p-3 text-left hover:bg-[var(--ls-hover)]">
                    <span className="min-w-0">
                      <span className="block text-sm font-medium text-[var(--ls-ink)]">{i.title}</span>
                      <span className="block text-xs text-[var(--ls-muted)]">{[i.tracking_ref, i.department_name, humanize(i.category)].filter(Boolean).join(', ')}, <Age at={i.detected_at} /></span>
                    </span>
                    <span className="flex shrink-0 flex-col items-end gap-1">
                      <StatusBadge size="sm" tone={SEVERITY_TONE[i.severity]} label={humanize(i.severity)} />
                      <span className="text-[11px] text-[var(--ls-muted)]">{i.human_intervention_required ? 'Needs a person now' : i.condition_active ? humanize(i.status) : i.status === 'RESOLVED' ? 'Resolved' : 'Fault cleared'}</span>
                    </span>
                  </button>
                  {open === i.incident_id ? <IncidentDetail incident={i} onSelectCase={onSelectCase} onAct={(op) => setPending({ incident: i, op })} /> : null}
                </li>
              ))}
            </ul>
          )}
        </Panel>
      </div>

      <div className="space-y-4">
        <Panel title="Briefing" note="Written by fixed rules, not by a language model.">
          {briefing ? (
            <>
              <ul className="space-y-1.5 text-sm text-[var(--ls-ink)]">{briefing.summary.map((s) => <li key={s}>{s}</li>)}</ul>
              <h3 className="mb-1.5 mt-4 text-xs font-semibold text-[var(--ls-ink)]">What to handle first</h3>
              {briefing.recommendations.length ? (
                <ol className="space-y-2">
                  {briefing.recommendations.slice(0, 6).map((r) => (
                    <li key={r.incident_id} className="text-xs">
                      <button type="button" onClick={() => { setShowResolved(false); setSeverity(''); setCategory(''); setOpen(r.incident_id) }} className="text-left font-semibold text-[var(--ls-brand)] hover:underline">{r.rank}. {r.title}</button>
                      <span className="block text-[var(--ls-ink-secondary)]">{r.action}</span>
                      <span className="block text-[11px] text-[var(--ls-muted)]">Score {r.score}: {r.score_factors.join(', ')}</span>
                    </li>
                  ))}
                </ol>
              ) : <Empty>Nothing needs attention.</Empty>}
              <h3 className="mb-1.5 mt-4 text-xs font-semibold text-[var(--ls-ink)]">Bottlenecks</h3>
              {briefing.bottlenecks.length ? (
                <ul className="space-y-1 text-xs">{briefing.bottlenecks.map((b) => (
                  <li key={b.label} className="flex justify-between gap-3"><span className="text-[var(--ls-ink)]">{b.label}</span><span className="shrink-0 text-[var(--ls-muted)]">{b.count}, oldest <Age at={b.oldest_at} /></span></li>
                ))}</ul>
              ) : <Empty>No bottleneck found.</Empty>}
              <h3 className="mb-1.5 mt-4 text-xs font-semibold text-[var(--ls-ink)]">Deadlines at risk</h3>
              {briefing.sla_risks.length ? (
                <ul className="max-h-48 space-y-1 overflow-y-auto text-xs">{briefing.sla_risks.map((s) => (
                  <li key={s.grievance_id} className="flex justify-between gap-3">
                    <button type="button" onClick={() => onSelectCase(s.grievance_id)} className="font-medium text-[var(--ls-brand)] hover:underline">{s.tracking_ref}</button>
                    <span className="text-right text-[var(--ls-ink-secondary)]">{s.factors.join(', ')}</span>
                  </li>
                ))}</ul>
              ) : <Empty>No deadline is at risk.</Empty>}
              {briefing.sla_unknown_count ? <p className="mt-2 text-xs text-[var(--ls-muted)]">{briefing.sla_unknown_count} open cases have no deadline recorded.</p> : null}
            </>
          ) : <Empty>The briefing has not loaded.</Empty>}
        </Panel>
        <Panel title="Communication channels" note="Live needs a recent confirmed delivery. Configured alone is not live.">
          <ul className="space-y-2">{(overview?.channels ?? []).map((c) => (
            <li key={c.channel} className="flex items-start justify-between gap-3 text-xs">
              <span className="min-w-0"><span className="block font-medium text-[var(--ls-ink)]">{c.channel}</span><span className="text-[var(--ls-muted)]">{c.note}{c.uncertain_count ? ` ${c.uncertain_count} uncertain.` : ''}</span></span>
              <SyncBadge status={c.status} />
            </li>
          ))}</ul>
        </Panel>
        <ControlsPanel version={incidents?.generated_at ?? ''} />
        <Panel title="Contractor workload">
          {overview?.contractors.length ? (
            <ul tabIndex={0} aria-label="Contractor workload" className="max-h-56 space-y-1.5 overflow-y-auto text-xs">{overview.contractors.map((c) => (
              <li key={c.contractor_id} className="flex justify-between gap-3">
                <span className="text-[var(--ls-ink)]">{c.name}</span>
                <span className={c.overdue_work_orders ? 'font-semibold text-[var(--ls-state-danger-fg)]' : 'text-[var(--ls-muted)]'}>{c.active_work_orders}{c.capacity === null ? '' : ` of ${c.capacity}`} active, {c.overdue_work_orders} overdue</span>
              </li>
            ))}</ul>
          ) : <Empty>No active contractor work is recorded.</Empty>}
        </Panel>
      </div>

      <ConfirmDialog
        key={pending ? `${pending.incident.incident_id}${pending.op}` : 'none'}
        open={Boolean(pending)}
        onClose={() => setPending(null)}
        title={pending ? `${OPERATIONS[pending.op].label}: ${pending.incident.title}` : ''}
        description={pending ? OPERATIONS[pending.op].text : ''}
        confirmLabel={pending ? OPERATIONS[pending.op].label : undefined}
        consequenceText="Your account, the reason and the result are written to the audit log."
        requireRationale
        rationalePlaceholder="Do not include names or phone numbers"
        loading={busy}
        onConfirm={async (reason) => {
          if (!pending) return
          const { incident, op } = pending
          await attempt(async () => {
            const r = await runIncidentAction(incident.incident_id, op, reason.slice(0, 240))
            return { text: `${r.message}${r.audit_reference ? ` Audit reference ${r.audit_reference.slice(0, 8)}.` : ''}`, path: r.next_step_path, packet: r.escalation_packet }
          })
        }}
      />
    </div>
  )
}
