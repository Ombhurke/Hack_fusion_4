import React, { useState } from 'react'
import { PhoneCall } from 'lucide-react'
import {
  fetchVoiceReadiness,
  requestPredefinedCitizenCall,
  type CitizenPredefinedCallResultDto,
  type VoiceReadinessDto,
} from '../features/voice/voiceBridgeApi'
import { DEFAULT_ICON_STROKE } from './icons/iconSizes'
import { Button, ModalDialog } from './ui'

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
        className={`inline-flex h-8 shrink-0 items-center justify-center gap-1.5 rounded-[var(--ls-radius-button)] border border-[var(--ls-border)] bg-[var(--ls-surface)] px-3 text-xs font-medium text-[var(--ls-ink)] ls-transition-color hover:border-[var(--ls-border-strong)] hover:bg-[var(--ls-hover)] ${className}`}
      >
        <PhoneCall
          size={14}
          strokeWidth={DEFAULT_ICON_STROKE}
          aria-hidden="true"
          className="shrink-0 text-[var(--ls-muted)]"
        />
        <span>Call me</span>
      </button>

      <ModalDialog
        open={open}
        onClose={() => {
          if (!submitting) setOpen(false)
        }}
        title="Request voice agent call"
        description="Receive an automated LokSuno call on the predefined phone number"
        icon={<PhoneCall size={16} strokeWidth={DEFAULT_ICON_STROKE} />}
        size="sm"
        dismissible={!submitting}
        footer={
          <>
            <Button variant="secondary" onClick={() => setOpen(false)} disabled={submitting}>
              {result ? 'Done' : 'Cancel'}
            </Button>
            {!result ? (
              <Button
                variant="primary"
                loading={submitting}
                loadingText="Calling…"
                disabled={!canPlaceCall}
                leadingIcon={<PhoneCall size={15} strokeWidth={DEFAULT_ICON_STROKE} />}
                onClick={() => void handlePlaceCall()}
              >
                Place call
              </Button>
            ) : null}
          </>
        }
      >
        <div className="space-y-4">
          {loadingReadiness ? (
            <p className="text-sm text-[var(--ls-muted)]">Checking calling availability…</p>
          ) : readinessError ? (
            <p
              role="alert"
              className="rounded-[var(--ls-radius-card)] border border-[var(--ls-state-danger-border)] bg-[var(--ls-state-danger-bg)] px-3 py-2 text-sm text-[var(--ls-state-danger-fg)]"
            >
              {readinessError}
            </p>
          ) : readiness ? (
            <>
              <dl className="grid grid-cols-2 gap-3 rounded-[var(--ls-radius-card)] border border-[var(--ls-border)] bg-[var(--ls-surface-subtle)] p-4 text-sm">
                <div>
                  <dt className="text-xs text-[var(--ls-muted)]">Destination</dt>
                  <dd className="mt-0.5 font-mono text-[13px] font-medium ls-tabular text-[var(--ls-ink)]">
                    {readiness.predefined_call_number_masked ?? 'Not configured'}
                  </dd>
                </div>
                <div>
                  <dt className="text-xs text-[var(--ls-muted)]">Calls left today</dt>
                  <dd className="mt-0.5 font-medium ls-tabular text-[var(--ls-ink)]">
                    {readiness.budget_remaining_today} / {readiness.daily_call_cap}
                  </dd>
                </div>
              </dl>

              {!readiness.live_calls_enabled || !readiness.predefined_call_configured ? (
                <p className="rounded-[var(--ls-radius-card)] border border-[var(--ls-border)] bg-[var(--ls-surface-subtle)] px-3 py-2 text-sm text-[var(--ls-muted)]">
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
                  className="mt-0.5 h-4 w-4 rounded border-[var(--ls-border-strong)] accent-[var(--ls-brand)]"
                />
                <span>
                  I consent to receive an automated AI voice call on the predefined number shown above.
                </span>
              </label>
            </>
          ) : null}

          {error ? (
            <p
              role="alert"
              className="rounded-[var(--ls-radius-card)] border border-[var(--ls-state-danger-border)] bg-[var(--ls-state-danger-bg)] px-3 py-2 text-sm text-[var(--ls-state-danger-fg)]"
            >
              {error}
            </p>
          ) : null}

          {result ? (
            <div className="rounded-[var(--ls-radius-card)] border border-[var(--ls-state-success-border)] bg-[var(--ls-state-success-bg)] px-3 py-2.5 text-sm text-[var(--ls-state-success-fg)]">
              <p className="font-medium">Call initiated to {result.destination_masked}</p>
              <p className="mt-1 font-mono text-xs ls-tabular opacity-90">
                Session: {result.session_id}
                {result.conversation_id ? ` · Conv: ${result.conversation_id}` : ''}
              </p>
            </div>
          ) : null}
        </div>
      </ModalDialog>
    </>
  )
}
