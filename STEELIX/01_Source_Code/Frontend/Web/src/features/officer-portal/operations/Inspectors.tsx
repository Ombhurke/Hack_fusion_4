import React, { useState } from 'react'
import { InlineNotice, StatusBadge } from '../../../components/ui'
import { navigateSpa } from '../../ai-support/tourEngine'
import { STATE_VISUALS, WORKFLOW_STATIONS, type StationId, type StationRuntimeState } from '../agenticEventMapper'
import type { Pick } from './cityEngine'
import { NONE_LOCATED, type LocatedCases } from './caseLocations'
import { MAPS, type CityMap } from './cityMap'
import { confirmedIncident, currentStage, INFRA_LABELS, infraFor, mapOf, OPERATIONAL_LABELS, operationalState, shortArea, stageLabel, type PlacedCase } from './cityModel'
import { EvidenceCompare } from './EvidenceCompare'
import { humanize, SEVERITY_TONE } from './format'
import type { CityCase, Execution, Incident, OperationsEvent, Overview } from './operationsApi'
import { Age, Empty, Facts, Panel, SmallButton } from './parts'

/** In words how exact the place is, so nobody takes an area name for an address. */
function locationText(c: CityCase) {
  if (c.position) {
    const accuracy = c.position.accuracy_metres ? `, within about ${Math.round(c.position.accuracy_metres)} m` : ''
    return `${c.area_label ? `${shortArea(c.area_label)}. ` : ''}Exact place confirmed by the citizen${accuracy}${mapOf(c) ? '' : '. It lies outside every map'}`
  }
  return c.area_label ? `${shortArea(c.area_label)}. Area name only, no exact place was given` : 'Not given, or hidden to protect the citizen'
}

function visitStatus(c: CityCase) {
  const status = c.contractor?.work_order_status ?? c.contractor?.response
  if (!status) return 'Not assigned'
  // The backend records no "en route" state, so none is shown.
  return status === 'IN_PROGRESS' ? 'Work in progress' : humanize(status)
}

const Link: React.FC<{ to: string; children: React.ReactNode }> = ({ to, children }) => (
  <button type="button" onClick={() => navigateSpa(to)} className="text-xs font-semibold text-[var(--ls-brand)] underline-offset-2 hover:underline">{children}</button>
)

const Decisions: React.FC<{ events: OperationsEvent[] }> = ({ events }) => {
  const rows = events.filter((e) => ['community', 'approval'].includes(e.category) || /^EVIDENCE_(APPROVED|REJECTED)$/.test(e.event_type))
  if (!rows.length) return <Empty>No community or officer decision is recorded yet.</Empty>
  return (
    <ul className="space-y-1.5">
      {rows.slice(-6).reverse().map((e) => (
        <li key={e.event_id} className="flex justify-between gap-3 text-xs">
          <span className="text-[var(--ls-ink)]">{e.category === 'community' ? 'Community' : 'Officer'}: {humanize(e.event_type)} ({humanize(e.status ?? 'recorded')})</span>
          <span className="shrink-0 text-[var(--ls-muted)]"><Age at={e.occurred_at} /></span>
        </li>
      ))}
    </ul>
  )
}

