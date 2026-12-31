import React from 'react'
import { cn } from '../../lib/cn'
import { CloseIcon } from '../Icons'
import { ToneIcon } from '../icons/statusIcons'
import { Button, IconButton } from './Button'
import type { BadgeTone } from './StatusBadge'

export interface InlineNoticeProps {
  tone?: BadgeTone
  title?: string
  description: string
  actionLabel?: string
  onAction?: () => void
  onDismiss?: () => void
  dismissLabel?: string
  className?: string
}

const NOTICE_STYLES: Record<BadgeTone, string> = {
  neutral:
    'border-[var(--ls-state-neutral-border)] bg-[var(--ls-state-neutral-bg)] text-[var(--ls-ink)]',
  info: 'border-[var(--ls-state-info-border)] bg-[var(--ls-state-info-bg)] text-[var(--ls-state-info-fg)]',
  success:
    'border-[var(--ls-state-success-border)] bg-[var(--ls-state-success-bg)] text-[var(--ls-state-success-fg)]',
  warning:
    'border-[var(--ls-state-warning-border)] bg-[var(--ls-state-warning-bg)] text-[var(--ls-state-warning-fg)]',
  danger:
    'border-[var(--ls-state-danger-border)] bg-[var(--ls-state-danger-bg)] text-[var(--ls-state-danger-fg)]',
}

export const InlineNotice: React.FC<InlineNoticeProps> = ({
  tone = 'info',
  title,
  description,
  actionLabel,
  onAction,
  onDismiss,
  dismissLabel = 'Dismiss notice',
  className = '',
}) => {
  const role = tone === 'danger' || tone === 'warning' ? 'alert' : 'status'
  return (
    <div
      role={role}
      data-notice-tone={tone}
      className={cn(
        'flex items-start gap-3 rounded-[var(--ls-radius-card)] border px-4 py-3 text-sm',
        NOTICE_STYLES[tone],
        className,
      )}
    >
      <ToneIcon tone={tone} className="mt-0.5 h-4 w-4" />
      <div className="min-w-0 flex-1 space-y-1">
        {title && <p className="font-medium leading-snug">{title}</p>}
        <p className="text-[13px] leading-relaxed opacity-95">{description}</p>
        {actionLabel && onAction && (
          <div className="pt-1.5">
            <Button size="sm" variant="secondary" onClick={onAction}>
              {actionLabel}
            </Button>
          </div>
        )}
      </div>
      {onDismiss && (
        <IconButton
          label={dismissLabel}
          icon={<CloseIcon className="h-3.5 w-3.5" />}
          size="sm"
          onClick={onDismiss}
        />
      )}
    </div>
  )
}

export interface ToastMessage {
  id: string
  tone?: BadgeTone
  title?: string
  description: string
}

export interface ToastRegionProps {
  toasts: ToastMessage[]
  onDismiss: (id: string) => void
  dismissLabel?: string
  regionLabel?: string
}

export const ToastRegion: React.FC<ToastRegionProps> = ({
  toasts,
  onDismiss,
  dismissLabel = 'Dismiss notification',
  regionLabel = 'Notifications',
}) => {
  if (toasts.length === 0) return null
  return (
    <section
      aria-label={regionLabel}
      aria-live="polite"
      className="fixed bottom-4 right-4 z-50 flex w-full max-w-sm flex-col gap-2 px-4 sm:px-0"
    >
      {toasts.map((toast) => (
        <div
          key={toast.id}
          className="ls-overlay-enter rounded-[var(--ls-radius-card)]"
          style={{ boxShadow: 'var(--ls-shadow-popover)' }}
        >
          <InlineNotice
            tone={toast.tone ?? 'info'}
            title={toast.title}
            description={toast.description}
            onDismiss={() => onDismiss(toast.id)}
            dismissLabel={dismissLabel}
          />
        </div>
      ))}
    </section>
  )
}
