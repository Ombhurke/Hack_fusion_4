import React from 'react'
import { cn } from '../../lib/cn'
import { ToneIcon } from '../icons/statusIcons'
import { STATUS_TONE_STYLES, type BadgeTone } from './statusTokens'

export type { BadgeTone }

export interface StatusBadgeProps {
  tone?: BadgeTone
  label: string
  icon?: React.ReactNode
  size?: 'sm' | 'md'
  className?: string
}

export const StatusBadge: React.FC<StatusBadgeProps> = ({
  tone = 'neutral',
  label,
  icon,
  size = 'sm',
  className = '',
}) => (
  <span
    data-status-tone={tone}
    className={cn(
      'loksuno-status-pill inline-flex items-center gap-1.5 rounded-[var(--ls-radius-badge)] border font-medium leading-tight whitespace-nowrap',
      size === 'md' ? 'px-2.5 py-1 text-[13px]' : 'px-2 py-0.5 text-xs',
      STATUS_TONE_STYLES[tone],
      className,
    )}
  >
    {icon ? (
      <span aria-hidden="true" className="inline-flex shrink-0 items-center">
        {icon}
      </span>
    ) : (
      <ToneIcon tone={tone} className={size === 'md' ? 'h-3.5 w-3.5' : 'h-3 w-3'} />
    )}
    <span>{label}</span>
  </span>
)