export const GrievanceInspector: React.FC<{
  record: CityCase
  /** Where the case stands now. Without it, the last recorded event decides. */
  stage?: StationId | null
  execution: Execution | null
  executionError: string | null
  incidents: Incident[]
  replaying?: boolean
  /** Cases that a person linked to the same incident, this one included. */
  linked?: CityCase[]
  onShowLinked?: () => void
  onOpenIncident?: (id: string) => void
  onClose: () => void
}> = ({ record: c, stage, execution, executionError, incidents, replaying = false, linked = [], onShowLinked, onOpenIncident, onClose }) => {
  const [comparing, setComparing] = useState(false)
  const history = execution?.events ?? c.recent_events
  const lastRun = history.filter((e) => e.category === 'ai_execution').at(-1)
  const state = operationalState(c)
  return (
    <div className="space-y-4">
      {replaying ? <InlineNotice tone="warning" description="These details are the current record. The city, stages and activity show the replayed moment." /> : null}
      <Panel title={c.tracking_ref} note={c.title} action={<SmallButton onClick={onClose}>City view</SmallButton>}>
        <div className="mb-3 flex flex-wrap gap-1.5">
          <StatusBadge size="sm" tone={SEVERITY_TONE[c.priority] ?? 'neutral'} label={`${humanize(c.priority)} priority`} />
          <StatusBadge size="sm" tone={state === 'delayed' ? 'danger' : state === 'closed' ? 'success' : 'info'} label={OPERATIONAL_LABELS[state]} />
        </div>
        <Facts rows={[
          ['Next permitted action', c.next_permitted_action],
          ['Department', c.department_name],
          ['Category', c.category_name],
          ['Status', humanize(c.status)],
          ['Policy version', c.policy_version],
          ['Confirmed incident', c.shared_incident_id ? `Shared with ${linked.length - 1} other ${linked.length === 2 ? 'case' : 'cases'} here` : 'None'],
          ['Current stage', stageLabel(stage ?? currentStage(history))],
          ['Location', locationText(c)],
          ['Resolution due', <Age at={c.sla_due_at} missing="No deadline recorded" />],
          ['Last update', <Age at={c.updated_at} />],
        ]} />
        <div className="mt-3 flex flex-wrap items-center gap-3">{linked.length > 1 ? <SmallButton onClick={onShowLinked}>Select all linked cases</SmallButton> : null}<Link to={`/officer/grievances/${encodeURIComponent(c.tracking_ref)}`}>Open the case workspace</Link></div>
      </Panel>
      <Panel title="Contractor and work order">
        {c.contractor ? (
          <Facts rows={[
            ['Contractor', c.contractor.name],
            ['Organisation', c.contractor.organization],
            ['Reply', humanize(c.contractor.response)],
            ['Work order', c.contractor.work_order_number],
            ['Work status', visitStatus(c)],
            ['Planned visit', c.contractor.visit_date],
            ['Work due', <Age at={c.contractor.resolution_deadline} />],
          ]} />
        ) : <Empty>No contractor or work order is recorded.</Empty>}
      </Panel>
      <Panel title="Execution, evidence and approval">
        <Facts rows={[
          ['AI execution', lastRun ? `${humanize(lastRun.event_type)} (${humanize(lastRun.status ?? 'recorded')})` : 'No run recorded'],
          ['Evidence', c.evidence.completion_items
            ? `${c.evidence.approved} approved, ${c.evidence.pending_review} awaiting review, ${c.evidence.rejected} rejected`
            : 'None submitted'],
          ['Approval', c.pending_approvals ? `${c.pending_approvals} pending` : 'None pending'],
        ]} />
        {executionError ? <p role="status" className="mt-2 text-xs text-[var(--ls-state-warning-fg)]">Full history could not be loaded: {executionError}</p> : null}
        <div className="mt-3">
          <SmallButton pressed={comparing} aria-expanded={comparing} onClick={() => setComparing((v) => !v)}>Compare evidence</SmallButton>
          {comparing ? <div className="mt-3"><EvidenceCompare key={c.grievance_id} record={c} /></div> : null}
        </div>
      </Panel>
      <Panel title="Community and officer decisions"><Decisions events={history} /></Panel>
      {incidents.length ? (
        <Panel title="Open incidents">
          <ul className="space-y-1.5">
            {incidents.map((i) => (
              <li key={i.incident_id} className="flex items-center justify-between gap-2">
                {onOpenIncident ? (
                  <button type="button" onClick={() => onOpenIncident(i.incident_id)} className="text-left text-xs font-medium text-[var(--ls-ink)] underline-offset-2 hover:underline">{i.title}</button>
                ) : (
                  <span className="text-left text-xs font-medium text-[var(--ls-ink)]">{i.title}</span>
                )}
                <StatusBadge size="sm" tone={SEVERITY_TONE[i.severity]} label={humanize(i.severity)} />
              </li>
            ))}
          </ul>
        </Panel>
      ) : null}
    </div>
  )
}

