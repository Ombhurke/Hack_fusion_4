import React from 'react'

export interface LokSunoLogoProps {
  compact?: boolean
  inverted?: boolean
  subtitle?: string
  showDivider?: boolean
}

export const LokSunoLogo: React.FC<LokSunoLogoProps> = ({
  compact = false,
  inverted = false,
  subtitle,
  showDivider = true,
}) => {
  return (
    <div className="inline-flex items-center gap-3">
      <span
        translate="no"
        className={`notranslate ls-serif block text-2xl font-bold leading-none tracking-tight sm:text-[26px] ${
          inverted ? 'text-white' : 'text-[var(--ls-brand-800)]'
        }`}
      >
        LokSuno
      </span>
      {!compact && (
        <div
          className={`min-w-0 ${
            showDivider
              ? `border-l pl-3 ${
                  inverted ? 'border-white/30' : 'border-[var(--ls-border)]'
                }`
              : ''
          }`}
        >
          <span
            className={`block truncate text-xs font-semibold leading-tight ${
              inverted ? 'text-white' : 'text-[var(--ls-ink)]'
            }`}
          >
            {subtitle ?? 'Citizen Grievance Redressal'}
          </span>
          <span
            className={`block truncate text-[11px] leading-tight ${
              inverted ? 'text-white/75' : 'text-[var(--ls-muted)]'
            }`}
          >
            Nanded Municipal Corporation
          </span>
        </div>
      )}
    </div>
  )
}
