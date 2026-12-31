/** B07 independent review desk panel bound to C5 packet digest. */

import { useState } from 'react'

export type ReviewDeskDecision =
  | 'accept'
  | 'request_correction'
  | 'require_site_inspection'
  | 'escalate'

export interface IndependentReviewDeskPanelProps {
  packetId: string
  packetVersion: number
  packetDigest: string
  status: 'PENDING' | 'HOLD_NO_REVIEWER' | 'DECIDED' | 'FORMAL_ADJUDICATION' | 'STALE'
  blockers: readonly string[]
  priorFailedRepairs: number
  canSubmit: boolean
  onSubmitDecision?: (decision: ReviewDeskDecision, rationale: string) => void
}

export function IndependentReviewDeskPanel({
  packetId,
  packetVersion,
  packetDigest,
  status,
  blockers,
  priorFailedRepairs,
  canSubmit,
  onSubmitDecision,
}: IndependentReviewDeskPanelProps) {
  const [rationale, setRationale] = useState('')
  const actions: ReviewDeskDecision[] = [
    'accept',
    'request_correction',
    'require_site_inspection',
    'escalate',
  ]

  return (
    <section
      aria-label="Independent review desk"
      className="space-y-3 rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface)] p-4 text-sm text-[var(--ls-heading)]"
    >
      <header className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--ls-border)] pb-2">
        <div>
          <h3 className="text-sm font-medium text-[var(--ls-heading)]">Independent review desk</h3>
          <p className="font-mono text-[11px] text-[var(--ls-muted)]">
            {packetId} · v{packetVersion} · digest {packetDigest.slice(0, 12)}
          </p>
        </div>
        <span className="rounded border border-[var(--ls-border-strong)] bg-[var(--ls-surface-subtle)] px-2 py-0.5 text-xs font-medium text-[var(--ls-ink)]">
          {status}
        </span>
      </header>

      {status === 'HOLD_NO_REVIEWER' ? (
        <p role="alert" className="rounded border border-[var(--ls-state-warning-border)] bg-[var(--ls-state-warning-bg)] p-3 text-xs text-[var(--ls-state-warning-fg)]">
          No eligible non-conflicted independent reviewer available. Case held for independent action.
        </p>
      ) : null}

      {priorFailedRepairs >= 2 ? (
        <p role="alert" className="rounded border border-[var(--ls-state-danger-border)] bg-[var(--ls-state-danger-bg)] p-3 text-xs text-[var(--ls-state-danger-fg)]">
          Repeat failed repairs ({priorFailedRepairs}). Formal adjudication required; automatic retry stopped.
        </p>
      ) : null}

      {blockers.length > 0 ? (
        <ul className="space-y-1 text-xs text-[var(--ls-ink-secondary)]">
          {blockers.map((b) => (
            <li key={b} className="rounded border border-[var(--ls-border)] px-2 py-1 font-mono">
              {b}
            </li>
          ))}
        </ul>
      ) : null}

      {canSubmit && onSubmitDecision ? (
        <div className="space-y-2 border-t border-[var(--ls-border)] pt-3">
          <label className="block text-xs font-medium text-[var(--ls-ink-secondary)]">
            Review rationale
            <textarea
              value={rationale}
              onChange={(e) => setRationale(e.target.value)}
              rows={2}
              placeholder="Explain why evidence is accepted, returned, or escalated"
              className="mt-1 w-full rounded border border-[var(--ls-border-strong)] px-2.5 py-1.5 text-xs focus:border-[var(--ls-brand)] focus:outline-none focus:ring-1 focus:ring-[var(--ls-brand)]"
            />
          </label>
          <div className="flex flex-wrap gap-2">
            {actions.map((action) => (
              <button
                key={action}
                type="button"
                disabled={rationale.trim().length < 3}
                onClick={() => onSubmitDecision(action, rationale.trim())}
                className="rounded border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-2.5 py-1 text-xs font-medium text-[var(--ls-ink)] hover:bg-[var(--ls-surface-subtle)] focus:outline-none focus:ring-2 focus:ring-[var(--ls-brand)] disabled:opacity-45"
              >
                {action.replaceAll('_', ' ')}
              </button>
            ))}
          </div>
        </div>
      ) : null}

      <p className="text-[11px] text-[var(--ls-muted)]">
        A valid independent review alone cannot close a physical grievance.
      </p>
    </section>
  )
}
