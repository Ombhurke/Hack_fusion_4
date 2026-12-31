import React from 'react'
import { StatusBadge, type BadgeTone } from '../../components/ui'

export interface OperationalPolicySummaryData {
  policyOutcome?: string | null
  policyRuleCode?: string | null
  policyReviewReason?: string | null
  accountableQueue?: string | null
  isSensitive: boolean
  identityHiding: boolean
  assignedOfficerId: string | null
  slaRiskLevel?: string | null
  slaRiskBasis?: string | null
  slaRiskExplanation?: string | null
  hasActiveDispute?: boolean | null
  aiConfidence?: number | null
  aiSentiment?: string | null
}

function outcomeTone(outcome: string | null | undefined): BadgeTone {
  const norm = (outcome ?? '').toUpperCase()
  if (norm === 'ELIGIBLE') return 'success'
  if (norm === 'DENIED') return 'danger'
  if (
    norm === 'UNCERTAIN_NEEDS_REVIEW' ||
    norm === 'OUT_OF_SCOPE'
  ) {
    return 'warning'
  }
  return 'neutral'
}

function riskTone(level: string | null | undefined): BadgeTone {
  const norm = (level ?? '').toUpperCase()
  if (norm === 'OVERDUE') return 'danger'
  if (norm === 'AT_RISK' || norm === 'APPROACHING') return 'warning'
  if (norm === 'RESOLVED_ON_TIME' || norm === 'NORMAL') return 'success'
  return 'neutral'
}

export const OperationalPolicySummaryCard: React.FC<{
  data: OperationalPolicySummaryData
  loading?: boolean
}> = ({ data, loading = false }) => {
  const confidenceText =
    typeof data.aiConfidence === 'number' && Number.isFinite(data.aiConfidence)
      ? `${Math.round(data.aiConfidence * 100)}% (model output)`
      : 'Not supplied by upstream AI'
  const sentimentText =
    data.aiSentiment && data.aiSentiment.trim()
      ? `${data.aiSentiment} (model output)`
      : 'Not supplied by upstream AI'

  return (
    <section
      aria-label="Operational Policy and Oversight Summary"
      className="rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface-subtle)] p-4 shadow-xs space-y-3 lg:col-span-2"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h3 className="text-sm font-semibold text-[var(--ls-ink)]">
            Operational Policy, Risk &amp; Oversight Decision
          </h3>
          <p className="text-[11px] text-[var(--ls-muted)]">
            Deterministic D3 policy status. Upstream AI confidence and sentiment are shown only when actually supplied.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-1.5">
          {data.isSensitive ? <StatusBadge label="Sensitive — Human Review" tone="danger" /> : null}
          {data.identityHiding ? <StatusBadge label="Identity Hidden" tone="danger" /> : null}
          {data.hasActiveDispute ? <StatusBadge label="Active Dispute Pending" tone="warning" /> : null}
          {data.policyOutcome ? (
            <StatusBadge label={data.policyOutcome} tone={outcomeTone(data.policyOutcome)} />
          ) : (
            <StatusBadge label="Policy Check Pending" tone="neutral" />
          )}
        </div>
      </div>

      {loading ? (
        <p className="text-xs text-[var(--ls-muted)]">Loading operational policy evaluation...</p>
      ) : (
        <dl className="grid grid-cols-1 gap-3 text-xs sm:grid-cols-2 lg:grid-cols-4">
          <div className="rounded border border-[var(--ls-border)] bg-[var(--ls-surface)] p-2.5">
            <dt className="font-medium text-[var(--ls-muted)]">Policy Rule / Queue</dt>
            <dd className="mt-1 font-mono font-semibold text-[var(--ls-ink)]">
              {data.policyRuleCode || 'Not yet evaluated'}
            </dd>
            <dd className="mt-0.5 text-[11px] text-[var(--ls-muted)]">
              {data.accountableQueue ||
                (data.assignedOfficerId ? 'ASSIGNED_OFFICER' : 'UNASSIGNED_SAFE_QUEUE')}
            </dd>
          </div>

          <div className="rounded border border-[var(--ls-border)] bg-[var(--ls-surface)] p-2.5">
            <dt className="font-medium text-[var(--ls-muted)]">
              Predicted SLA Risk (Historical Forecast)
            </dt>
            <dd className="mt-1">
              {data.slaRiskLevel ? (
                <StatusBadge label={data.slaRiskLevel} tone={riskTone(data.slaRiskLevel)} />
              ) : (
                <span className="text-[var(--ls-muted)]">Unavailable</span>
              )}
            </dd>
            {data.slaRiskBasis ? (
              <dd className="mt-0.5 font-mono text-[10px] text-[var(--ls-muted)]">
                basis: {data.slaRiskBasis}
              </dd>
            ) : null}
            {data.slaRiskExplanation ? (
              <dd className="mt-1 text-[11px] leading-snug text-[var(--ls-muted)]">
                {data.slaRiskExplanation} (Separate from live deadline health in SLA Breakdown.)
              </dd>
            ) : (
              <dd className="mt-1 text-[11px] leading-snug text-[var(--ls-muted)]">
                Statistical estimate; see SLA Breakdown for actual deadline status.
              </dd>
            )}
          </div>

          <div className="rounded border border-[var(--ls-border)] bg-[var(--ls-surface)] p-2.5">
            <dt className="font-medium text-[var(--ls-muted)]">AI Confidence (D1)</dt>
            <dd className="mt-1 font-medium text-[var(--ls-ink)]">{confidenceText}</dd>
          </div>

          <div className="rounded border border-[var(--ls-border)] bg-[var(--ls-surface)] p-2.5">
            <dt className="font-medium text-[var(--ls-muted)]">AI Sentiment (D1)</dt>
            <dd className="mt-1 font-medium text-[var(--ls-ink)]">{sentimentText}</dd>
          </div>
        </dl>
      )}

      {data.policyReviewReason ? (
        <p className="rounded border border-[var(--ls-state-warning-border)] bg-[var(--ls-state-warning-bg)] px-3 py-2 text-xs text-[var(--ls-state-warning-fg)]">
          <span className="font-semibold">Decision / Review Reason:</span>{' '}
          {data.policyReviewReason}
        </p>
      ) : null}
    </section>
  )
}
