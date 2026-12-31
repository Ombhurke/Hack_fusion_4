import React from 'react'
import { Phone } from 'lucide-react'
import { DEFAULT_ICON_STROKE } from './icons/iconSizes'

export interface EmergencyCallButtonProps {
  size?: 'sm' | 'md'
  variant?: 'outline' | 'solid'
  fullWidth?: boolean
  className?: string
  label?: string
  ariaLabel?: string
}

/**
 * Global Emergency Call 112 control.
 * Opens the native device dialler directly with `tel:112`.
 * Never routes through AI, authentication, or grievance submission.
 */
export const EmergencyCallButton: React.FC<EmergencyCallButtonProps> = ({
  size = 'md',
  variant = 'outline',
  fullWidth = false,
  className = '',
  label = 'Call 112',
  ariaLabel = 'Call 112 emergency services directly',
}) => {
  const sizeClasses =
    size === 'sm'
      ? 'min-h-8 rounded-[var(--ls-radius-button)] px-2.5 text-xs'
      : 'min-h-9 rounded-[var(--ls-radius-button)] px-3.5 py-2 text-sm'
  const toneClasses =
    variant === 'solid'
      ? 'bg-[var(--ls-brand)] text-[var(--ls-on-brand)] border border-transparent hover:bg-[var(--ls-brand-hover)]'
      : 'bg-[var(--ls-surface)] text-[var(--ls-ink)] border border-[var(--ls-border)] hover:border-[var(--ls-border-strong)] hover:bg-[var(--ls-hover)]'

  return (
    <a
      href="tel:112"
      data-support-target="citizen.emergency_112"
      title={ariaLabel}
      className={`inline-flex items-center justify-center gap-1.5 font-medium ls-transition-color ${toneClasses} ${sizeClasses} ${
        fullWidth ? 'w-full' : ''
      } ${className}`}
      aria-label={ariaLabel}
    >
      <Phone
        size={size === 'sm' ? 13 : 15}
        strokeWidth={DEFAULT_ICON_STROKE}
        aria-hidden="true"
        className="shrink-0"
      />
      <span>{label}</span>
    </a>
  )
}
