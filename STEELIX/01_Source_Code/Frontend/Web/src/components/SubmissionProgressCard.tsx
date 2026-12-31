import React from 'react'
import { Check, LoaderCircle } from 'lucide-react'
import { DEFAULT_ICON_STROKE } from './icons/iconSizes'

export interface SubmissionProgressCardProps {
  step: 1 | 2 | 3
  trackingRef: string
  departmentName: string
}

/**
 * Shared 3-step post-confirmation animation for both Manual and AI-assisted
 * grievance submissions. Only render AFTER the backend returns HTTP 201.
 */
export const SubmissionProgressCard: React.FC<SubmissionProgressCardProps> = ({
  step,
  trackingRef,
  departmentName,
}) => {
  const steps = [
    { n: 1, label: 'Saving your grievance securely' },
    { n: 2, label: `Routing to ${departmentName}` },
    { n: 3, label: `Generating receipt (${trackingRef})` },
  ]
  const pct = step === 1 ? 35 : step === 2 ? 72 : 100

  return (
    <section
      role="status"
      aria-live="polite"
      data-testid="submission-success-animation"
      className="mx-auto flex min-h-[320px] w-full max-w-[540px] flex-col items-center justify-center rounded-[var(--ls-radius-dialog)] border border-[var(--ls-border)] bg-[var(--ls-surface)] p-7 text-center"
    >
      <div
        className={`mb-4 flex h-12 w-12 items-center justify-center rounded-full border ${
          step === 3
            ? 'border-[var(--ls-state-success-border)] bg-[var(--ls-state-success-bg)] text-[var(--ls-state-success-fg)]'
            : 'border-[var(--ls-border)] bg-[var(--ls-surface-subtle)] text-[var(--ls-ink)]'
        }`}
      >
        {step === 3 ? (
          <Check size={24} strokeWidth={2} aria-hidden="true" />
        ) : (
          <LoaderCircle
            size={24}
            strokeWidth={DEFAULT_ICON_STROKE}
            aria-hidden="true"
            className="motion-safe:animate-spin"
          />
        )}
      </div>
      <h2 className="ls-section-title">
        {step === 3 ? 'Your grievance has been registered.' : 'Submitting your grievance…'}
      </h2>
      <p className="mt-1 text-xs text-[var(--ls-muted)]">
        {step === 3 ? (
          <>
            Tracking ID:{' '}
            <span translate="no" className="notranslate ls-mono font-medium text-[var(--ls-ink)]">
              {trackingRef}
            </span>
          </>
        ) : (
          'Please wait a moment while we prepare your official receipt.'
        )}
      </p>

      <div className="mt-5 h-1.5 w-full overflow-hidden rounded-full bg-[var(--ls-surface-subtle)]">
        <div
          className="h-full rounded-full bg-[var(--ls-brand)] transition-[width] duration-500 ease-out"
          style={{ width: `${pct}%` }}
        />
      </div>

      <ul className="mt-5 w-full space-y-2 text-left text-xs">
        {steps.map((s) => {
          const done = step > s.n || (step === 3 && s.n === 3)
          const active = step === s.n && !done
          return (
            <li
              key={s.n}
              className={`flex items-center gap-2.5 rounded-[var(--ls-radius-button)] border px-3 py-2 ls-transition-color ${
                done
                  ? 'border-[var(--ls-state-success-border)] bg-[var(--ls-state-success-bg)] text-[var(--ls-state-success-fg)]'
                  : active
                    ? 'border-[var(--ls-state-info-border)] bg-[var(--ls-state-info-bg)] font-medium text-[var(--ls-state-info-fg)]'
                    : 'border-[var(--ls-divider)] bg-[var(--ls-surface-subtle)] text-[var(--ls-muted)]'
              }`}
            >
              <span className="inline-flex h-5 w-5 shrink-0 items-center justify-center rounded-full text-[11px] font-semibold ls-tabular">
                {done ? (
                  <Check size={13} strokeWidth={2.25} aria-hidden="true" />
                ) : active ? (
                  <LoaderCircle size={13} strokeWidth={2} aria-hidden="true" className="motion-safe:animate-spin" />
                ) : (
                  s.n
                )}
              </span>
              <span>{s.label}</span>
            </li>
          )
        })}
      </ul>
    </section>
  )
}
