import React from 'react'
import { StatusIcon } from './icons/statusIcons'
import { STATUS_TONE_STYLES, type BadgeTone } from './ui/statusTokens'

interface StatusPillProps {
  canonicalStatus: string
  label: string
}

const STATUS_TONE_MAP: Record<string, BadgeTone> = {
  DRAFT: 'neutral',
  SUBMITTED: 'info',
  TRIAGE_PENDING: 'warning',
  NEEDS_CLARIFICATION: 'warning',
  ASSIGNED: 'info',
  IN_PROGRESS: 'info',
  RESOLUTION_PENDING_REVIEW: 'warning',
  RESOLVED: 'success',
  REOPENED: 'danger',
  CLOSED: 'neutral',
}

export const StatusPill: React.FC<StatusPillProps> = ({ canonicalStatus, label }) => {
  const tone = STATUS_TONE_MAP[canonicalStatus] ?? 'neutral'
  const draftBorder = canonicalStatus === 'DRAFT' ? 'border-dashed' : ''
  return (
    <span
      data-status-tone={tone}
      data-canonical-status={canonicalStatus}
      className={`loksuno-status-pill inline-flex items-center gap-1.5 rounded-[var(--ls-radius-badge)] border px-2 py-0.5 text-xs font-medium whitespace-nowrap ${draftBorder} ${STATUS_TONE_STYLES[tone]}`}
    >
      <StatusIcon canonicalStatus={canonicalStatus} className="h-3 w-3" />
      <span>{label}</span>
    </span>
  )
}
