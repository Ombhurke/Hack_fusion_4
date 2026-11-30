import React from 'react'

export interface EmergencyCallButtonProps {
  size?: 'sm' | 'md'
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
  fullWidth = false,
  className = '',
  label = 'Call 112',
  ariaLabel = 'Call 112 emergency services directly',
}) => {
  const sizeClasses =
    size === 'sm' ? 'px-3 py-1.5 text-xs' : 'px-4 py-2.5 text-sm'

  return (
    <a
      href="tel:112"
      className={`inline-flex items-center justify-center gap-1.5 rounded-lg bg-[var(--ls-danger)] font-semibold text-white shadow-xs transition-colors hover:bg-red-800 ${sizeClasses} ${
        fullWidth ? 'w-full' : ''
      } ${className}`}
      aria-label={ariaLabel}
    >
      <svg
        viewBox="0 0 20 20"
        fill="currentColor"
        className="h-4 w-4 shrink-0"
        aria-hidden="true"
      >
        <path d="M2 3.5A1.5 1.5 0 013.5 2h1.148a1.5 1.5 0 011.465 1.175l.716 3.223a1.5 1.5 0 01-1.052 1.767l-.933.267c-.41.117-.643.555-.48.95a11.542 11.542 0 006.254 6.254c.395.163.833-.07.95-.48l.267-.933a1.5 1.5 0 011.767-1.052l3.223.716A1.5 1.5 0 0118 15.352V16.5a1.5 1.5 0 01-1.5 1.5H15c-1.149 0-2.263-.15-3.326-.43A13.022 13.022 0 012.43 8.326 13.019 13.019 0 012 5V3.5z" />
      </svg>
      <span>{label}</span>
    </a>
  )
}
