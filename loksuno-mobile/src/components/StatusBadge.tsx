import React from 'react'

export const StatusBadge: React.FC<{ canonicalStatus: string; label: string }> = ({
  canonicalStatus,
  label,
}) => {
  let cls =
    'border-[var(--ls-divider)] bg-[var(--ls-surface-subtle)] text-[var(--ls-ink-secondary)]'
  if (canonicalStatus === 'RESOLVED' || canonicalStatus === 'CLOSED') {
    cls =
      'border-[var(--ls-success-border)] bg-[var(--ls-success-bg)] text-[var(--ls-success-fg)]'
  } else if (
    canonicalStatus === 'NEEDS_CLARIFICATION' ||
    canonicalStatus === 'REOPENED' ||
    canonicalStatus === 'RESOLUTION_PENDING_REVIEW'
  ) {
    cls =
      'border-[var(--ls-warning-border)] bg-[var(--ls-warning-bg)] text-[var(--ls-warning-fg)]'
  } else if (canonicalStatus === 'IN_PROGRESS' || canonicalStatus === 'ASSIGNED') {
    cls = 'border-[#a8cce3] bg-[#e1eff9] text-[var(--ls-brand)]'
  }
  return (
    <span
      className={`inline-flex items-center rounded-md border px-2 py-0.5 text-[11px] font-medium ${cls}`}
    >
      {label}
    </span>
  )
}
