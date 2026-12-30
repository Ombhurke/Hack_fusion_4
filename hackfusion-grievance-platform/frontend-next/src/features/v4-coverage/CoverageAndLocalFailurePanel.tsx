/** B06 response coverage and localized branch failure panel (read-only counters). */

export interface CoverageAndLocalFailurePanelProps {
  cycleId: string
  evidenceVersion: number
  eligibleCount: number
  respondedCount: number
  confirmedCount: number
  partialCount: number
  deniedCount: number
  unsureCount: number
  timedOutCount: number
  unreachableCount: number
  unresolvedSegments: readonly string[]
  followupProposals: readonly string[]
}

export function CoverageAndLocalFailurePanel({
  cycleId,
  evidenceVersion,
  eligibleCount,
  respondedCount,
  confirmedCount,
  partialCount,
  deniedCount,
  unsureCount,
  timedOutCount,
  unreachableCount,
  unresolvedSegments,
  followupProposals,
}: CoverageAndLocalFailurePanelProps) {
  const ratioLabel =
    eligibleCount > 0 ? `${respondedCount}/${eligibleCount}` : 'Unavailable (empty cohort)'

  return (
    <section
      aria-label="Response coverage and localized failures"
      className="space-y-3 rounded-lg border border-slate-200 bg-white p-4 text-sm text-slate-900"
    >
      <header className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-200 pb-2">
        <div>
          <h3 className="text-sm font-medium text-slate-900">Response coverage</h3>
          <p className="font-mono text-[11px] text-slate-500">
            {cycleId} · ev v{evidenceVersion} · Read-only counters
          </p>
        </div>
        <span className="rounded border border-slate-300 bg-slate-50 px-2 py-0.5 font-mono text-xs font-medium text-slate-800">
          {ratioLabel}
        </span>
      </header>

      <dl className="grid grid-cols-2 gap-2 text-xs sm:grid-cols-3 md:grid-cols-6">
        <div className="rounded border border-slate-200 p-2">
          <dt className="text-slate-500">Confirmed</dt>
          <dd className="font-mono font-medium">{confirmedCount}</dd>
        </div>
        <div className="rounded border border-slate-200 p-2">
          <dt className="text-slate-500">Partial</dt>
          <dd className="font-mono font-medium">{partialCount}</dd>
        </div>
        <div className="rounded border border-slate-200 p-2">
          <dt className="text-slate-500">Denied</dt>
          <dd className="font-mono font-medium text-amber-900">{deniedCount}</dd>
        </div>
        <div className="rounded border border-slate-200 p-2">
          <dt className="text-slate-500">Unsure</dt>
          <dd className="font-mono font-medium">{unsureCount}</dd>
        </div>
        <div className="rounded border border-slate-200 p-2">
          <dt className="text-slate-500">Timed out</dt>
          <dd className="font-mono font-medium">{timedOutCount}</dd>
        </div>
        <div className="rounded border border-slate-200 p-2">
          <dt className="text-slate-500">Unreachable</dt>
          <dd className="font-mono font-medium">{unreachableCount}</dd>
        </div>
      </dl>

      {unresolvedSegments.length > 0 ? (
        <div className="rounded border border-amber-300 bg-amber-50 p-3 text-xs text-amber-950">
          <p className="font-medium">
            Localized failure segments: {unresolvedSegments.join(', ')}
          </p>
          <ul className="mt-1 space-y-1">
            {followupProposals.map((p) => (
              <li key={p}>{p}</li>
            ))}
          </ul>
        </div>
      ) : null}

      <p className="text-[11px] text-slate-500">
        Silence is never counted as agreement, and counters never mutate official case status.
      </p>
    </section>
  )
}