export const ObjectInspector: React.FC<{
  pick: Exclude<Pick, { kind: 'grievance' }>
  cases: CityCase[]
  placed: PlacedCase[]
  incidents: Incident[]
  overview: Overview | null
  onSelectCase: (id: string) => void
  onClose: () => void
}> = ({ pick, cases, placed, incidents, overview, onSelectCase, onClose }) => {
  const close = <SmallButton onClick={onClose}>Close</SmallButton>
  if (pick.kind === 'department') {
    const own = cases.filter((c) => c.department_id === pick.id)
    const open = own.filter((c) => operationalState(c) !== 'closed')
    const mine = incidents.filter((i) => i.department_id === pick.id && i.condition_active)
    const runs = own.flatMap((c) => c.recent_events).filter((e) => /^agent\.execution\.(completed|failed)$/.test(e.event_type))
    const failed = runs.filter((e) => e.event_type.endsWith('failed')).length
    return (
      <Panel title={own[0]?.department_name ?? 'Department'} note="The building is illustrative. The figures are recorded." action={close}>
        <Facts rows={[
          ['Active grievances', open.length],
          ['With a contractor', open.filter((c) => c.contractor).length],
          ['Awaiting review or approval', open.filter((c) => c.pending_approvals || c.evidence.pending_review).length],
          ['Recent AI runs', runs.length ? `${runs.length - failed} completed, ${failed} failed` : 'None recorded'],
          ['Past deadline', open.filter((c) => operationalState(c) === 'delayed').length],
          ['Open incidents', mine.length],
        ]} />
        <CaseList cases={open} onSelect={onSelectCase} />
      </Panel>
    )
  }
  if (pick.kind === 'contractor') {
    const c = cases.find((x) => x.grievance_id === pick.id)
    if (!c?.contractor) return <Panel title="Contractor" action={close}><Empty>No contractor is recorded for this site.</Empty></Panel>
    const load = overview?.contractors.find((x) => x.name === c.contractor?.name)
    const latest = c.recent_events.filter((e) => ['contractor', 'work_order', 'evidence'].includes(e.category)).at(-1)
    return (
      <Panel title={c.contractor.name} note="Crew and vehicle are illustrative. No live position is recorded." action={close}>
        <Facts rows={[
          ['Organisation', c.contractor.organization],
          ['Assignment', c.tracking_ref],
          ['Reply', humanize(c.contractor.response)],
          ['Work order', c.contractor.work_order_number],
          ['Current workload', load ? `${load.active_work_orders} active, ${load.overdue_work_orders} overdue` : null],
          ['Location', locationText(c)],
          ['Latest update', latest ? <>{humanize(latest.event_type)}, <Age at={latest.occurred_at} /></> : null],
        ]} />
        <CaseList cases={[c]} onSelect={onSelectCase} />
      </Panel>
    )
  }
  const near = pick.infra === 'building' || pick.infra === 'vehicle' ? [] : placed.filter((p) => p.anchor.id === pick.id).map((p) => p.record)
  const orders = near.flatMap((c) => c.contractor?.work_order_number ?? [])
  return (
    <Panel title={pick.label} note="Illustrative asset. It is not in a municipal asset register." action={close}>
      <Facts rows={[
        ['Asset type', pick.infra === 'building' || pick.infra === 'vehicle' ? 'City scenery' : INFRA_LABELS[pick.infra]],
        ['Display ID', pick.id],
        ['Related grievances', near.length],
        ['Related work orders', orders.length ? orders.join(', ') : 'None recorded'],
        ['Operational status', near.length ? near.map((c) => OPERATIONAL_LABELS[operationalState(c)]).join(', ') : 'No report recorded'],
      ]} />
      <CaseList cases={near} onSelect={onSelectCase} />
    </Panel>
  )
}

