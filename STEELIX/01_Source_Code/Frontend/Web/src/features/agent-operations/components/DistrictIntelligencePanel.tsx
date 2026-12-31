import React from 'react'
import type { PredictiveIntelligenceResponse } from '../types'

interface DistrictIntelligencePanelProps {
  intelligence: PredictiveIntelligenceResponse | null
}

export const DistrictIntelligencePanel: React.FC<DistrictIntelligencePanelProps> = ({
  intelligence,
}) => {
  if (!intelligence || !intelligence.data_available) {
    return (
      <div className="rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface)] p-6 text-xs text-[var(--ls-muted)]">
        Historical district intelligence is currently unavailable or insufficient.
      </div>
    )
  }

  return (
    <section className="space-y-4">
      <div className="flex flex-wrap items-center gap-3 text-xs tabular-nums">
        <span className="rounded border border-[var(--ls-border)] bg-[var(--ls-surface)] px-2.5 py-1 text-[var(--ls-ink)]">
          Sample size: {intelligence.sample_size}
        </span>
        {intelligence.time_window ? (
          <span className="rounded border border-[var(--ls-border)] bg-[var(--ls-surface)] px-2.5 py-1 text-[var(--ls-ink)]">
            Window: {intelligence.time_window.from} to {intelligence.time_window.to}
          </span>
        ) : null}
        <span className="rounded border border-[var(--ls-border)] bg-[var(--ls-surface)] px-2.5 py-1 text-[var(--ls-muted)]">
          Min cell threshold: {intelligence.min_cell_threshold ?? 3}
        </span>
      </div>

      <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
        <div className="rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface)] p-4 space-y-2">
          <h3 className="text-xs font-semibold text-[var(--ls-ink)]">Recurring categories</h3>
          {intelligence.recurring_categories.length === 0 ? (
            <p className="text-xs text-[var(--ls-muted)]">No category meets the minimum threshold.</p>
          ) : (
            <ul className="divide-y divide-[var(--ls-border)] text-xs">
              {intelligence.recurring_categories.map((c) => (
                <li key={c.category_id} className="flex justify-between py-1.5 tabular-nums">
                  <span className="text-[var(--ls-ink)]">{c.category_id}</span>
                  <span className="font-medium text-[var(--ls-ink)]">{c.observed_frequency}</span>
                </li>
              ))}
            </ul>
          )}
        </div>

        <div className="rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface)] p-4 space-y-2">
          <h3 className="text-xs font-semibold text-[var(--ls-ink)]">
            Safe locality concentrations
          </h3>
          {intelligence.safe_locality_clusters.length === 0 ? (
            <p className="text-xs text-[var(--ls-muted)]">No locality cluster meets threshold.</p>
          ) : (
            <ul className="divide-y divide-[var(--ls-border)] text-xs">
              {intelligence.safe_locality_clusters.map((cl) => (
                <li
                  key={`${cl.department_code}-${cl.locality}`}
                  className="py-1.5 space-y-0.5 tabular-nums"
                >
                  <div className="flex justify-between">
                    <span className="font-medium text-[var(--ls-ink)]">
                      {cl.locality} ({cl.department_code})
                    </span>
                    <span className="text-[var(--ls-ink)]">{cl.observed_frequency}</span>
                  </div>
                  <p className="text-[11px] text-[var(--ls-muted)]">
                    {cl.recommended_next_investigation}
                  </p>
                </li>
              ))}
            </ul>
          )}
        </div>
      </div>

      <p className="text-[11px] text-[var(--ls-muted)]">{intelligence.limitations}</p>
    </section>
  )
}
