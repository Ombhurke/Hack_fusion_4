'use client'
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
  const id = React.useId().replace(/:/g, '')
  const sizeCls =
    size === 'sm' ? 'h-8 w-8' : size === 'lg' ? 'h-10 w-10' : 'h-9 w-9'
  const gradId = `ls-mark-bg-${id}`

  return (
    <svg
      viewBox="0 0 40 40"
      aria-hidden="true"
      className={`shrink-0 drop-shadow-[0_1px_2px_rgba(18,38,58,0.18)] ${sizeCls}`}
    >
      <defs>
        <linearGradient id={gradId} x1="4" y1="2" x2="36" y2="38" gradientUnits="userSpaceOnUse">
          <stop offset="0%" stopColor={inverted ? '#ffffff' : '#246e8f'} />
          <stop offset="100%" stopColor={inverted ? '#e2f1fa' : '#123f54'} />
        </linearGradient>
      </defs>
      <rect x="1" y="1" width="38" height="38" rx="10" fill={`url(#${gradId})`} />
      <rect
        x="1.5"
        y="1.5"
        width="37"
        height="37"
        rx="9.5"
        fill="none"
        stroke={inverted ? '#1d5b79' : '#ffffff'}
        strokeOpacity={inverted ? 0.14 : 0.2}
      />
      <path
        d="M19.8 9C13.7 9 8.8 13.3 8.8 18.6c0 2.7 1.25 5.1 3.28 6.84l-.85 4.18a.7.7 0 0 0 1.01.76l4.02-2.08c1.11.31 2.3.48 3.54.48 6.1 0 11-4.3 11-9.6 0-5.3-4.9-10.18-11-10.18Z"
        fill={inverted ? '#1d5b79' : '#f0f8ff'}
      />
      <rect
        x="14.4"
        y="16.4"
        width="2.5"
        height="5.2"
        rx="1.25"
        fill={inverted ? '#f0f8ff' : '#1d5b79'}
      />
      <rect
        x="18.6"
        y="13.2"
        width="2.5"
        height="11.6"
        rx="1.25"
        fill={inverted ? '#ffffff' : '#123f54'}
      />
      <rect
        x="22.8"
        y="15.4"
        width="2.5"
        height="7.2"
        rx="1.25"
        fill={inverted ? '#b8e0f2' : '#2a8bb5'}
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
    className={`notranslate ls-serif inline-flex shrink-0 items-baseline leading-none tracking-tight ${
      size === 'sm' ? 'text-[19px]' : 'text-xl sm:text-2xl'
    }`}
  >
    <span className={`font-semibold ${inverted ? 'text-white' : 'text-[var(--ls-ink)]'}`}>
      Lok
    </span>
    <span className={`font-semibold ${inverted ? 'text-sky-200' : 'text-[var(--ls-brand)]'}`}>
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
