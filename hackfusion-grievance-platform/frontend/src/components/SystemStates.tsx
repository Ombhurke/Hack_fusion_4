import React from 'react'

export interface StateCardAction {
  label: string
  onClick?: () => void
  href?: string
  variant?: 'primary' | 'secondary'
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
    className="rounded-xl border border-[#e5e5e5] bg-white p-6 shadow-xs sm:p-8 space-y-4 animate-pulse"
  >
    <div className="h-4 w-40 rounded bg-[#e5e5e5]" />
    <div className="space-y-2.5">
      <div className="h-3.5 w-full rounded bg-[#e5e5e5]" />
      <div className="h-3.5 w-5/6 rounded bg-[#e5e5e5]" />
      <div className="h-3.5 w-2/3 rounded bg-[#14213d]/15" />
    </div>
    <span className="sr-only">{title}</span>
    <span className="sr-only">{description}</span>
  </div>
)

export const EmptyStateCard: React.FC<{
  title: string
  description: string
  primaryAction?: StateCardAction
  secondaryAction?: StateCardAction
}> = ({ title, description, primaryAction, secondaryAction }) => (
  <div className="rounded-xl border border-dashed border-[var(--ls-border)] bg-[var(--ls-surface)] p-8 text-center shadow-xs">
    <h2 className="text-base font-semibold text-[var(--ls-ink)]">{title}</h2>
    <p className="mx-auto mt-1.5 max-w-md text-sm text-[var(--ls-muted)]">{description}</p>
    {(primaryAction || secondaryAction) && (
      <div className="mt-5 flex flex-wrap justify-center gap-2.5">
        {primaryAction &&
          (primaryAction.href ? (
            <a
              href={primaryAction.href}
              className="rounded-lg bg-[var(--ls-brand-800)] px-4 py-2 text-sm font-semibold text-white hover:bg-[var(--ls-brand-700)]"
            >
              {primaryAction.label}
            </a>
          ) : (
            <button
              type="button"
              onClick={primaryAction.onClick}
              className="rounded-lg bg-[var(--ls-brand-800)] px-4 py-2 text-sm font-semibold text-white hover:bg-[var(--ls-brand-700)]"
            >
              {primaryAction.label}
            </button>
          ))}
        {secondaryAction &&
          (secondaryAction.href ? (
            <a
              href={secondaryAction.href}
              className="rounded-lg border border-[var(--ls-border)] bg-white px-4 py-2 text-sm font-medium text-[var(--ls-ink)] hover:bg-[var(--ls-brand-50)]"
            >
              {secondaryAction.label}
            </a>
          ) : (
            <button
              type="button"
              onClick={secondaryAction.onClick}
              className="rounded-lg border border-[var(--ls-border)] bg-white px-4 py-2 text-sm font-medium text-[var(--ls-ink)] hover:bg-[var(--ls-brand-50)]"
            >
              {secondaryAction.label}
            </button>
          ))}
      </div>
    )}
  </div>
)

export type SystemErrorCode = 401 | 403 | 404 | 429 | 500 | 503 | 'offline'

const ERROR_DEFAULTS: Record<SystemErrorCode, { title: string; description: string }> = {
  401: {
    title: 'Session expired (401)',
    description: 'Your session has expired or you are not signed in. Please sign in again to continue.',
  },
  403: {
    title: 'Access denied (403)',
    description: 'You do not have permission to view this section or perform this action.',
  },
  404: {
    title: 'Page or record not found (404)',
    description: 'The requested page or grievance reference could not be found.',
  },
  429: {
    title: 'Too many requests (429)',
    description: 'Please wait a moment before trying again.',
  },
  500: {
    title: 'Unexpected server error (500)',
    description: 'Something went wrong while processing your request. Your unsaved input has not been discarded.',
  },
  503: {
    title: 'Service temporarily unavailable (503)',
    description: 'This service is currently unavailable. Standard grievance registration remains available.',
  },
  offline: {
    title: 'You are currently offline',
    description: 'Network connectivity is unavailable. Local drafts remain saved on this device until you reconnect.',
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
  return (
    <div
      role="alert"
      className="mx-auto max-w-lg rounded-xl border border-red-200 bg-[var(--ls-surface)] p-6 text-center shadow-xs sm:p-8"
    >
      <span className="inline-flex rounded-full bg-red-50 px-2.5 py-0.5 text-xs font-semibold text-[var(--ls-danger)]">
        {code === 'offline' ? 'Offline' : `HTTP ${code}`}
      </span>
      <h1 className="mt-3 text-lg font-bold text-[var(--ls-ink)]">{title ?? defaults.title}</h1>
      <p className="mt-1.5 text-sm text-[var(--ls-muted)]">{description ?? defaults.description}</p>
      {(primaryAction || secondaryAction) && (
        <div className="mt-5 flex flex-wrap justify-center gap-2.5">
          {primaryAction &&
            (primaryAction.href ? (
              <a
                href={primaryAction.href}
                className="rounded-lg bg-[var(--ls-brand-800)] px-4 py-2 text-sm font-semibold text-white hover:bg-[var(--ls-brand-700)]"
              >
                {primaryAction.label}
              </a>
            ) : (
              <button
                type="button"
                onClick={primaryAction.onClick}
                className="rounded-lg bg-[var(--ls-brand-800)] px-4 py-2 text-sm font-semibold text-white hover:bg-[var(--ls-brand-700)]"
              >
                {primaryAction.label}
              </button>
            ))}
          {secondaryAction &&
            (secondaryAction.href ? (
              <a
                href={secondaryAction.href}
                className="rounded-lg border border-[var(--ls-border)] bg-white px-4 py-2 text-sm font-medium text-[var(--ls-ink)] hover:bg-[var(--ls-brand-50)]"
              >
                {secondaryAction.label}
              </a>
            ) : (
              <button
                type="button"
                onClick={secondaryAction.onClick}
                className="rounded-lg border border-[var(--ls-border)] bg-white px-4 py-2 text-sm font-medium text-[var(--ls-ink)] hover:bg-[var(--ls-brand-50)]"
              >
                {secondaryAction.label}
              </button>
            ))}
        </div>
      )}
    </div>
  )
}

export const HumanSupportQueueCard: React.FC<{
  onUseStandardForm?: () => void
}> = ({ onUseStandardForm }) => (
  <div className="rounded-xl border border-[var(--ls-border)] bg-[var(--ls-brand-50)] p-5 text-sm text-[var(--ls-ink)]">
    <p className="font-semibold text-[var(--ls-brand-900)]">Human Support &amp; Callback</p>
    <p className="mt-1 text-xs text-[var(--ls-muted)]">
      Live human-support agent queuing is not yet connected in this environment. You can submit your
      grievance directly using the standard guided form, or call 112 for emergencies.
    </p>
    {onUseStandardForm && (
      <button
        type="button"
        onClick={onUseStandardForm}
        className="mt-3 rounded-lg bg-[var(--ls-brand-800)] px-3.5 py-1.5 text-xs font-semibold text-white hover:bg-[var(--ls-brand-700)]"
      >
        Open Standard Grievance Form
      </button>
    )}
  </div>
)
