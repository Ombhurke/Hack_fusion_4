const asPercent = new Intl.NumberFormat('en-IN', {
  style: 'percent',
  maximumFractionDigits: 1,
})

interface ModelConfidenceProps {
  value?: number | null
  label?: string
}

/** Render only a server-attributed score. A missing prediction is different from zero. */
export function ModelConfidence({ value, label }: ModelConfidenceProps) {
  if (typeof value !== 'number' || !Number.isFinite(value) || value < 0 || value > 1) {
    return (
      <span className="text-[var(--ls-muted)]" title="No model score available">
        <span aria-hidden="true">—</span>
        <span className="sr-only">No model score available</span>
      </span>
    )
  }

  return (
    <span
      className="inline-flex items-center gap-2 whitespace-nowrap text-xs text-[var(--ls-ink)]"
      title="Confidence reported by the model for this prediction"
    >
      {label && <span className="text-[var(--ls-muted)]">{label}</span>}
      <span
        aria-hidden="true"
        className="h-1.5 w-12 overflow-hidden rounded-full bg-[var(--ls-divider)]"
      >
        <span
          className="block h-full rounded-full bg-[var(--ls-brand)]"
          style={{ width: `${value * 100}%` }}
        />
      </span>
      <strong className="font-semibold tabular-nums">{asPercent.format(value)}</strong>
    </span>
  )
}
