import React from 'react'

interface StatusPillProps {
  canonicalStatus: string
  label: string
}

const STYLE_MAP: Record<string, string> = {
  DRAFT: 'border-slate-200 bg-slate-100 text-slate-700',
  SUBMITTED: 'border-blue-200 bg-blue-50 text-blue-800',
  TRIAGE_PENDING: 'border-blue-200 bg-blue-50 text-blue-800',
  NEEDS_CLARIFICATION: 'border-amber-200 bg-amber-50 text-amber-800',
  ASSIGNED: 'border-indigo-200 bg-indigo-50 text-indigo-800',
  IN_PROGRESS: 'border-sky-200 bg-sky-50 text-sky-800',
  RESOLUTION_PENDING_REVIEW: 'border-sky-200 bg-sky-50 text-sky-800',
  RESOLVED: 'border-emerald-200 bg-emerald-50 text-emerald-800',
  REOPENED: 'border-amber-200 bg-amber-50 text-amber-800',
  CLOSED: 'border-slate-300 bg-slate-100 text-slate-700',
}

export const StatusPill: React.FC<StatusPillProps> = ({ canonicalStatus, label }) => {
  const classes = STYLE_MAP[canonicalStatus] ?? 'border-slate-200 bg-slate-100 text-slate-700'
  return (
    <span
      className={`inline-flex items-center rounded-md border px-2 py-0.5 text-xs font-medium ${classes}`}
    >
      {label}
    </span>
  )
}