const tally = (values: string[]) =>
  [...values.reduce((m, v) => m.set(v, (m.get(v) ?? 0) + 1), new Map<string, number>())].sort((a, b) => b[1] - a[1]).map(([v, n]) => `${v} ${n}`).join(', ')

/** Several selected cases. It compares them and offers no bulk decision. */
export const GroupInspector: React.FC<{ cases: CityCase[]; onOpen: (id: string) => void; onRemove: (id: string) => void; onClose: () => void }> = ({ cases, onOpen, onRemove, onClose }) => (
  <Panel title={`${cases.length} selected`} note={confirmedIncident(cases) ? 'A person linked these cases to one incident.' : 'Selected together. This does not mean that they share a cause.'} action={<SmallButton onClick={onClose}>Done</SmallButton>}>
    {cases.length ? (
      <>
        <Facts rows={[
          ['Priority', tally(cases.map((c) => humanize(c.priority)))],
          ['Status', tally(cases.map((c) => OPERATIONAL_LABELS[operationalState(c)]))],
          ['Department', tally(cases.map((c) => c.department_name))],
          ['Area', tally(cases.map((c) => c.area_label ?? 'Not recorded'))],
          ['With an incident', cases.filter((c) => c.incident_count).length],
        ]} />
        <ul className="mt-3 max-h-80 divide-y divide-[var(--ls-divider)] overflow-y-auto border-t border-[var(--ls-divider)]">
          {cases.map((c) => (
            <li key={c.grievance_id} className="flex items-center justify-between gap-2 py-2">
              <button type="button" onClick={() => onOpen(c.grievance_id)} className="text-left text-xs font-semibold text-[var(--ls-brand)] hover:underline">{c.tracking_ref}</button>
              <SmallButton aria-label={`Remove ${c.tracking_ref}`} onClick={() => onRemove(c.grievance_id)}>Remove</SmallButton>
            </li>
          ))}
        </ul>
      </>
    ) : <Empty>Choose grievances in the city to compare them.</Empty>}
  </Panel>
)

/** Cases that have no pin on the map in view, with the reason. They are never given a made-up place. */
export const ElsewherePanel: React.FC<{ cases: CityCase[]; map: CityMap; located?: LocatedCases; onSelect: (id: string) => void }> = ({ cases, map, located = NONE_LOCATED, onSelect }) => {
  const groups: [string, CityCase[]][] = [
    ...MAPS.filter((m) => m !== map).map((m): [string, CityCase[]] => [`On another map: ${m.name}`, cases.filter((c) => mapOf(c, located) === m)]),
    ['Exact place is outside every map', cases.filter((c) => c.position && !mapOf(c))],
    ['Address is outside every map', cases.filter((c) => located.has(c.grievance_id) && !mapOf(c, located))],
    ['Only an area name was given', cases.filter((c) => !c.position && c.area_label && !located.has(c.grievance_id))],
    ['Place not given or hidden', cases.filter((c) => !c.position && !c.area_label)],
  ]
  const shown = groups.filter(([, list]) => list.length)
  const total = shown.reduce((n, [, list]) => n + list.length, 0)
  if (!total) return null
  return (
    <Panel title={`Not on this map (${total})`} note="Their place is elsewhere or not known.">
      <div className="space-y-2">
        {shown.map(([label, list]) => (
          <details key={label} className="rounded-[var(--ls-radius-control)] border border-[var(--ls-divider)] px-3 py-2">
            <summary className="cursor-pointer text-xs font-semibold text-[var(--ls-ink)]">{label} ({list.length})</summary>
            <ul className="mt-2 max-h-56 divide-y divide-[var(--ls-divider)] overflow-y-auto">
              {list.slice(0, 60).map((c) => (
                <li key={c.grievance_id}>
                  <button type="button" onClick={() => onSelect(c.grievance_id)} className="w-full py-1.5 text-left text-xs hover:bg-[var(--ls-hover)]">
                    <span className="font-semibold text-[var(--ls-ink)]">{c.tracking_ref}</span>
                    <span className="block text-[var(--ls-muted)]">{c.area_label ? shortArea(c.area_label) : c.department_name}</span>
                  </button>
                </li>
              ))}
            </ul>
          </details>
        ))}
      </div>
    </Panel>
  )
}

