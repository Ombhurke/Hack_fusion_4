import React, { useEffect, useRef, useState } from 'react'
import { Button, FormField, Input, Select, StatusBadge, type BadgeTone } from '../../../components/ui'
import { NO_EXPLORER_FILTERS, toQuery, type ExplorerFilters } from './explorerFilters'
import { formatDuration, formatTime, humanize, SEVERITY_TONE } from './format'
import {
  EVENT_CATEGORIES, fetchTimeline, type Execution, type OperationsEvent,
} from './operationsApi'
import { Age, Empty, Facts, Panel, Unavailable } from './parts'

const STAGE_TONE: Record<string, BadgeTone> = { recorded: 'success', in_progress: 'info', failed: 'danger', no_record: 'neutral' }
const RESULT_TONE: Record<string, BadgeTone> = {
  succeeded: 'success', completed: 'success', failed: 'danger', denied: 'danger', dead_letter: 'danger', uncertain: 'warning', started: 'info',
}

export const EventRow: React.FC<{ event: OperationsEvent; onSelectCase?: (id: string) => void; current?: boolean }> = ({ event: e, onSelectCase, current }) => {
  const [open, setOpen] = useState(false)
  return (
    <li aria-current={current ? 'step' : undefined} className={`px-3 py-2 text-xs ${current ? 'bg-[var(--ls-selected)]' : ''}`}>
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <span className="font-semibold text-[var(--ls-ink)]">{humanize(e.event_type)}</span>
          <span className="block text-[var(--ls-muted)]">
            {humanize(e.category)}{e.status ? `, ${humanize(e.status).toLowerCase()}` : ''}
            {e.tracking_ref ? <>, {onSelectCase && e.grievance_id ? (
              <button type="button" onClick={() => onSelectCase(e.grievance_id)} className="font-medium text-[var(--ls-brand)] hover:underline">{e.tracking_ref}</button>
            ) : e.tracking_ref}</> : null}
          </span>
        </div>
        <div className="flex shrink-0 items-center gap-2">
          {e.severity ? <StatusBadge size="sm" tone={SEVERITY_TONE[e.severity]} label={humanize(e.severity)} /> : null}
          <time dateTime={e.occurred_at} className="tabular-nums text-[var(--ls-muted)]">{formatTime(e.occurred_at)}</time>
          <button type="button" aria-expanded={open} aria-label={`${open ? 'Hide' : 'Show'} details of ${humanize(e.event_type)}`} onClick={() => setOpen((v) => !v)} className="min-h-6 font-semibold text-[var(--ls-brand)] hover:underline">{open ? 'Hide' : 'Details'}</button>
        </div>
      </div>
      {open ? (
        <div className="mt-2 rounded-[var(--ls-radius-control)] border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-3">
          <Facts rows={[
            ['Event type', e.event_type],
            ['Event ID', e.event_id],
            ['Correlation ID', e.correlation_id],
            ['Workflow', e.workflow_id],
            ['Work order', e.work_order_id],
            ['Delivery', e.delivery_status ? humanize(e.delivery_status) : null],
            ['Contractor reply', e.contractor_response ? humanize(e.contractor_response) : null],
            ['Source', humanize(e.source_table)],
            ...Object.entries(e.payload ?? {}).filter(([, v]) => v !== null && v !== '').map(([k, v]): [string, string] => [humanize(k), typeof v === 'object' ? JSON.stringify(v) : String(v)]),
          ]} />
        </div>
      ) : null}
    </li>
  )
}

