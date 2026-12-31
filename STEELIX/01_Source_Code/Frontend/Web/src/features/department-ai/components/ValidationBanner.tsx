import type { DepartmentAgentRevisionRecord, ValidationIssue } from '../types'

interface ValidationBannerProps {
  errorMessage: string | null
  issues: ValidationIssue[]
  warnings?: ValidationIssue[]
}

export function ValidationBanner({ errorMessage, issues, warnings = [] }: ValidationBannerProps) {
  if (!errorMessage && issues.length === 0 && warnings.length === 0) {
    return null
  }

  return (
    <div className="space-y-2" role="region" aria-label="Configuration validation feedback">
      {(errorMessage || issues.length > 0) ? (
        <div
          role="alert"
          className="rounded-lg border border-[var(--ls-state-danger-border)] bg-[var(--ls-state-danger-bg)] p-3 text-xs text-[var(--ls-state-danger-fg)]"
        >
          <p className="font-semibold">{errorMessage || 'Server validation rejected this configuration.'}</p>
          {issues.length > 0 ? (
            <ul className="mt-1.5 list-disc space-y-1 pl-4">
              {issues.map((issue, idx) => (
                <li key={`${issue.field}-${issue.code}-${idx}`}>
                  <code className="font-mono text-[11px]">{issue.field}</code>: {issue.message}
                </li>
              ))}
            </ul>
          ) : null}
        </div>
      ) : null}

      {warnings.length > 0 ? (
        <div className="rounded-lg border border-[var(--ls-state-warning-border)] bg-[var(--ls-state-warning-bg)] p-3 text-xs text-[var(--ls-state-warning-fg)]">
          <p className="font-semibold">Configuration Warnings</p>
          <ul className="mt-1 list-disc space-y-1 pl-4">
            {warnings.map((w, idx) => (
              <li key={`${w.field}-${w.code}-${idx}`}>
                <code className="font-mono text-[11px]">{w.field}</code>: {w.message}
              </li>
            ))}
          </ul>
        </div>
      ) : null}
    </div>
  )
}

interface RevisionHistoryPanelProps {
  revisions: DepartmentAgentRevisionRecord[]
  activeRevisionId: string | null
  onRollback?: (revisionId: string) => void
  rollingBackId?: string | null
}

export function RevisionHistoryPanel({
  revisions,
  activeRevisionId,
  onRollback,
  rollingBackId,
}: RevisionHistoryPanelProps) {
  if (revisions.length === 0) {
    return (
      <p className="text-xs text-[var(--ls-muted)]">
        No immutable revisions published yet for this department. Saving a draft does not publish it to department staff.
      </p>
    )
  }

  return (
    <div className="space-y-2">
      {revisions.map((rev) => {
        const isActive = rev.id === activeRevisionId
        return (
          <div
            key={rev.id}
            className="rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface)] p-3 text-xs"
          >
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <span className="font-semibold text-[var(--ls-ink)]">
                  Revision v{rev.revision_number}
                </span>
                {isActive ? (
                  <span className="rounded border border-[var(--ls-state-success-border)] bg-[var(--ls-state-success-bg)] px-1.5 py-0.5 text-[11px] font-medium text-[var(--ls-state-success-fg)]">
                    Active Published Revision
                  </span>
                ) : null}
                <span className="rounded border border-[var(--ls-border)] bg-[var(--ls-surface-subtle)] px-1.5 py-0.5 text-[11px] text-[var(--ls-muted)]">
                  Immutable
                </span>
              </div>
              <div className="flex items-center gap-2">
                <span className="text-[var(--ls-muted)]">
                  {new Date(rev.published_at).toLocaleString()}
                </span>
                {!isActive && onRollback ? (
                  <button
                    type="button"
                    disabled={rollingBackId === rev.id}
                    onClick={() => onRollback(rev.id)}
                    className="rounded border border-[var(--ls-heading)] bg-[var(--ls-surface)] px-2 py-1 text-[11px] font-semibold text-[var(--ls-heading)] hover:bg-[var(--ls-surface-subtle)] disabled:opacity-50"
                  >
                    {rollingBackId === rev.id ? 'Rolling back…' : `Roll Back to v${rev.revision_number}`}
                  </button>
                ) : null}
              </div>
            </div>
            <div className="mt-1 text-[var(--ls-muted)]">
              Published by {rev.published_by_email || rev.published_by}
              {rev.publish_note ? ` — "${rev.publish_note}"` : ''}
            </div>
            <div className="mt-1 font-mono text-[11px] text-[var(--ls-muted)]">
              Snapshot ID: {rev.id} · SHA-256: {rev.content_sha256.slice(0, 16)}…
            </div>
          </div>
        )
      })}
    </div>
  )
}
