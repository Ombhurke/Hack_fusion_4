import React from 'react'
import {
  Ban,
  CircleAlert,
  Clock3,
  Inbox,
  LockKeyhole,
  PhoneCall,
  SearchX,
  ServerCrash,
  ShieldAlert,
  WifiOff,
  type LucideIcon,
} from 'lucide-react'
import { DEFAULT_ICON_STROKE, ICON_SIZE } from './icons/iconSizes'
import { Button } from './ui/Button'

export interface StateCardAction {
  label: string
  onClick?: () => void
  href?: string
  variant?: 'primary' | 'secondary'
  icon?: React.ReactNode
}

const LINK_ACTION_BASE =
  'inline-flex min-h-9 items-center justify-center gap-2 rounded-[var(--ls-radius-button)] px-3.5 py-2 text-sm font-medium ls-transition-color'

const renderAction = (action: StateCardAction, isPrimary: boolean) => {
  if (action.href) {
    return (
      <a
        href={action.href}
        className={`${LINK_ACTION_BASE} ${
          isPrimary
            ? 'bg-[var(--ls-brand)] text-[var(--ls-on-brand)] hover:bg-[var(--ls-brand-hover)]'
            : 'border border-[var(--ls-border)] bg-[var(--ls-surface)] text-[var(--ls-ink)] hover:bg-[var(--ls-hover)]'
        }`}
      >
        {action.icon ? (
          <span aria-hidden="true" className="inline-flex shrink-0 items-center">
            {action.icon}
          </span>
        ) : null}
        <span>{action.label}</span>
      </a>
    )
  }
  return (
    <Button
      variant={isPrimary ? 'primary' : 'secondary'}
      leadingIcon={action.icon}
      onClick={action.onClick}
    >
      {action.label}
    </Button>
  )
}

export const LoadingStateCard: React.FC<{
  title?: string
  description?: string
}> = ({
  title = 'Loading information',
  description = 'Please wait while LokSuno loads the latest records.',
}) => (
  <div
    role="status"
    aria-live="polite"
    aria-label={title}
    className="space-y-4 rounded-[var(--ls-radius-card)] border border-[var(--ls-border)] bg-[var(--ls-surface)] p-6 sm:p-8"
  >
    <div className="motion-safe:animate-pulse space-y-3">
      <div className="h-4 w-40 rounded-[var(--ls-radius-xs)] bg-[var(--ls-hover)]" />
      <div className="space-y-2.5">
        <div className="h-3.5 w-full rounded-[var(--ls-radius-xs)] bg-[var(--ls-hover)]" />
        <div className="h-3.5 w-5/6 rounded-[var(--ls-radius-xs)] bg-[var(--ls-hover)]" />
        <div className="h-3.5 w-2/3 rounded-[var(--ls-radius-xs)] bg-[var(--ls-surface-subtle)]" />
      </div>
    </div>
    <span className="sr-only">{title}</span>
    <span className="sr-only">{description}</span>
  </div>
)

export const EmptyStateCard: React.FC<{
  title: string
  description: string
  icon?: React.ReactNode
  primaryAction?: StateCardAction
  secondaryAction?: StateCardAction
}> = ({ title, description, icon, primaryAction, secondaryAction }) => (
  <div className="rounded-[var(--ls-radius-card)] border border-dashed border-[var(--ls-border-strong)] bg-[var(--ls-surface)] p-8 text-center">
    <div
      aria-hidden="true"
      className="mx-auto mb-3 inline-flex h-11 w-11 items-center justify-center rounded-[var(--ls-radius-card)] border border-[var(--ls-border)] bg-[var(--ls-surface-subtle)] text-[var(--ls-muted)]"
    >
      {icon ?? <Inbox size={ICON_SIZE.section} strokeWidth={DEFAULT_ICON_STROKE} />}
    </div>
    <h2 className="text-base font-medium text-[var(--ls-heading)]">{title}</h2>
    <p className="mx-auto mt-1.5 max-w-md text-sm leading-relaxed text-[var(--ls-muted)]">
      {description}
    </p>
    {(primaryAction || secondaryAction) && (
      <div className="mt-5 flex flex-wrap justify-center gap-2.5">
        {primaryAction ? renderAction(primaryAction, true) : null}
        {secondaryAction ? renderAction(secondaryAction, false) : null}
      </div>
    )}
  </div>
)

export const UnavailableStateCard: React.FC<{
  title: string
  description: string
  badgeLabel?: string
  primaryAction?: StateCardAction
  secondaryAction?: StateCardAction
}> = ({
  title,
  description,
  badgeLabel = 'Unavailable',
  primaryAction,
  secondaryAction,
}) => (
  <div
    role="status"
    className="rounded-[var(--ls-radius-card)] border border-[var(--ls-border)] bg-[var(--ls-surface-subtle)] p-6 text-center sm:p-8"
  >
    <span className="inline-flex items-center gap-1.5 rounded-[var(--ls-radius-badge)] border border-[var(--ls-state-neutral-border)] bg-[var(--ls-state-neutral-bg)] px-2 py-0.5 text-xs font-medium text-[var(--ls-state-neutral-fg)]">
      <Ban size={12} strokeWidth={DEFAULT_ICON_STROKE} aria-hidden="true" />
      <span>{badgeLabel}</span>
    </span>
    <h2 className="mt-3 text-base font-medium text-[var(--ls-heading)]">{title}</h2>
    <p className="mx-auto mt-1.5 max-w-md text-sm leading-relaxed text-[var(--ls-muted)]">
      {description}
    </p>
    {(primaryAction || secondaryAction) && (
      <div className="mt-5 flex flex-wrap justify-center gap-2.5">
        {primaryAction ? renderAction(primaryAction, true) : null}
        {secondaryAction ? renderAction(secondaryAction, false) : null}
      </div>
    )}
  </div>
)