export const ExecutionDetail: React.FC<{ execution: Execution }> = ({ execution: x }) => (
  <div className="space-y-4">
    <Panel title={`Stages of ${x.tracking_ref}`} note={x.history_truncated ? 'Older history is not loaded, so early stages may be missing.' : 'A stage without a recorded event says so.'}>
      <Unavailable sources={x.unavailable_sources} />
      <ol className="grid gap-x-6 gap-y-2 sm:grid-cols-2 xl:grid-cols-1">
        {x.stages.map((s) => (
          <li key={s.key} className="flex items-center justify-between gap-2 text-xs">
            <span className="text-[var(--ls-ink)]">{s.order}. {s.label}</span>
            <span className="flex items-center gap-2 text-[var(--ls-muted)]">
              {s.last_at ? <Age at={s.last_at} /> : null}
              <StatusBadge size="sm" tone={STAGE_TONE[s.state]} label={s.state === 'no_record' ? 'No record' : humanize(s.state)} />
            </span>
          </li>
        ))}
      </ol>
    </Panel>
    <Panel title="Execution traces" note="Redacted. Model reasoning is never stored or shown.">
      {x.traces.length ? <ul className="space-y-2">{x.traces.map((t) => (
        <li key={`${t.kind}${t.execution_id}`}>
          <details className="rounded-[var(--ls-radius-control)] border border-[var(--ls-divider)] p-2.5 text-xs">
            <summary className="cursor-pointer">
              <span className="font-semibold text-[var(--ls-ink)]">{t.employee_name ?? humanize(t.event_type)}</span>
              <span className="text-[var(--ls-muted)]">, {formatDuration(t.duration_ms)}, </span>
              <StatusBadge size="sm" tone={RESULT_TONE[t.result.toLowerCase()] ?? 'neutral'} label={humanize(t.result)} />
            </summary>
            <div className="mt-2"><Facts rows={[
              ['Execution ID', t.execution_id], ['Workflow', t.workflow_id], ['Department', t.department_name], ['Type', humanize(t.event_type)],
              ['Tools', t.tool_names.length ? t.tool_names.join(', ') : 'None'], ['Started', <Age at={t.started_at} />], ['Completed', <Age at={t.completed_at} missing="Not completed" />],
              ['Retries', t.retry_count], ['Error', [t.error_code, t.error_detail].filter(Boolean).join(': ') || 'None'], ['Correlation ID', t.correlation_id], ['Authorisation', t.authorization_context],
            ]} /></div>
          </details>
        </li>
      ))}</ul> : <Empty>No execution is recorded.</Empty>}
    </Panel>
    <Panel title="Tool receipts">
      {x.receipts.length ? <ul className="space-y-2">{x.receipts.map((r) => (
        <li key={`${r.execution_id}${r.call_id}`}>
          <details className="rounded-[var(--ls-radius-control)] border border-[var(--ls-divider)] p-2.5 text-xs">
            <summary className="cursor-pointer">
              <span className="font-semibold text-[var(--ls-ink)]">{humanize(r.tool_name)}</span>
              <span className="text-[var(--ls-muted)]">, {r.operation_category === 'read_only' ? 'read only' : 'changes state'}, </span>
              <StatusBadge size="sm" tone={RESULT_TONE[r.result_status]} label={humanize(r.result_status)} />
            </summary>
            <div className="mt-2"><Facts rows={[
              ['Execution ID', r.execution_id], ['Call ID', r.call_id], ['Invoked', <Age at={r.invoked_at} />], ['Result', <Age at={r.result_at} missing="No result recorded" />],
              ['Error', r.error_detail ?? 'None'], ['Retry history', r.retry_history.length ? r.retry_history.join(', ') : 'None recorded'], ['Authorisation', r.authorization_status],
            ]} /></div>
          </details>
        </li>
      ))}</ul> : <Empty>No tool call is recorded.</Empty>}
    </Panel>
  </div>
)

