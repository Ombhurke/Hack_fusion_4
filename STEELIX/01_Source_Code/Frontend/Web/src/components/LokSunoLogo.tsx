import React from 'react'
import { useLocale } from '../i18n/localeContextState'

export interface LokSunoLogoProps {
  compact?: boolean
  inverted?: boolean
  subtitle?: string
  showDivider?: boolean
  showMark?: boolean
}

/** A speech bubble holding an L. Keep in step with public/favicon.svg. */
export const LokSunoMark: React.FC<{
  inverted?: boolean
  size?: 'sm' | 'md' | 'lg'
}> = ({ inverted = false, size = 'md' }) => {
  const sizeCls =
    size === 'sm' ? 'h-8 w-8' : size === 'lg' ? 'h-10 w-10' : 'h-9 w-9'

  return (
    <svg viewBox="0 0 40 40" aria-hidden="true" className={`shrink-0 ${sizeCls}`}>
      <path
        d="M20 3a17 17 0 1 1 0 34H6a3 3 0 0 1-3-3V20A17 17 0 0 1 20 3Z"
        fill={inverted ? '#ffffff' : 'var(--ls-brand)'}
      />
      <path
        d="M15.5 12.5v14h10"
        fill="none"
        stroke={inverted ? '#1d5b79' : 'var(--ls-on-brand)'}
        strokeWidth="4"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
  )
}

export const LokSunoWordmark: React.FC<{
  inverted?: boolean
  size?: 'sm' | 'md'
}> = ({ inverted = false, size = 'md' }) => (
  <span
    translate="no"
    className={`notranslate shrink-0 font-semibold leading-none tracking-[-0.03em] ${
      size === 'sm' ? 'text-[19px]' : 'text-xl sm:text-[22px]'
    } ${inverted ? 'text-white' : 'text-[var(--ls-ink)]'}`}
  >
    LokSuno
  </span>
)

export const LokSunoLogo: React.FC<LokSunoLogoProps> = ({
  compact = false,
  inverted = false,
  subtitle,
  showDivider = true,
  showMark = true,
}) => {
  const { tDynamic } = useLocale()
  return (
    <div className="inline-flex min-w-0 items-center gap-2.5">
      {showMark && <LokSunoMark inverted={inverted} size="sm" />}
      <LokSunoWordmark inverted={inverted} />
      {!compact && (
        <div
          className={`hidden min-w-0 sm:block ${
            showDivider
              ? `border-l pl-3 ${
                  inverted ? 'border-white/30' : 'border-[var(--ls-divider)]'
                }`
              : ''
          }`}
        >
          <span
            className={`block truncate text-xs font-medium leading-tight ${
              inverted ? 'text-white' : 'text-[var(--ls-ink)]'
            }`}
          >
            {subtitle ?? tDynamic('brand.redressalSubtitle', undefined, 'Citizen Grievance Redressal')}
          </span>
          <span
            className={`block truncate text-[11px] leading-tight ${
              inverted ? 'text-white/75' : 'text-[var(--ls-muted)]'
            }`}
          >
            {tDynamic('brand.civicServices', undefined, 'Maharashtra Civic Services')}
          </span>
        </div>
      )}
    </div>
  )
}
