import React from 'react'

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
      className="mx-auto flex min-h-[320px] w-full max-w-[540px] flex-col items-center justify-center rounded-2xl border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-7 text-center shadow-sm"
    >
      <div className="mb-4 flex h-14 w-14 items-center justify-center rounded-full border border-[#BBD7EE] bg-[#E3F1FC] text-[#1D5B79]">
        {step === 3 ? (
          <svg
            viewBox="0 0 24 24"
            className="h-7 w-7"
            fill="none"
            stroke="currentColor"
            strokeWidth="2.5"
            aria-hidden="true"
          >
            <path d="M5 13l4 4L19 7" strokeLinecap="round" strokeLinejoin="round" />
          </svg>
        ) : (
          <svg viewBox="0 0 24 24" className="h-7 w-7 animate-spin" fill="none" aria-hidden="true">
            <circle cx="12" cy="12" r="9" stroke="currentColor" strokeOpacity="0.25" strokeWidth="3" />
            <path d="M21 12a9 9 0 0 0-9-9" stroke="currentColor" strokeWidth="3" strokeLinecap="round" />
          </svg>
        )}
      </div>
      <h2 className="ls-serif text-xl font-bold text-[var(--ls-ink)]">
        {step === 3 ? 'Your grievance has been registered.' : 'Submitting your grievance...'}
      </h2>
      <p className="mt-1 text-xs text-[var(--ls-muted)]">
        {step === 3 ? (
          <>
            Tracking ID:{' '}
            <span translate="no" className="notranslate font-mono font-semibold text-[var(--ls-ink)]">
              {trackingRef}
            </span>
          </>
        ) : (
          'Please wait a moment while we prepare your official receipt.'
        )}
      </p>

      <div className="mt-5 h-2 w-full overflow-hidden rounded-full bg-[var(--ls-surface-subtle)]">
        <div
          className="h-full rounded-full bg-[var(--ls-brand)] transition-all duration-700 ease-out"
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
              className={`flex items-center gap-2.5 rounded-lg border px-3 py-2 transition-colors ${
                done
                  ? 'border-emerald-200 bg-emerald-50/70 text-emerald-900'
                  : active
                    ? 'border-[#BBD7EE] bg-[#E3F1FC] font-semibold text-[#12263A]'
                    : 'border-[var(--ls-divider)] bg-[var(--ls-canvas)] text-[var(--ls-muted)]'
              }`}
            >
              <span className="inline-flex h-5 w-5 shrink-0 items-center justify-center rounded-full text-[11px] font-bold">
                {done ? '✓' : active ? '•' : s.n}
              </span>
              <span>{s.label}</span>
            </li>
          )
        })}
      </ul>
    </section>
  )
}
