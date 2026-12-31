import React, { useEffect, useState } from 'react'
import { featureAuthFetch } from '../sharedAuthFetch'

interface SupportCounts {
  total_supporters: number
  photo_verified_count: number
  nearby_count: number
  unverified_count: number
  weighted_score: number
  suspicious_surge_flag: boolean
}

interface OfficerSupportSummary {
  grievance_id: string
  tracking_ref: string
  base_priority: string
  recommended_priority: string
  base_sla_hours: number
  recommended_target_hours: number
  acceleration_reason: string
  supports: SupportCounts
  contractor_briefing_text: string
  requires_officer_approval: true
}

export const SupportGroupSummaryCard: React.FC<{ grievanceRefOrId: string }> = ({
  grievanceRefOrId,
}) => {
  const [data, setData] = useState<OfficerSupportSummary | null>(null)
  const [copied, setCopied] = useState(false)

  useEffect(() => {
    let active = true
    void featureAuthFetch(`/officer/grievances/${encodeURIComponent(grievanceRefOrId)}/support-summary`)
      .then(async (res) => {
        if (!res.ok) return null
        return (await res.json()) as OfficerSupportSummary
      })
      .then((json) => {
        if (active) setData(json)
      })
      .catch(() => {
        if (active) setData(null)
      })
    return () => {
      active = false
    }
  }, [grievanceRefOrId])

  if (!data) return null

  const handleCopy = async () => {
    try {
      await navigator.clipboard.writeText(data.contractor_briefing_text)
      setCopied(true)
      window.setTimeout(() => setCopied(false), 2000)
    } catch {
      setCopied(false)
    }
  }

  return (
    <section className="space-y-3 rounded-xl border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-4 text-xs shadow-2xs">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 className="text-sm font-semibold text-[var(--ls-ink)]">
          Community Support &amp; Target SLA
        </h3>
        <span className="rounded-full border border-[var(--ls-divider)] bg-[var(--ls-surface-subtle)] px-2.5 py-0.5 font-mono text-[10px] font-semibold text-[var(--ls-brand)]">
          Target: {data.recommended_target_hours}h (std {data.base_sla_hours}h)
        </span>
      </div>

      {data.supports.suspicious_surge_flag ? (
        <div role="alert" className="rounded-lg border border-[var(--ls-state-warning-border)] bg-[var(--ls-state-warning-bg)] px-3 py-2 text-[11px] text-[var(--ls-state-warning-fg)]">
          Suspicious vote surge detected — automatic SLA acceleration paused pending officer review.
        </div>
      ) : null}

      <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
        <div className="rounded-lg bg-[var(--ls-canvas)] p-2">
          <span className="block text-[10px] text-[var(--ls-muted)]">Total</span>
          <strong className="font-mono text-sm text-[var(--ls-ink)]">
            {data.supports.total_supporters}
          </strong>
        </div>
        <div className="rounded-lg bg-[var(--ls-canvas)] p-2">
          <span className="block text-[10px] text-[var(--ls-muted)]">Photo Verified</span>
          <strong className="font-mono text-sm text-[var(--ls-state-success-fg)]">
            {data.supports.photo_verified_count}
          </strong>
        </div>
        <div className="rounded-lg bg-[var(--ls-canvas)] p-2">
          <span className="block text-[10px] text-[var(--ls-muted)]">Nearby GPS/Area</span>
          <strong className="font-mono text-sm text-[var(--ls-brand)]">
            {data.supports.nearby_count}
          </strong>
        </div>
        <div className="rounded-lg bg-[var(--ls-canvas)] p-2">
          <span className="block text-[10px] text-[var(--ls-muted)]">Unverified (Excluded)</span>
          <strong className="font-mono text-sm text-[var(--ls-muted)]">
            {data.supports.unverified_count}
          </strong>
        </div>
      </div>

      <p className="text-[11px] text-[var(--ls-ink-secondary)]">
        <strong>Recommended:</strong> {data.recommended_priority} (base {data.base_priority}) —{' '}
        {data.acceleration_reason}
      </p>

      <div className="flex items-center justify-between gap-2 border-t border-[var(--ls-divider)] pt-2.5">
        <span className="text-[10px] text-[var(--ls-muted)]">
          Requires officer approval before sending tighter deadline.
        </span>
        <button
          type="button"
          onClick={() => void handleCopy()}
          className="shrink-0 rounded-lg border border-[var(--ls-brand)] px-3 py-1 text-[11px] font-semibold text-[var(--ls-brand)] hover:bg-[var(--ls-selected)]"
        >
          {copied ? 'Copied Briefing' : 'Copy Contractor Briefing'}
        </button>
      </div>
    </section>
  )
}