export const CaseList: React.FC<{ cases: CityCase[]; onSelect: (id: string) => void }> = ({ cases, onSelect }) =>
  cases.length ? (
    <ul className="mt-3 max-h-72 divide-y divide-[var(--ls-divider)] overflow-y-auto border-t border-[var(--ls-divider)]">
      {cases.map((c) => (
        <li key={c.grievance_id}>
          <button type="button" onClick={() => onSelect(c.grievance_id)} className="flex w-full items-center justify-between gap-2 px-1 py-2 text-left text-xs hover:bg-[var(--ls-hover)]">
            <span className="min-w-0">
              <span className="block font-semibold text-[var(--ls-ink)]">{c.tracking_ref}</span>
              <span className="block truncate text-[var(--ls-muted)]">{INFRA_LABELS[infraFor(c.category_name)]}, {OPERATIONAL_LABELS[operationalState(c)].toLowerCase()}</span>
            </span>
            <StatusBadge size="sm" tone={SEVERITY_TONE[c.priority] ?? 'neutral'} label={humanize(c.priority)} />
          </button>
        </li>
      ))}
    </ul>
  ) : null

/** The nine stages. A stage without an event stays "Idle"; nothing is inferred. */
export const LifecycleBar: React.FC<{
  states: Record<StationId, StationRuntimeState>
  selected: StationId | null
  onSelect: (id: StationId) => void
}> = ({ states, selected, onSelect }) => {
  const detail = selected ? states[selected] : null
  return (
    <div>
      <ol className="grid grid-cols-3 gap-y-3 sm:grid-cols-5 xl:grid-cols-9">
        {WORKFLOW_STATIONS.map(({ id, order, label, shortLabel }) => {
          const { state, eventCount } = states[id]
          const visual = STATE_VISUALS[state]
          return (
            <li key={id} className="relative">
              {order > 1 ? <span aria-hidden="true" className={`absolute right-1/2 top-4 hidden h-0.5 w-full xl:block ${state === 'idle' ? 'bg-[var(--ls-divider)]' : 'bg-[var(--ls-brand)]'}`} /> : null}
              <button
                type="button"
                onClick={() => onSelect(id)}
                aria-pressed={selected === id}
                aria-label={`${label}: ${visual.label}, ${eventCount} events`}
                className="relative z-10 flex w-full flex-col items-center gap-1 rounded-[var(--ls-radius-control)] pb-1 text-center"
              >
                <span className={`flex h-8 w-8 items-center justify-center rounded-full border bg-[var(--ls-surface)] text-xs font-bold ${visual.badgeClass} ${selected === id ? 'outline-2 outline-offset-2 outline-[var(--ls-brand)]' : ''}`}>{state === 'idle' ? order : visual.icon}</span>
                <span className="text-[11px] font-medium text-[var(--ls-ink)]">{shortLabel}</span>
                <span className="text-[10px] text-[var(--ls-muted)]">{visual.label}</span>
              </button>
            </li>
          )
        })}
      </ol>
      {detail ? (
        <p className="mt-3 rounded-[var(--ls-radius-control)] bg-[var(--ls-surface-subtle)] px-3 py-2 text-xs text-[var(--ls-ink-secondary)]">
          <strong className="text-[var(--ls-ink)]">{detail.meta.label}.</strong> {detail.eventCount ? `${detail.eventCount} recorded event${detail.eventCount === 1 ? '' : 's'}, the last ` : 'No event is recorded for this stage.'}
          {detail.lastEventAt ? <><Age at={detail.lastEventAt} />. {humanize(detail.events.at(-1)?.event_type ?? '')}.</> : null}
          {detail.deliveryStatus ? ` Delivery: ${humanize(detail.deliveryStatus)}.` : ''}
          {detail.contractorResponse ? ` Reply: ${humanize(detail.contractorResponse)}.` : ''}
        </p>
      ) : null}
    </div>
  )
}
