import React, { useState } from 'react'
import type { OfficerQueueCaseCardItem } from '../../types/officer'
import { useCaseDate } from './caseDates'

const LONG_TEXT = 280

/** The complaint in a few lines, then the facts an officer needs. Nothing is left out: long text opens in place. */
export const CaseSummary: React.FC<{
  item: OfficerQueueCaseCardItem
  aiSummary?: string | null
  requestedOutcome?: string | null
  incidentDate?: string | null
  referenceNumber?: string | null
  reviewReason?: string | null
}> = ({ item, aiSummary, requestedOutcome, incidentDate, referenceNumber, reviewReason }) => {
  const [open, setOpen] = useState(false)
  const date = useCaseDate()
  const short = aiSummary?.trim()
  const full = item.public_summary || 'No description was given.'
  const long = Boolean(short) || full.length > LONG_TEXT
  const facts: [string, string][] = [
    ['Location', [item.locality, item.taluka_name].filter(Boolean).join(', ') || 'Not given'],
    ['Department', item.department_name],
    ['Category', [item.category_name, item.subcategory].filter(Boolean).join(', ')],
    ['Reported', date(item.created_at)],
    ...(incidentDate ? ([['Happened on', incidentDate]] as [string, string][]) : []),
    ...(referenceNumber ? ([['Citizen reference', referenceNumber]] as [string, string][]) : []),
  ]
  return (
    <section aria-label="Complaint summary" className="space-y-4 rounded-lg border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-5">
      <div>
        <h3 className="text-sm font-semibold text-[var(--ls-muted)]">Complaint{short ? ' (AI summary)' : ''}</h3>
        <p
          translate="no"
          data-private-content="true"
          className={`notranslate mt-1 max-w-[75ch] text-base leading-relaxed text-[var(--ls-ink)] ${!short && long && !open ? 'line-clamp-3' : ''}`}
        >
          {short || full}
        </p>
        {short && open ? (
          <p translate="no" data-private-content="true" className="notranslate mt-3 max-w-[75ch] whitespace-pre-wrap border-l-2 border-[var(--ls-divider)] pl-3 text-base leading-relaxed text-[var(--ls-ink-secondary)]">
            {full}
          </p>
        ) : null}
        {long ? (
          <button type="button" aria-expanded={open} onClick={() => setOpen((v) => !v)} className="mt-1.5 text-sm font-semibold text-[var(--ls-brand)] hover:underline">
            {open ? 'Show less' : 'Show the full complaint'}
          </button>
        ) : null}
      </div>
      {requestedOutcome ? (
        <p className="max-w-[75ch] text-base text-[var(--ls-ink)]"><span className="font-semibold">Citizen asks for:</span> {requestedOutcome}</p>
      ) : null}
      {reviewReason ? (
        <p className="rounded-md border border-[var(--ls-state-warning-border)] bg-[var(--ls-state-warning-bg)] px-3 py-2 text-sm text-[var(--ls-state-warning-fg)]"><span className="font-semibold">Why a person must check this:</span> {reviewReason}</p>
      ) : null}
      <dl className="grid grid-cols-1 gap-x-6 gap-y-3 border-t border-[var(--ls-divider)] pt-4 sm:grid-cols-2 lg:grid-cols-4">
        {facts.map(([label, value]) => (
          <div key={label} className="min-w-0">
            <dt className="text-sm text-[var(--ls-muted)]">{label}</dt>
            <dd className="break-words text-base font-medium text-[var(--ls-ink)]">{value}</dd>
          </div>
        ))}
      </dl>
    </section>
  )
}

/** A closed row with a plain title, so the page shows what exists without showing everything at once. */
export const CaseSection: React.FC<{ title: string; hint?: string; defaultOpen?: boolean; children: React.ReactNode }> = ({ title, hint, defaultOpen, children }) => (
  <details open={defaultOpen} className="group rounded-lg border border-[var(--ls-divider)] bg-[var(--ls-surface)]">
    <summary className="flex min-h-12 cursor-pointer list-none items-center justify-between gap-3 px-4 py-2.5 hover:bg-[var(--ls-hover)] [&::-webkit-details-marker]:hidden">
      <span className="min-w-0">
        <span className="block text-base font-semibold text-[var(--ls-ink)]">{title}</span>
        {hint ? <span className="block text-sm text-[var(--ls-muted)]">{hint}</span> : null}
      </span>
      <svg viewBox="0 0 20 20" className="h-5 w-5 shrink-0 text-[var(--ls-muted)] transition-transform group-open:rotate-180" fill="none" stroke="currentColor" strokeWidth={2} aria-hidden="true"><path d="m5 8 5 5 5-5" /></svg>
    </summary>
    <div className="border-t border-[var(--ls-divider)] p-4">{children}</div>
  </details>
)
