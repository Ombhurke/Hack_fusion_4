import React, { useCallback, useEffect, useState } from 'react'
import { Flag, MapPin, RefreshCw, ShieldCheck } from 'lucide-react'
import { DEFAULT_ICON_STROKE } from '../../components/icons/iconSizes'
import {
  Button,
  InlineNotice,
  Select,
  SkeletonText,
  StatusBadge,
  Textarea,
  type BadgeTone,
} from '../../components/ui'
import type { PriorityLevel } from '../../types/citizen'
import { humanize } from './operations/format'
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
      className="space-y-3 rounded-[var(--ls-radius-card)] border border-[var(--ls-border)] bg-[var(--ls-surface)] p-5"
    >
      <h3 className="flex items-center gap-2 text-sm font-medium text-[var(--ls-heading)]">
        <Flag size={16} strokeWidth={DEFAULT_ICON_STROKE} aria-hidden="true" className="text-[var(--ls-muted)]" />
        <span>Priority</span>
      </h3>

      {data ? (
        <dl className="flex flex-wrap gap-x-8 gap-y-2">
          {([
            ['Now', data.original_priority],
            ['Suggested', data.recommended_priority],
          ] as const).map(([label, level]) => (
            <div key={label}>
              <dt className="text-xs text-[var(--ls-muted)]">{label}</dt>
              <dd className="mt-1">
                <StatusBadge size="md" label={level ? humanize(level) : 'Not set'} tone={priorityTone(level)} />
              </dd>
            </div>
          ))}
        </dl>
      ) : null}

      {loading ? (
        <div className="py-2" aria-busy="true">
          <SkeletonText lines={2} />
        </div>
      ) : error ? (
        <InlineNotice
          tone="danger"
          description={error}
          actionLabel="Retry"
          onAction={() => void loadIntelligence()}
        />
      ) : data ? (
        <>
          {data.nearby_verified_assets.length > 0 ? (
            <div className="rounded-[var(--ls-radius-button)] border border-[var(--ls-state-danger-border)] bg-[var(--ls-state-danger-bg)] px-3 py-2.5 text-xs text-[var(--ls-state-danger-fg)]">
              <p className="flex items-center gap-1.5 font-medium">
                <MapPin size={13} strokeWidth={DEFAULT_ICON_STROKE} aria-hidden="true" className="shrink-0" />
                <span>Nearby Verified Public Assets (&lt;= 500m)</span>
              </p>
              <ul className="mt-1.5 list-disc space-y-0.5 pl-5 text-[11px] opacity-95">
                {data.nearby_verified_assets.map((a) => (
                  <li key={a.asset_id}>
                    {a.asset_name} ({a.asset_type}) · {Math.round(a.distance_metres)}m · {a.verified_source}
                  </li>
                ))}
              </ul>
            </div>
          ) : null}

          {feedback ? (
            <InlineNotice
              tone={feedback.kind === 'error' ? 'danger' : 'success'}
              description={feedback.text}
            />
          ) : null}

          <div className="flex flex-wrap items-center gap-2 pt-1">
            <Button
              size="md"
              variant="primary"
              leadingIcon={<ShieldCheck size={15} strokeWidth={DEFAULT_ICON_STROKE} />}
              onClick={() => {
                setMode(mode === 'approve' ? 'idle' : 'approve')
                setFeedback(null)
              }}
            >
              {data.original_priority === data.recommended_priority ? 'Keep' : 'Use'}{' '}
              {humanize(data.recommended_priority)}
            </Button>
            <Button
              size="md"
              variant="secondary"
              onClick={() => {
                setMode(mode === 'override' ? 'idle' : 'override')
                setFeedback(null)
              }}
            >
              Change priority
            </Button>
            <Button
              size="sm"
              variant="ghost"
              aria-label="Refresh priority evaluation"
              leadingIcon={<RefreshCw size={13} strokeWidth={DEFAULT_ICON_STROKE} />}
              onClick={() => void loadIntelligence()}
            >
              Refresh
            </Button>
          </div>

          {mode !== 'idle' ? (
            <div className="space-y-3 rounded-[var(--ls-radius-button)] border border-[var(--ls-border)] bg-[var(--ls-surface-subtle)] p-3.5 text-xs">
              {mode === 'override' ? (
                <div>
                  <label className="mb-1 block font-medium text-[var(--ls-ink)]" htmlFor="override-prio-sel">
                    New priority
                  </label>
                  <Select
                    id="override-prio-sel"
                    value={overridePriority}
                    onChange={(e) => setOverridePriority(e.target.value as PriorityLevel)}
                  >
                    <option value="CRITICAL">CRITICAL</option>
                    <option value="HIGH">HIGH</option>
                    <option value="MEDIUM">MEDIUM</option>
                    <option value="LOW">LOW</option>
                  </Select>
                </div>
              ) : null}

              <div>
                <label className="mb-1 block font-medium text-[var(--ls-ink)]" htmlFor="prio-decision-reason">
                  Your reason (5 characters or more)
                </label>
                <Textarea
                  id="prio-decision-reason"
                  rows={2}
                  value={explanation}
                  onChange={(e) => setExplanation(e.target.value)}
                  placeholder="Explain why priority is confirmed or overridden…"
                />
              </div>

              <div className="flex items-center gap-2">
                <Button
                  size="sm"
                  variant="primary"
                  loading={submitting}
                  loadingText="Saving…"
                  onClick={() => void handleSubmit(mode === 'approve' ? 'approve_recommendation' : 'override')}
                >
                  Save priority
                </Button>
                <Button
                  size="sm"
                  variant="secondary"
                  disabled={submitting}
                  onClick={() => setMode('idle')}
                >
                  Cancel
                </Button>
              </div>
            </div>
          ) : null}
        </>
      ) : null}
    </section>
  )
}
