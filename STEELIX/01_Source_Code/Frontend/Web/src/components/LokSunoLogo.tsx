import React from 'react'
import { useLocale } from '../i18n/localeContextState'

export interface LokSunoLogoProps {
  compact?: boolean
  inverted?: boolean
  subtitle?: string
  showDivider?: boolean
  showMark?: boolean
}

export const LokSunoMark: React.FC<{
  inverted?: boolean
  size?: 'sm' | 'md' | 'lg'
}> = ({ inverted = false, size = 'md' }) => {
  const sizeCls =
    size === 'sm' ? 'h-8 w-8' : size === 'lg' ? 'h-10 w-10' : 'h-9 w-9'

  return (
    <svg
      viewBox="0 0 40 40"
      aria-hidden="true"
      className={`shrink-0 ${sizeCls}`}
    >
      <circle
        cx="20"
        cy="20"
        r="19"
        fill={inverted ? 'var(--ls-ink)' : 'var(--ls-surface)'}
        stroke={inverted ? 'var(--ls-border-strong)' : 'var(--ls-border)'}
        strokeWidth="1"
      />
      <g transform="rotate(-42 20 20)">
        {/* Upper-right amber arc and inner dot */}
        <path
          d="M 19.71 14.35 A 7.6 7.6 0 1 1 23.22 27.43"
          fill="none"
          stroke="#f5b731"
          strokeWidth="3.1"
          strokeLinecap="butt"
        />
        <circle cx="24.8" cy="20" r="2.8" fill="#f5b731" />
        {/* Lower-left cyan arc and inner dot */}
        <path
          d="M 20.29 25.65 A 7.6 7.6 0 1 1 16.78 12.57"
          fill="none"
          stroke="#29c5e6"
          strokeWidth="3.1"
          strokeLinecap="butt"
        />
        <circle cx="15.2" cy="20" r="2.8" fill="#29c5e6" />
      </g>
    </svg>
  )
}

export const LokSunoWordmark: React.FC<{
  inverted?: boolean
  size?: 'sm' | 'md'
}> = ({ inverted = false, size = 'md' }) => (
  <span
    translate="no"
    className={`notranslate inline-flex shrink-0 items-baseline font-semibold leading-none tracking-[-0.025em] ${
      size === 'sm' ? 'text-[18px]' : 'text-[19px] sm:text-xl'
    }`}
  >
    <span className={inverted ? 'text-white' : 'text-[var(--ls-heading)]'}>
      Lok
    </span>
    <span className={inverted ? 'text-white/80' : 'text-[var(--ls-ink-secondary)]'}>
      Suno
    </span>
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
