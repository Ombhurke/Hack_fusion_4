'use client'
import React, { useEffect, useState } from 'react'
import {
  fetchVoiceReadiness,
  requestPredefinedCitizenCall,
  type CitizenPredefinedCallResultDto,
  type VoiceReadinessDto,
} from '../features/voice/voiceBridgeApi'

export interface AgentCallButtonProps {
  language?: 'en' | 'hi' | 'mr'
  caseRef?: string | null
  className?: string
}

/**
 * Static citizen header control to request an outbound LokSuno AI voice callback
 * strictly to the server-configured predefined number.
 * Never exposes credentials or arbitrary phone destinations.
 */
export const AgentCallButton: React.FC<AgentCallButtonProps> = ({
  language = 'en',
  caseRef = null,
  className = '',
}) => {
  const [open, setOpen] = useState(false)
  const [loadingReadiness, setLoadingReadiness] = useState(false)
  const [readiness, setReadiness] = useState<VoiceReadinessDto | null>(null)
  const [readinessError, setReadinessError] = useState<string | null>(null)
  const [consent, setConsent] = useState(false)
  const [submitting, setSubmitting] = useState(false)
  const [result, setResult] = useState<CitizenPredefinedCallResultDto | null>(null)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    if (!open) return
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape' && !submitting) setOpen(false)
    }
    document.addEventListener('keydown', onKeyDown)
    return () => document.removeEventListener('keydown', onKeyDown)
  }, [open, submitting])

  const openDialog = () => {
    setOpen(true)
    setConsent(false)
    setError(null)
    setResult(null)
    setReadinessError(null)
    setLoadingReadiness(true)
    void fetchVoiceReadiness()
      .then((data) => setReadiness(data))
      .catch((err: unknown) => {
        setReadinessError(err instanceof Error ? err.message : 'Voice status unavailable.')
      })
      .finally(() => setLoadingReadiness(false))
  }

  const canPlaceCall = Boolean(
    readiness &&
      readiness.integration_enabled &&
      readiness.live_calls_enabled &&
      readiness.predefined_call_configured &&
      readiness.budget_remaining_today > 0 &&
      consent &&
      !submitting,
  )

  const handlePlaceCall = async () => {
    if (!canPlaceCall) return
    setSubmitting(true)
    setError(null)
    setResult(null)
    try {
      const res = await requestPredefinedCitizenCall({
        consent_confirmed: true,
        language,
        case_ref: caseRef,
      })
      setResult(res)
      setReadiness((prev) =>
        prev ? { ...prev, budget_remaining_today: res.budget_remaining_today } : prev,
      )
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : 'Could not place the voice call.')
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <>
      <button
        type="button"
        data-support-target="citizen.agent_call_button"
        onClick={openDialog}
        title="Request a call from the LokSuno voice agent"
        aria-haspopup="dialog"
        aria-expanded={open}
        className={`inline-flex h-8 shrink-0 items-center justify-center gap-1.5 rounded-full border border-[var(--ls-divider)] bg-[var(--ls-surface)] px-3 text-xs font-medium text-[var(--ls-ink)] transition-colors hover:bg-[var(--ls-hover)] focus:outline-none focus:ring-2 focus:ring-[var(--ls-brand)]/40 ${className}`}
      >
        <svg
          viewBox="0 0 24 24"
          fill="none"
          stroke="currentColor"
          strokeWidth={1.75}
          strokeLinecap="round"
          strokeLinejoin="round"
          className="h-3.5 w-3.5 shrink-0 text-[var(--ls-muted)]"
          aria-hidden="true"
        >
          <path d="M22 16.92v3a2 2 0 0 1-2.18 2 19.79 19.79 0 0 1-8.63-3.07 19.5 19.5 0 0 1-6-6 19.79 19.79 0 0 1-3.07-8.67A2 2 0 0 1 4.11 2h3a2 2 0 0 1 2 1.72c.127.96.361 1.903.7 2.81a2 2 0 0 1-.45 2.11L8.09 9.91a16 16 0 0 0 6 6l1.27-1.27a2 2 0 0 1 2.11-.45c.907.339 1.85.573 2.81.7A2 2 0 0 1 22 16.92z" />
        </svg>
        <span>Call me</span>
      </button>

      {open ? (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/40 p-4"
          onClick={(e) => {
            if (e.target === e.currentTarget && !submitting) setOpen(false)
          }}
        >
          <div
            role="dialog"
            aria-modal="true"
            aria-labelledby="agent-call-dialog-title"
            className="w-full max-w-md rounded-2xl border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-6 text-[var(--ls-ink)] shadow-lg"
          >
            <div className="flex items-start justify-between gap-4">
              <div>
                <h2
                  id="agent-call-dialog-title"
                  className="text-lg font-semibold leading-6 text-[var(--ls-ink)]"
                >
                  Request voice agent call
                </h2>
                <p className="mt-1 text-sm text-[var(--ls-muted)]">
                  Receive an automated LokSuno call on the predefined phone number
                </p>
              </div>
              <button
                type="button"
                onClick={() => setOpen(false)}
                disabled={submitting}
                aria-label="Close dialog"
                className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-lg border border-transparent text-[var(--ls-muted)] transition-colors hover:bg-[var(--ls-hover)] hover:text-[var(--ls-ink)] focus:outline-none focus:ring-2 focus:ring-[var(--ls-brand)]/40"
              >
                <svg
                  viewBox="0 0 24 24"
                  fill="none"
                  stroke="currentColor"
                  strokeWidth={1.75}
                  strokeLinecap="round"
                  strokeLinejoin="round"
                  className="h-4 w-4"
                  aria-hidden="true"
                >
                  <path d="M18 6 6 18M6 6l12 12" />
                </svg>
              </button>
            </div>

            <div className="mt-5 space-y-4">
              {loadingReadiness ? (
                <p className="text-sm text-[var(--ls-muted)]">Checking calling availability…</p>
              ) : readinessError ? (
                <p className="rounded-lg border border-red-200 bg-red-50 px-3 py-2 text-sm text-red-700">
                  {readinessError}
                </p>
              ) : readiness ? (
                <>
                  <dl className="grid grid-cols-2 gap-3 rounded-xl border border-[var(--ls-divider)] p-4 text-sm">
                    <div>
                      <dt className="text-xs text-[var(--ls-muted)]">Destination</dt>
                      <dd className="mt-0.5 font-medium tabular-nums text-[var(--ls-ink)]">
                        {readiness.predefined_call_number_masked ?? 'Not configured'}
                      </dd>
                    </div>
                    <div>
                      <dt className="text-xs text-[var(--ls-muted)]">Calls left today</dt>
                      <dd className="mt-0.5 font-medium tabular-nums text-[var(--ls-ink)]">
                        {readiness.budget_remaining_today} / {readiness.daily_call_cap}
                      </dd>
                    </div>
                  </dl>

                  {!readiness.live_calls_enabled || !readiness.predefined_call_configured ? (
                    <p className="rounded-lg border border-[var(--ls-divider)] bg-[var(--ls-canvas)] px-3 py-2 text-sm text-[var(--ls-muted)]">
                      {!readiness.live_calls_enabled
                        ? 'Outbound calling is currently disabled on the server.'
                        : 'The predefined destination number is not configured yet.'}
                    </p>
                  ) : null}

                  <label className="flex cursor-pointer items-start gap-2.5 text-sm text-[var(--ls-ink)]">
                    <input
                      type="checkbox"
                      checked={consent}
                      onChange={(e) => setConsent(e.target.checked)}
                      disabled={submitting || !readiness.live_calls_enabled}
                      className="mt-0.5 h-4 w-4 rounded border-[var(--ls-divider)]"
                    />
                    <span>
                      I consent to receive an automated AI voice call on the predefined number
                      shown above.
                    </span>
                  </label>
                </>
              ) : null}

              {error ? (
                <p className="rounded-lg border border-red-200 bg-red-50 px-3 py-2 text-sm text-red-700">
                  {error}
                </p>
              ) : null}

              {result ? (
                <div className="rounded-lg border border-emerald-200 bg-emerald-50 px-3 py-2.5 text-sm text-emerald-800">
                  <p className="font-medium">Call initiated to {result.destination_masked}</p>
                  <p className="mt-1 text-xs tabular-nums text-emerald-700">
                    Session: {result.session_id}
                    {result.conversation_id ? ` · Conv: ${result.conversation_id}` : ''}
                  </p>
                </div>
              ) : null}
            </div>

            <div className="mt-6 flex items-center justify-end gap-2">
              <button
                type="button"
                onClick={() => setOpen(false)}
                disabled={submitting}
                className="inline-flex min-h-[44px] items-center justify-center rounded-lg border border-[var(--ls-divider)] bg-[var(--ls-surface)] px-4 text-sm font-medium text-[var(--ls-ink)] transition-colors hover:bg-[var(--ls-hover)] focus:outline-none focus:ring-2 focus:ring-[var(--ls-brand)]/40"
              >
                {result ? 'Done' : 'Cancel'}
              </button>
              {!result ? (
                <button
                  type="button"
                  onClick={() => void handlePlaceCall()}
                  disabled={!canPlaceCall}
                  className="inline-flex min-h-[44px] items-center justify-center rounded-lg bg-[var(--ls-brand)] px-4 text-sm font-medium text-[var(--ls-on-brand)] transition-opacity hover:opacity-90 disabled:cursor-not-allowed disabled:opacity-45 focus:outline-none focus:ring-2 focus:ring-[var(--ls-brand)]/40"
                >
                  {submitting ? 'Calling…' : 'Place call'}
                </button>
              ) : null}
            </div>
          </div>
        </div>
      ) : null}
    </>
  )
}