export const ExecutionExplorer: React.FC<{
  filters: ExplorerFilters
  onFilters: (f: ExplorerFilters) => void
  departments: { id: string; name: string }[]
  /** Changes when the live feed receives an event, so the first page stays current. */
  version: string
  execution: Execution | null
  onSelectCase: (id: string) => void
}> = ({ filters, onFilters, departments, version, execution, onSelectCase }) => {
  const [events, setEvents] = useState<OperationsEvent[]>([])
  const [next, setNext] = useState<string | null>(null)
  const [missing, setMissing] = useState<string[]>([])
  const [error, setError] = useState<string | null>(null)
  const [loading, setLoading] = useState(true)
  const paged = useRef(false)
  const key = JSON.stringify(filters)

  useEffect(() => { paged.current = false }, [key])
  useEffect(() => {
    if (paged.current) return
    const controller = new AbortController()
    // Typing in a filter should not send a request for every letter.
    const timer = window.setTimeout(() => {
      setLoading(true)
      fetchTimeline({ ...toQuery(JSON.parse(key) as ExplorerFilters), limit: 100 }, controller.signal)
        .then((page) => { setEvents(page.events); setNext(page.has_more ? page.next_cursor : null); setMissing(page.unavailable_sources); setError(null) })
        .catch((e: unknown) => { if (!controller.signal.aborted) { setEvents([]); setNext(null); setError(e instanceof Error ? e.message : 'The timeline could not be loaded.') } })
        .finally(() => { if (!controller.signal.aborted) setLoading(false) })
    }, 300)
    return () => { window.clearTimeout(timer); controller.abort() }
  }, [key, version])

  const older = async () => {
    if (!next) return
    paged.current = true
    setLoading(true)
    try {
      const page = await fetchTimeline({ ...toQuery(filters), before: next, limit: 100 })
      setEvents((old) => [...old, ...page.events.filter((e) => !old.some((o) => o.event_id === e.event_id))])
      setNext(page.has_more ? page.next_cursor : null)
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Older events could not be loaded.')
    } finally {
      setLoading(false)
    }
  }

  const set = (name: keyof ExplorerFilters) => (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement>) => onFilters({ ...filters, [name]: e.target.value.trim() })
  const text = (name: keyof ExplorerFilters, label: string, type = 'text') => (
    <FormField label={label}>{(p) => <Input {...p} type={type} maxLength={120} value={filters[name]} onChange={set(name)} />}</FormField>
  )
  return (
    <div className="space-y-4">
      <Panel title="Filters" action={<Button size="sm" variant="ghost" onClick={() => onFilters(NO_EXPLORER_FILTERS)}>Clear</Button>}>
        <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-5">
          {text('grievance', 'Grievance reference')}
          <FormField label="Department">{(p) => <Select {...p} value={filters.department_id} onChange={set('department_id')}><option value="">All</option>{departments.map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}</Select>}</FormField>
          <FormField label="Kind">{(p) => <Select {...p} value={filters.category} onChange={set('category')}><option value="">All</option>{EVENT_CATEGORIES.map((c) => <option key={c} value={c}>{humanize(c)}</option>)}</Select>}</FormField>
          {text('event_type', 'Event type')}
          {text('status', 'Status')}
          <FormField label="Severity">{(p) => <Select {...p} value={filters.severity} onChange={set('severity')}><option value="">All</option>{['CRITICAL', 'HIGH', 'MEDIUM', 'LOW'].map((s) => <option key={s} value={s}>{humanize(s)}</option>)}</Select>}</FormField>
          {text('from', 'From', 'date')}
          {text('to', 'To', 'date')}
          {text('correlation_id', 'Correlation ID')}
          {text('workflow_id', 'Workflow ID')}
        </div>
      </Panel>
      <div className={execution ? 'grid gap-4 xl:grid-cols-2' : ''}>
        <Panel title="Activity timeline" note="Newest first. Includes Manager Agent incidents.">
          <Unavailable sources={missing} />
          {error ? <p role="alert" className="mb-2 text-xs text-[var(--ls-state-danger-fg)]">{error}</p> : null}
          {events.length ? <ul className="divide-y divide-[var(--ls-divider)] rounded-[var(--ls-radius-control)] border border-[var(--ls-divider)]">{events.map((e) => <EventRow key={e.event_id} event={e} onSelectCase={onSelectCase} />)}</ul>
            : error ? null : <Empty>{loading ? 'Loading events…' : 'No recorded event matches these filters.'}</Empty>}
          {next ? <div className="mt-3 text-center"><Button size="sm" loading={loading} onClick={() => void older()}>Load older events</Button></div> : null}
        </Panel>
        {execution ? <ExecutionDetail execution={execution} /> : null}
      </div>
    </div>
  )
}
