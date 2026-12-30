'use client'
import React, { useEffect, useState } from 'react'
import { Select } from '../../../components/ui'
import { humanize } from './format'
import { fetchCosts, fetchMetrics, OperationsApiError, type AnalyticMetric, type CostReport, type MetricsReport } from './operationsApi'
import { Empty, Panel, Unavailable } from './parts'

const UNITS: Record<AnalyticMetric['unit'], string> = { percent: '%', hours: ' h', minutes: ' min', count: '', per_run: ' per run' }

const CostPanel: React.FC<{ days: number }> = ({ days }) => {
  const [report, setReport] = useState<CostReport | null>(null)
  const [problem, setProblem] = useState<string | null>(null)
  useEffect(() => {
    const controller = new AbortController()
    fetchCosts(days, controller.signal)
      .then((r) => { setReport(r); setProblem(null) })
      .catch((e: unknown) => {
        if (controller.signal.aborted) return
        setReport(null)
        setProblem(e instanceof OperationsApiError && e.status === 403 ? 'Provider usage covers the whole platform, so only a platform administrator can see it.' : e instanceof Error ? e.message : 'Usage could not be loaded.')
      })
    return () => controller.abort()
  }, [days])
  const amount = (value: number, unit: string) => (unit === 'usd' ? `${value.toFixed(2)} USD` : `${value.toLocaleString('en-IN')} ${unit}`)
  return (
    <Panel title="Provider usage and cost" note="Recorded usage only. A price that no provider reported is not estimated.">
      <Unavailable sources={report?.unavailable_sources ?? []} />
      {report?.items.length ? (
        <ul className="divide-y divide-[var(--ls-divider)]">{report.items.map((c) => (
          <li key={c.key} className="flex items-start justify-between gap-4 py-2 text-sm">
            <span><span className="block font-medium text-[var(--ls-ink)]">{c.label}</span><span className="text-xs text-[var(--ls-muted)]">{c.note}</span></span>
            <span className="shrink-0 text-right font-semibold tabular-nums text-[var(--ls-ink)]">{c.value === null ? 'No price reported' : amount(c.value, c.unit)}
              {c.limit ? <span className="block text-xs font-normal text-[var(--ls-muted)]">limit {amount(c.limit, c.unit)}</span> : null}</span>
          </li>
        ))}</ul>
      ) : <Empty>{problem ?? (report ? 'No usage is recorded in this period.' : 'Loading usage…')}</Empty>}
    </Panel>
  )
}

export const MetricsPanel: React.FC = () => {
  const [days, setDays] = useState(30)
  const [report, setReport] = useState<MetricsReport | null>(null)
  const [error, setError] = useState<string | null>(null)
  useEffect(() => {
    const controller = new AbortController()
    fetchMetrics(days, controller.signal)
      .then((r) => { setReport(r); setError(null) })
      .catch((e: unknown) => { if (!controller.signal.aborted) setError(e instanceof Error ? e.message : 'Metrics could not be loaded.') })
    return () => controller.abort()
  }, [days])

  const day = (iso: string) => new Date(iso).toLocaleDateString('en-IN', { day: '2-digit', month: 'short', year: 'numeric' })
  return (
    <div className="space-y-4">
    <Panel
      title="Operational metrics"
      note={report ? `${day(report.period_start)} to ${day(report.period_end)}. Each figure shows how many records it is based on.` : undefined}
      action={<div className="w-40"><Select aria-label="Period" value={days} onChange={(e) => setDays(Number(e.target.value))}>{[7, 30, 90, 365].map((d) => <option key={d} value={d}>Last {d} days</option>)}</Select></div>}
    >
      {error ? <p role="alert" className="mb-3 text-xs text-[var(--ls-state-danger-fg)]">{error}</p> : null}
      <Unavailable sources={report?.unavailable_sources ?? []} />
      {!report ? <Empty>{error ? 'No figures to show.' : 'Loading metrics…'}</Empty> : (
        <div className="overflow-x-auto">
          <table className="w-full min-w-[640px] text-left text-sm">
            <thead><tr className="border-b border-[var(--ls-divider)] text-xs text-[var(--ls-muted)]"><th className="py-2 pr-4 font-medium">Metric</th><th className="py-2 pr-4 text-right font-medium">Value</th><th className="py-2 pr-4 font-medium">Based on</th><th className="py-2 font-medium">Note</th></tr></thead>
            <tbody>
              {report.metrics.map((m) => (
                <tr key={m.key} className="border-b border-[var(--ls-divider)] align-top last:border-0">
                  <th scope="row" className="py-2.5 pr-4 font-medium text-[var(--ls-ink)]">{m.label}
                    {m.breakdown.length ? <details className="mt-1 text-xs font-normal"><summary className="cursor-pointer text-[var(--ls-brand)]">Breakdown</summary>
                      <ul className="mt-1 space-y-0.5 text-[var(--ls-ink-secondary)]">{m.breakdown.map((row, i) => <li key={i}>{Object.entries(row).filter(([k]) => !k.endsWith('_id')).map(([k, v]) => `${humanize(k)}: ${String(v ?? 'none')}`).join(', ')}</li>)}</ul></details> : null}
                  </th>
                  <td className="py-2.5 pr-4 text-right font-semibold tabular-nums text-[var(--ls-ink)]">{m.value === null ? 'No data' : `${m.value}${UNITS[m.unit]}`}</td>
                  <td className="py-2.5 pr-4 text-xs text-[var(--ls-ink-secondary)]">{m.denominator} {m.denominator_label}</td>
                  <td className="py-2.5 text-xs text-[var(--ls-muted)]">{m.note}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Panel>
    <CostPanel days={days} />
    </div>
  )
}