export type SystemErrorCode = 401 | 403 | 404 | 429 | 500 | 503 | 'offline'

const ERROR_DEFAULTS: Record<SystemErrorCode, { title: string; description: string; icon: LucideIcon }> = {
  401: {
    title: 'Session expired (401)',
    description: 'Your session has expired or you are not signed in. Please sign in again to continue.',
    icon: LockKeyhole,
  },
  403: {
    title: 'Access denied (403)',
    description: 'You do not have permission to view this section or perform this action.',
    icon: ShieldAlert,
  },
  404: {
    title: 'Page or record not found (404)',
    description: 'The requested page or grievance reference could not be found.',
    icon: SearchX,
  },
  429: {
    title: 'Too many requests (429)',
    description: 'Please wait a moment before trying again.',
    icon: Clock3,
  },
  500: {
    title: 'Unexpected server error (500)',
    description: 'Something went wrong while processing your request. Your unsaved input has not been discarded.',
    icon: ServerCrash,
  },
  503: {
    title: 'Service temporarily unavailable (503)',
    description: 'This service is currently unavailable. Standard grievance registration remains available.',
    icon: CircleAlert,
  },
  offline: {
    title: 'You are currently offline',
    description: 'Network connectivity is unavailable. Local drafts remain saved on this device until you reconnect.',
    icon: WifiOff,
  },
}

export const ErrorStateCard: React.FC<{
  code: SystemErrorCode
  title?: string
  description?: string
  primaryAction?: StateCardAction
  secondaryAction?: StateCardAction
}> = ({ code, title, description, primaryAction, secondaryAction }) => {
  const defaults = ERROR_DEFAULTS[code]
  const ErrorIcon = defaults.icon
  const codeBadge = code === 'offline' ? 'Offline' : `HTTP ${code}`
  return (
    <div
      role="alert"
      className="mx-auto max-w-lg rounded-[var(--ls-radius-card)] border border-[var(--ls-state-danger-border)] bg-[var(--ls-surface)] p-6 text-center sm:p-8"
    >
      <div
        aria-hidden="true"
        className="mx-auto mb-3 inline-flex h-11 w-11 items-center justify-center rounded-[var(--ls-radius-card)] border border-[var(--ls-state-danger-border)] bg-[var(--ls-state-danger-bg)] text-[var(--ls-state-danger-fg)]"
      >
        <ErrorIcon size={ICON_SIZE.section} strokeWidth={DEFAULT_ICON_STROKE} />
      </div>
      <div>
        <span className="inline-flex rounded-[var(--ls-radius-badge)] border border-[var(--ls-state-danger-border)] bg-[var(--ls-state-danger-bg)] px-2 py-0.5 font-mono text-xs font-medium text-[var(--ls-state-danger-fg)] ls-tabular">
          {codeBadge}
        </span>
      </div>
      <h1 className="mt-3 text-lg font-semibold text-[var(--ls-heading)]">
        {title ?? defaults.title}
      </h1>
      <p className="mt-1.5 text-sm leading-relaxed text-[var(--ls-muted)]">
        {description ?? defaults.description}
      </p>
      {(primaryAction || secondaryAction) && (
        <div className="mt-5 flex flex-wrap justify-center gap-2.5">
          {primaryAction ? renderAction(primaryAction, true) : null}
          {secondaryAction ? renderAction(secondaryAction, false) : null}
        </div>
      )}
    </div>
  )
}

const SUPPORT_CARD_TITLE = 'Human Support & Callback'
const SUPPORT_CARD_BODY =
  'Live human-support agent queuing is not yet connected in this environment. You can submit your grievance directly using the standard guided form, or call 112 for emergencies.'
const SUPPORT_CARD_CTA = 'Open Standard Grievance Form'

export const HumanSupportQueueCard: React.FC<{
  onUseStandardForm?: () => void
}> = ({ onUseStandardForm }) => (
  <div className="rounded-[var(--ls-radius-card)] border border-[var(--ls-border)] bg-[var(--ls-surface-subtle)] p-5 text-sm text-[var(--ls-ink)]">
    <div className="flex items-start gap-2.5">
      <PhoneCall
        size={16}
        strokeWidth={DEFAULT_ICON_STROKE}
        aria-hidden="true"
        className="mt-0.5 shrink-0 text-[var(--ls-ink-secondary)]"
      />
      <div className="min-w-0 flex-1">
        <p className="font-medium text-[var(--ls-heading)]">{SUPPORT_CARD_TITLE}</p>
        <p className="mt-1 text-xs leading-relaxed text-[var(--ls-muted)]">{SUPPORT_CARD_BODY}</p>
        {onUseStandardForm && (
          <div className="mt-3">
            <Button variant="primary" size="sm" onClick={onUseStandardForm}>
              {SUPPORT_CARD_CTA}
            </Button>
          </div>
        )}
      </div>
    </div>
  </div>
)
