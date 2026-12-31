import React from 'react'
import { StatusBadge, type BadgeTone } from '../../../components/ui'
import type { SyncStatus } from './operationsApi'
import { INFRA_LABELS, OPERATIONAL_LABELS, operationalState, type PlacedCase } from './cityModel'
import { formatAge, humanize, PRIORITY_COLORS } from './format'

const SYNC: Record<SyncStatus, { tone: BadgeTone; label: string }> = {
  live: { tone: 'success', label: 'Live' },
  delayed: { tone: 'warning', label: 'Delayed' },
  stale: { tone: 'warning', label: 'Stale' },
  unavailable: { tone: 'neutral', label: 'Unavailable' },
  failed: { tone: 'danger', label: 'Failed' },
}

export const SyncBadge: React.FC<{ status: SyncStatus }> = ({ status }) => (
  <StatusBadge size="sm" tone={SYNC[status].tone} label={SYNC[status].label} />
)

export const Panel: React.FC<{ title: string; note?: React.ReactNode; action?: React.ReactNode; children: React.ReactNode; className?: string }> = ({
  title, note, action, children, className = '',
}) => (
  <section aria-label={title} className={`rounded-[var(--ls-radius-panel)] border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-4 ${className}`}>
    <header className="mb-3 flex flex-wrap items-start justify-between gap-2">
      <div className="min-w-0">
        <h2 className="text-sm font-semibold text-[var(--ls-ink)]">{title}</h2>
        {note ? <p className="mt-0.5 text-xs text-[var(--ls-muted)]">{note}</p> : null}
      </div>
      {action}
    </header>
    {children}
  </section>
)

export const Facts: React.FC<{ rows: [string, React.ReactNode][] }> = ({ rows }) => (
  <dl className="grid grid-cols-[minmax(0,2fr)_minmax(0,3fr)] gap-x-3 gap-y-1.5 text-xs">
    {rows.map(([label, value]) => (
      <React.Fragment key={label}>
        <dt className="text-[var(--ls-muted)]">{label}</dt>
        <dd className="min-w-0 break-words font-medium text-[var(--ls-ink)]">{value ?? 'Not recorded'}</dd>
      </React.Fragment>
    ))}
  </dl>
)

export const Empty: React.FC<{ children: React.ReactNode }> = ({ children }) => (
  <p className="rounded-[var(--ls-radius-control)] border border-dashed border-[var(--ls-divider)] p-3 text-xs text-[var(--ls-muted)]">{children}</p>
)

export const Age: React.FC<{ at: string | null | undefined; missing?: string }> = ({ at, missing = 'Not recorded' }) =>
  at ? <time dateTime={at} title={new Date(at).toLocaleString()}>{formatAge(at)}</time> : <>{missing}</>

export const SmallButton: React.FC<React.ButtonHTMLAttributes<HTMLButtonElement> & { pressed?: boolean }> = ({
  pressed, className = '', type = 'button', ...props
}) => (
  <button
    type={type}
    aria-pressed={pressed}
    className={`inline-flex min-h-8 items-center justify-center gap-1.5 rounded-[var(--ls-radius-control)] border px-2.5 text-xs font-medium transition-colors disabled:cursor-not-allowed disabled:opacity-50 ${
      pressed
        ? 'border-[var(--ls-brand)] bg-[var(--ls-brand)] text-[var(--ls-on-brand)]'
        : 'border-[var(--ls-divider)] bg-[var(--ls-surface)] text-[var(--ls-ink)] hover:bg-[var(--ls-hover)]'
    } ${className}`}
    {...props}
  />
)

export const Unavailable: React.FC<{ sources: string[] }> = ({ sources }) =>
  sources.length ? (
    <p role="status" className="mb-3 rounded-[var(--ls-radius-control)] border border-[var(--ls-state-warning-border)] bg-[var(--ls-state-warning-bg)] px-3 py-2 text-xs text-[var(--ls-state-warning-fg)]">
      Not readable for your account or right now: {sources.map(humanize).join(', ')}. Missing records are not shown as zero.
    </p>
  ) : null

/** The issues that share one marker on a map. `add` is set when the person holds Shift or Ctrl. */
export const IssueList: React.FC<{
  items: Pick<PlacedCase, 'record' | 'infra'>[]
  isPressed: (id: string) => boolean
  onPick: (id: string, add: boolean) => void
}> = ({ items, isPressed, onPick }) => (
  <ul className="max-h-64 space-y-1 overflow-y-auto">
    {items.map(({ record, infra }) => (
      <li key={record.grievance_id}>
        <button
          type="button"
          aria-pressed={isPressed(record.grievance_id)}
          className="flex w-full items-start gap-2 rounded px-2 py-1.5 text-left text-xs text-[var(--ls-ink)] hover:bg-[var(--ls-hover)] aria-pressed:bg-[var(--ls-hover)]"
          onClick={(e) => onPick(record.grievance_id, e.shiftKey || e.ctrlKey || e.metaKey)}
        >
          <span aria-hidden="true" className="mt-1 h-2.5 w-2.5 shrink-0 rounded-full" style={{ background: PRIORITY_COLORS[record.priority] }} />
          <span className="min-w-0">
            <span className="block truncate font-semibold">{record.title}</span>
            <span className="block text-[var(--ls-ink-secondary)]">{record.tracking_ref} · {record.priority.toLowerCase()} · {OPERATIONAL_LABELS[operationalState(record)]}</span>
            <span className="sr-only">{INFRA_LABELS[infra]}</span>
          </span>
        </button>
      </li>
    ))}
  </ul>
)
