import React, { useCallback, useEffect, useState } from 'react'
import { humanize } from './operations/format'
import { StatusBadge, type BadgeTone } from '../../components/ui'
import { useLocale } from '../../i18n/localeContextState'
import type { PriorityLevel } from '../../types/citizen'
import {
  fetchPriorityIntelligence,
  submitPriorityDecision,
  type PriorityIntelligenceResponse,
} from './group2Api'

export interface PriorityIntelligenceCardProps {
  grievanceRefOrId: string
  caseVersion?: number
  onPriorityUpdated?: () => void
}

function priorityTone(priority: string | null | undefined): BadgeTone {
  switch (priority) {
    case 'CRITICAL':
      return 'danger'
    case 'HIGH':
      return 'warning'
    case 'MEDIUM':
      return 'info'
    default:
      return 'neutral'
  }
}

export const PriorityIntelligenceCard: React.FC<PriorityIntelligenceCardProps> = ({
  grievanceRefOrId,
  caseVersion,
  onPriorityUpdated,
}) => {
  const { formatDateTime } = useLocale()
  const [data, setData] = useState<PriorityIntelligenceResponse | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)

  const [mode, setMode] = useState<'idle' | 'approve' | 'override'>('idle')
  const [overridePriority, setOverridePriority] = useState<PriorityLevel>('HIGH')
  const [explanation, setExplanation] = useState('')
  const [submitting, setSubmitting] = useState(false)
  const [feedback, setFeedback] = useState<{ kind: 'success' | 'error'; text: string } | null>(null)

  const loadIntelligence = useCallback(async () => {
    setLoading(true)
    setError(null)
    try {
      const res = await fetchPriorityIntelligence(grievanceRefOrId)
      if (!res || typeof res !== 'object' || !Array.isArray(res.contributing_factors)) {
        setData(null)
        return
      }
      setData({
        ...res,
        nearby_verified_assets: Array.isArray(res.nearby_verified_assets)
          ? res.nearby_verified_assets
          : [],
        decision_history: Array.isArray(res.decision_history) ? res.decision_history : [],
        data_availability: {
          coordinates_available: Boolean(res.data_availability?.coordinates_available),
          verified_public_assets_available: Boolean(
            res.data_availability?.verified_public_assets_available,
          ),
          affected_people_available: Boolean(res.data_availability?.affected_people_available),
          recurrence_count_30d: Number(res.data_availability?.recurrence_count_30d ?? 0),
          unavailable_reasons: Array.isArray(res.data_availability?.unavailable_reasons)
            ? res.data_availability.unavailable_reasons
            : [],
        },
      })
      setOverridePriority(res.recommended_priority || 'MEDIUM')
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to evaluate priority intelligence.')
    } finally {
      setLoading(false)
    }
  }, [grievanceRefOrId])

  useEffect(() => {
    void loadIntelligence()
  }, [loadIntelligence])

  const handleSubmit = async (action: 'approve_recommendation' | 'override') => {
    const cleanReason = explanation.trim()
    if (cleanReason.length < 5) {
      setFeedback({
        kind: 'error',
        text: 'Please provide an explanation of at least 5 characters for audit history.',
      })
      return
    }
    setSubmitting(true)
    setFeedback(null)
    try {
      await submitPriorityDecision(grievanceRefOrId, {
        action,
        target_priority: action === 'override' ? overridePriority : undefined,
        explanation: cleanReason,
        expected_version: caseVersion,
      })
      setExplanation('')
      setMode('idle')
      setFeedback({
        kind: 'success',
        text:
          action === 'approve_recommendation'
            ? 'Recommended priority approved and logged to audit history.'
            : `Priority manually overridden to ${overridePriority} and audited.`,
      })
      await loadIntelligence()
      onPriorityUpdated?.()
    } catch (err) {
      setFeedback({
        kind: 'error',
        text: err instanceof Error ? err.message : 'Failed to save priority decision.',
      })
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <section
      aria-label="Public Safety Priority Intelligence"
      className="space-y-3 rounded-lg border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-5"
    >
      <h3 className="text-lg font-semibold text-[var(--ls-ink)]">Priority</h3>
      {data ? (
        <dl className="flex flex-wrap gap-x-8 gap-y-2">
          {([['Now', data.original_priority], ['Suggested', data.recommended_priority]] as const).map(([label, level]) => (
            <div key={label}>
              <dt className="text-sm text-[var(--ls-muted)]">{label}</dt>
              <dd className="mt-0.5"><StatusBadge size="md" label={level ? humanize(level) : 'Not set'} tone={priorityTone(level)} /></dd>
            </div>
          ))}
        </dl>
      ) : null}

      {loading ? (
        <div className="space-y-2 py-2" aria-busy="true">
          <div className="h-4 w-3/4 animate-pulse rounded bg-slate-100" />
          <div className="h-12 w-full animate-pulse rounded bg-slate-100" />
        </div>
      ) : error ? (
        <div role="alert" className="flex items-center justify-between rounded border border-red-200 bg-red-50 p-2.5 text-xs text-red-900">
          <span>{error}</span>
          <button
            type="button"
            onClick={() => void loadIntelligence()}
            className="rounded border border-red-300 bg-white px-2.5 py-1 text-[11px] font-medium"
          >
            Retry
          </button>
        </div>
      ) : data ? (
        <>
          <p className="text-base leading-relaxed text-[var(--ls-ink)]">{data.recommendation_reason}</p>

          {data.nearby_verified_assets.length > 0 ? (
            <div className="rounded border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-950">
              <p className="font-semibold">Nearby Verified Public Assets (&lt;= 500m)</p>
              <ul className="mt-1 list-disc pl-4 space-y-0.5 text-[11px]">
                {data.nearby_verified_assets.map((a) => (
                  <li key={a.asset_id}>
                    {a.asset_name} ({a.asset_type}) · {Math.round(a.distance_metres)}m · {a.verified_source}
                  </li>
                ))}
              </ul>
            </div>
          ) : null}

          {feedback ? (
            <p
              role={feedback.kind === 'error' ? 'alert' : 'status'}
              className={`rounded border px-3 py-2 text-xs ${
                feedback.kind === 'error'
                  ? 'border-red-200 bg-red-50 text-red-900'
                  : 'border-emerald-200 bg-emerald-50 text-emerald-900'
              }`}
            >
              {feedback.text}
            </p>
          ) : null}

          <div className="flex flex-wrap items-center gap-2 pt-1">
            <button
              type="button"
              onClick={() => {
                setMode(mode === 'approve' ? 'idle' : 'approve')
                setFeedback(null)
              }}
              className="min-h-11 rounded-md bg-[#24586D] px-4 text-base font-semibold text-white hover:bg-[#1E4B5D]"
            >
              {data.original_priority === data.recommended_priority ? 'Keep' : 'Use'} {humanize(data.recommended_priority)}
            </button>
            <button
              type="button"
              onClick={() => {
                setMode(mode === 'override' ? 'idle' : 'override')
                setFeedback(null)
              }}
              className="min-h-11 rounded-md border border-slate-300 bg-white px-4 text-base font-medium text-slate-800 hover:bg-slate-50"
            >
              Change priority
            </button>
          </div>

          {mode !== 'idle' ? (
            <div className="space-y-2 rounded border border-slate-200 bg-slate-50 p-3 text-xs">
              {mode === 'override' ? (
                <div>
                  <label className="block font-medium text-slate-800" htmlFor="override-prio-sel">
                    New priority
                  </label>
                  <select
                    id="override-prio-sel"
                    value={overridePriority}
                    onChange={(e) => setOverridePriority(e.target.value as PriorityLevel)}
                    className="mt-1 w-full rounded border border-slate-300 bg-white px-2.5 py-1.5 text-xs"
                  >
                    <option value="CRITICAL">CRITICAL</option>
                    <option value="HIGH">HIGH</option>
                    <option value="MEDIUM">MEDIUM</option>
                    <option value="LOW">LOW</option>
                  </select>
                </div>
              ) : null}

              <div>
                <label className="block font-medium text-slate-800" htmlFor="prio-decision-reason">
                  Your reason (5 characters or more)
                </label>
                <textarea
                  id="prio-decision-reason"
                  rows={2}
                  value={explanation}
                  onChange={(e) => setExplanation(e.target.value)}
                  placeholder="Explain why priority is confirmed or overridden..."
                  className="mt-1 w-full rounded border border-slate-300 bg-white p-2 text-xs"
                />
              </div>

              <div className="flex items-center gap-2">
                <button
                  type="button"
                  disabled={submitting}
                  onClick={() => void handleSubmit(mode === 'approve' ? 'approve_recommendation' : 'override')}
                  className="rounded bg-[#14213d] px-3 py-1.5 text-xs font-medium text-white disabled:opacity-50"
                >
                  {submitting ? 'Saving...' : 'Save priority'}
                </button>
                <button
                  type="button"
                  disabled={submitting}
                  onClick={() => setMode('idle')}
                  className="rounded border border-slate-300 bg-white px-2.5 py-1.5 text-xs text-slate-700"
                >
                  Cancel
                </button>
              </div>
            </div>
          ) : null}

          <details className="border-t border-[var(--ls-divider)] pt-3">
            <summary className="cursor-pointer text-base font-semibold text-[var(--ls-brand)]">
              Why this priority{data.data_availability.unavailable_reasons.length > 0 ? ' (some information is missing)' : ''}
            </summary>
            <div className="mt-3 space-y-3">
          {data.data_availability.unavailable_reasons.length > 0 ? (
            <div className="rounded border border-amber-200 bg-amber-50 px-3 py-2 text-[11px] text-amber-950">
              <span className="font-semibold">Missing information: </span>
              {data.data_availability.unavailable_reasons.join(' ')}
            </div>
          ) : null}

          <div className="space-y-1.5">
            <p className="text-[11px] font-medium text-slate-700">What was checked</p>
            <ul className="divide-y divide-slate-100 rounded border border-slate-200">
              {data.contributing_factors.map((f) => (
                <li
                  key={f.factor_key}
                  className="flex flex-wrap items-center justify-between gap-2 px-3 py-2 text-xs"
                >
                  <div className="min-w-0 flex-1">
                    <span className="font-medium text-slate-900">{f.label}</span>
                    <p className="text-[11px] text-slate-600">{f.observed_value}</p>
                    <p className="text-[11px] text-slate-600">Source: {f.verified_source}</p>
                  </div>
                  <div className="flex items-center gap-1.5">
                    {f.score_delta > 0 ? (
                      <span className="rounded bg-amber-100 px-1.5 py-0.5 font-mono text-[11px] font-semibold text-amber-900">
                        +{f.score_delta}
                      </span>
                    ) : null}
                    <StatusBadge
                      label={f.signal_level}
                      tone={
                        f.signal_level === 'CRITICAL'
                          ? 'danger'
                          : f.signal_level === 'HIGH' || f.signal_level === 'ELEVATED'
                            ? 'warning'
                            : 'neutral'
                      }
                    />
                  </div>
                </li>
              ))}
            </ul>
          </div>

          {data.decision_history.length > 0 ? (
            <div className="border-t border-slate-100 pt-2">
              <p className="text-[11px] font-medium text-slate-700">Previous Priority Decisions</p>
              <ul className="mt-1 space-y-1 text-[11px]">
                {data.decision_history.map((d) => (
                  <li key={d.id} className="rounded bg-slate-50 px-2.5 py-1.5 text-slate-700">
                    <span className="font-semibold">{d.decision_kind}</span>:{' '}
                    {d.original_priority ?? 'UNSPECIFIED'} → {d.decided_priority} ({d.actor_role}) ·{' '}
                    <span className="font-mono text-[10px] text-slate-500">
                      {formatDateTime(d.created_at)}
                    </span>
                    <div className="text-slate-600">{d.explanation}</div>
                  </li>
                ))}
              </ul>
            </div>
          ) : null}
              <p className="text-sm text-[var(--ls-muted)]">This is a suggestion. The officer decides.</p>
            </div>
          </details>
        </>
      ) : null}
    </section>
  )
}
