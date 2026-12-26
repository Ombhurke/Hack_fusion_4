/** B08 read-only recurrence watch and asset history panel (candidate-only, zero mutation). */

export interface RecurrenceCandidateView {
  id: string
  assetOrSegmentId: string
  classification:
    | 'possible_recurrence'
    | 'adjacent_defect'
    | 'location_unavailable_manual_review'
    | 'expired_watch_ignored'
    | 'different_category'
  priorResolutionId: string
  occurredAtIso: string
}

export interface RecurrenceWatchPanelProps {
  watchId: string
  assetOrSegmentId: string
  expiresAtIso: string
  active: boolean
  candidates: readonly RecurrenceCandidateView[]
}

export function RecurrenceWatchPanel({
  watchId,
  assetOrSegmentId,
  expiresAtIso,
  active,
  candidates,
}: RecurrenceWatchPanelProps) {
  return (
    <section
      aria-label="Recurrence watch and asset history"
      className="space-y-3 rounded-lg border border-slate-200 bg-white p-4 text-sm text-slate-900"
    >
      <header className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-200 pb-2">
        <div>
          <h3 className="text-sm font-medium text-slate-900">Recurrence watch</h3>
          <p className="font-mono text-[11px] text-slate-500">
            {watchId} · {assetOrSegmentId} · expires {expiresAtIso}
          </p>
        </div>
        <span className="rounded border border-slate-300 bg-slate-50 px-2 py-0.5 text-xs font-medium text-slate-700">
          {active ? 'Active read-only' : 'Expired'}
        </span>
      </header>

      {candidates.length === 0 ? (
        <p className="text-xs text-slate-600">No qualifying recurrence candidates recorded.</p>
      ) : (
        <ul className="space-y-2 text-xs">
          {candidates.map((c) => (
            <li key={c.id} className="rounded border border-slate-200 p-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span className="font-mono font-medium">{c.assetOrSegmentId}</span>
                <span className="rounded border border-slate-300 px-1.5 py-0.5 text-[11px] text-slate-700">
                  {c.classification}
                </span>
              </div>
              <p className="mt-1 text-slate-500">
                Prior resolution {c.priorResolutionId} · {c.occurredAtIso}
              </p>
            </li>
          ))}
        </ul>
      )}

      <p className="text-[11px] text-slate-500">
        Prior official status preserved. Candidate signals never trigger automatic reopening or assign fault.
      </p>
    </section>
  )
}
