'use client'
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
      className="space-y-3 rounded-lg border border-slate-200 bg-white p-4 text-sm text-slate-900"
    >
      <header className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-200 pb-2">
        <div>
          <h3 className="text-sm font-medium text-slate-900">Independent review desk</h3>
          <p className="font-mono text-[11px] text-slate-500">
            {packetId} · v{packetVersion} · digest {packetDigest.slice(0, 12)}
          </p>
        </div>
        <span className="rounded border border-slate-300 bg-slate-50 px-2 py-0.5 text-xs font-medium text-slate-800">
          {status}
        </span>
      </header>

      {status === 'HOLD_NO_REVIEWER' ? (
        <p role="alert" className="rounded border border-amber-300 bg-amber-50 p-3 text-xs text-amber-950">
          No eligible non-conflicted independent reviewer available. Case held for independent action.
        </p>
      ) : null}

      {priorFailedRepairs >= 2 ? (
        <p role="alert" className="rounded border border-red-200 bg-red-50 p-3 text-xs text-red-900">
          Repeat failed repairs ({priorFailedRepairs}). Formal adjudication required; automatic retry stopped.
        </p>
      ) : null}

      {blockers.length > 0 ? (
        <ul className="space-y-1 text-xs text-slate-700">
          {blockers.map((b) => (
            <li key={b} className="rounded border border-slate-200 px-2 py-1 font-mono">
              {b}
            </li>
          ))}
        </ul>
      ) : null}

      {canSubmit && onSubmitDecision ? (
        <div className="space-y-2 border-t border-slate-200 pt-3">
          <label className="block text-xs font-medium text-slate-700">
            Review rationale
            <textarea
              value={rationale}
              onChange={(e) => setRationale(e.target.value)}
              rows={2}
              placeholder="Explain why evidence is accepted, returned, or escalated"
              className="mt-1 w-full rounded border border-slate-300 px-2.5 py-1.5 text-xs focus:border-[#24586D] focus:outline-none focus:ring-1 focus:ring-[#24586D]"
            />
          </label>
          <div className="flex flex-wrap gap-2">
            {actions.map((action) => (
              <button
                key={action}
                type="button"
                disabled={rationale.trim().length < 3}
                onClick={() => onSubmitDecision(action, rationale.trim())}
                className="rounded border border-slate-300 bg-white px-2.5 py-1 text-xs font-medium text-slate-800 hover:bg-slate-50 focus:outline-none focus:ring-2 focus:ring-[#24586D] disabled:opacity-45"
              >
                {action.replaceAll('_', ' ')}
              </button>
            ))}
          </div>
        </div>
      ) : null}

      <p className="text-[11px] text-slate-500">
        A valid independent review alone cannot close a physical grievance.
      </p>
    </section>
  )
}
