import React from 'react'
import { Inbox } from 'lucide-react'
import { cn } from '../../lib/cn'
import { DEFAULT_ICON_STROKE, ICON_SIZE } from '../icons/iconSizes'

export const Card: React.FC<React.HTMLAttributes<HTMLDivElement>> = ({ className = '', ...props }) => (
  <div
    className={cn(
      'rounded-[var(--ls-radius-card)] border border-[var(--ls-border)] bg-[var(--ls-surface)] text-[var(--ls-ink)]',
      className,
    )}
    {...props}
  />
)

export const CardHeader: React.FC<React.HTMLAttributes<HTMLDivElement>> = ({ className = '', ...props }) => (
  <div className={cn('flex flex-col gap-1 border-b border-[var(--ls-divider)] px-5 py-4', className)} {...props} />
)

export const CardTitle: React.FC<React.HTMLAttributes<HTMLHeadingElement>> = ({ className = '', ...props }) => (
  <h3 className={cn('ls-card-title', className)} {...props} />
)

export const CardDescription: React.FC<React.HTMLAttributes<HTMLParagraphElement>> = ({
  className = '',
  ...props
}) => <p className={cn('text-[13px] leading-5 text-[var(--ls-muted)]', className)} {...props} />

export const CardContent: React.FC<React.HTMLAttributes<HTMLDivElement>> = ({ className = '', ...props }) => (
  <div className={cn('p-5', className)} {...props} />
)

export const CardFooter: React.FC<React.HTMLAttributes<HTMLDivElement>> = ({ className = '', ...props }) => (
  <div
    className={cn(
      'flex flex-wrap items-center justify-end gap-2 border-t border-[var(--ls-divider)] bg-[var(--ls-surface-subtle)] px-5 py-3 rounded-b-[var(--ls-radius-card)]',
      className,
    )}
    {...props}
  />
)

export interface MetricCardProps {
  label: string
  value: React.ReactNode
  hint?: string
  icon?: React.ReactNode
  className?: string
}

export const MetricCard: React.FC<MetricCardProps> = ({ label, value, hint, icon, className = '' }) => (
  <Card className={cn('p-5', className)}>
    <div className="flex items-start justify-between gap-2">
      <span className="text-[13px] font-medium text-[var(--ls-ink-secondary)]">{label}</span>
      {icon && (
        <span aria-hidden="true" className="inline-flex shrink-0 text-[var(--ls-muted)]">
          {icon}
        </span>
      )}
    </div>
    <div className="ls-kpi-value mt-2">{value}</div>
    {hint && <p className="mt-1 text-xs text-[var(--ls-muted)]">{hint}</p>}
  </Card>
)

export interface EmptyStateProps {
  icon?: React.ReactNode
  title: string
  description?: string
  action?: React.ReactNode
  secondaryAction?: React.ReactNode
  className?: string
}

export const EmptyState: React.FC<EmptyStateProps> = ({
  icon,
  title,
  description,
  action,
  secondaryAction,
  className = '',
}) => (
  <div
    className={cn(
      'flex flex-col items-center justify-center rounded-[var(--ls-radius-card)] border border-dashed border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-6 py-10 text-center',
      className,
    )}
  >
    <span aria-hidden="true" className="mb-3 inline-flex text-[var(--ls-muted)]">
      {icon ?? <Inbox size={ICON_SIZE.empty} strokeWidth={1.5} />}
    </span>
    <p className="text-sm font-medium text-[var(--ls-heading)]">{title}</p>
    {description && (
      <p className="mt-1 max-w-sm text-[13px] leading-relaxed text-[var(--ls-muted)]">{description}</p>
    )}
    {(action || secondaryAction) && (
      <div className="mt-4 flex flex-wrap items-center justify-center gap-2">
        {action}
        {secondaryAction}
      </div>
    )}
  </div>
)

export const Skeleton: React.FC<React.HTMLAttributes<HTMLDivElement>> = ({ className = '', ...props }) => (
  <div
    aria-hidden="true"
    className={cn('rounded-[var(--ls-radius-xs)] bg-[var(--ls-hover)] motion-safe:animate-pulse', className)}
    {...props}
  />
)

export const SkeletonText: React.FC<{ lines?: number; className?: string }> = ({
  lines = 3,
  className = '',
}) => (
  <div aria-hidden="true" className={cn('space-y-2', className)}>
    {Array.from({ length: lines }).map((_, idx) => (
      <Skeleton
        key={idx}
        className={cn('h-3.5', idx === lines - 1 ? 'w-2/3' : 'w-full')}
      />
    ))}
  </div>
)

export const MetadataItem: React.FC<{
  label: string
  value: React.ReactNode
  icon?: React.ReactNode
  mono?: boolean
  className?: string
}> = ({ label, value, icon, mono = false, className = '' }) => (
  <div className={cn('min-w-0 space-y-0.5', className)}>
    <dt className="flex items-center gap-1.5 text-xs text-[var(--ls-muted)]">
      {icon && (
        <span aria-hidden="true" className="inline-flex shrink-0 items-center">
          {icon}
        </span>
      )}
      <span>{label}</span>
    </dt>
    <dd className={cn('text-sm text-[var(--ls-ink)]', mono && 'ls-mono')}>{value}</dd>
  </div>
)

export { DEFAULT_ICON_STROKE }
