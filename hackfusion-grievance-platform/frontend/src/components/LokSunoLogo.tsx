import React from 'react'

export interface LokSunoLogoProps {
  compact?: boolean
  inverted?: boolean
}

export const LokSunoLogo: React.FC<LokSunoLogoProps> = ({
  compact = false,
  inverted = false,
}) => {
  return (
    <div className="inline-flex items-center gap-2.5">
      <div
        className={`flex h-9 w-9 shrink-0 items-center justify-center rounded-lg ${
          inverted
            ? 'bg-[var(--ls-brand-700)] text-white'
            : 'bg-[var(--ls-brand-100)] text-[var(--ls-brand-800)]'
        }`}
        aria-hidden="true"
      >
        <svg viewBox="0 0 24 24" className="h-5 w-5" fill="currentColor">
          <path d="M12 2.5L14.6 9.4L21.5 12L14.6 14.6L12 21.5L9.4 14.6L2.5 12L9.4 9.4L12 2.5Z" />
        </svg>
      </div>
      <div className="min-w-0">
        <span
          translate="no"
          className={`notranslate block text-base font-bold leading-tight tracking-tight ${
            inverted ? 'text-white' : 'text-[var(--ls-ink)]'
          }`}
        >
          LokSuno
        </span>
        {!compact && (
          <span
            className={`block truncate text-xs leading-tight ${
              inverted ? 'text-emerald-100/80' : 'text-[var(--ls-muted)]'
            }`}
          >
            Citizen Grievance Redressal
          </span>
        )}
      </div>
    </div>
  )
}
