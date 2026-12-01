import React from 'react'

interface StatusPillProps {
  canonicalStatus: string
  label: string
}

const STYLE_MAP: Record<string, string> = {
  DRAFT: 'border-dashed border-stone-400 bg-[#EFECE6] text-stone-800',
  SUBMITTED: 'border-red-300 bg-[#FDECEC] text-[#8B1E1E]',
  TRIAGE_PENDING: 'border-amber-300 bg-[#FDF2D6] text-[#92400E]',
  NEEDS_CLARIFICATION: 'border-amber-300 bg-[#FDF2D6] text-[#92400E]',
  ASSIGNED: 'border-sky-300 bg-[#E5EFF9] text-[#1E40AF]',
  IN_PROGRESS: 'border-sky-300 bg-[#E5EFF9] text-[#1E40AF]',
  RESOLUTION_PENDING_REVIEW: 'border-amber-300 bg-[#FDF2D6] text-[#92400E]',
  RESOLVED: 'border-emerald-300 bg-[#E6F4EA] text-[#166534]',
  REOPENED: 'border-red-300 bg-[#FDECEC] text-[#8B1E1E]',
  CLOSED: 'border-stone-400 bg-[#EFECE6] text-stone-800',
}

/**
 * Distinct non-color geometric indicators so grievance status never relies solely on hue.
 */
const StatusSymbol: React.FC<{ canonicalStatus: string }> = ({ canonicalStatus }) => {
  switch (canonicalStatus) {
    case 'RESOLVED':
      return (
        <svg viewBox="0 0 12 12" className="h-3 w-3 shrink-0" fill="none" stroke="currentColor" strokeWidth={1.75} aria-hidden="true" focusable="false">
          <polyline points="2.5 6.5 5 9 9.5 3.5" />
        </svg>
      )
    case 'CLOSED':
      return (
        <svg viewBox="0 0 12 12" className="h-3 w-3 shrink-0" fill="none" stroke="currentColor" strokeWidth={1.75} aria-hidden="true" focusable="false">
          <rect x="2.5" y="2.5" width="7" height="7" rx="1" />
          <line x1="4" y1="6" x2="8" y2="6" />
        </svg>
      )
    case 'NEEDS_CLARIFICATION':
    case 'REOPENED':
    case 'TRIAGE_PENDING':
      return (
        <svg viewBox="0 0 12 12" className="h-3 w-3 shrink-0" fill="none" stroke="currentColor" strokeWidth={1.6} aria-hidden="true" focusable="false">
          <polygon points="6 1.5 11 10.5 1 10.5" />
          <line x1="6" y1="5" x2="6" y2="7.5" />
        </svg>
      )
    case 'IN_PROGRESS':
    case 'RESOLUTION_PENDING_REVIEW':
      return (
        <svg viewBox="0 0 12 12" className="h-3 w-3 shrink-0" fill="none" stroke="currentColor" strokeWidth={1.6} aria-hidden="true" focusable="false">
          <circle cx="6" cy="6" r="4.5" />
          <polyline points="6 3.5 6 6 8 7.5" />
        </svg>
      )
    case 'DRAFT':
      return (
        <svg viewBox="0 0 12 12" className="h-3 w-3 shrink-0" fill="none" stroke="currentColor" strokeWidth={1.5} strokeDasharray="2 1.5" aria-hidden="true" focusable="false">
          <circle cx="6" cy="6" r="4.2" />
        </svg>
      )
    default:
      return (
        <svg viewBox="0 0 12 12" className="h-3 w-3 shrink-0" fill="currentColor" aria-hidden="true" focusable="false">
          <circle cx="6" cy="6" r="3" />
        </svg>
      )
  }
}

export const StatusPill: React.FC<StatusPillProps> = ({ canonicalStatus, label }) => {
  const classes = STYLE_MAP[canonicalStatus] ?? 'border-stone-300 bg-[#EFECE6] text-stone-900'
  return (
    <span
      className={`loksuno-status-pill inline-flex items-center gap-1.5 rounded border px-2 py-0.5 text-xs font-semibold ${classes}`}
    >
      <StatusSymbol canonicalStatus={canonicalStatus} />
      <span>{label}</span>
    </span>
  )
}
