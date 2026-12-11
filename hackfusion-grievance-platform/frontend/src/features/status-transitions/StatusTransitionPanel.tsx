import React, { useEffect, useId, useState } from 'react'
import { useLocale } from '../../i18n/localeContextState'
import { commitStatusTransition, fetchAllowedTransitions } from './api'
import type { AllowedTransitionsResponse, TransitionResponse } from './types'

export interface StatusTransitionPanelProps {
  grievanceRefOrId: string
  onTransitioned?: (result: TransitionResponse) => void
  onConflictRefreshed?: () => void
}

export const StatusTransitionPanel: React.FC<StatusTransitionPanelProps> = ({
  grievanceRefOrId,
  onTransitioned,
  onConflictRefreshed,
}) => {
  const { t } = useLocale()
  const nextStatusId = useId()
  const reasonId = useId()
  const noteId = useId()
  const [data, setData] = useState<AllowedTransitionsResponse | null>(null)
  const [selectedStatus, setSelectedStatus] = useState('')
  const [reasonCode, setReasonCode] = useState('')
  const [safeNote, setSafeNote] = useState('')
  const [loading, setLoading] = useState(true)
  const [submitting, setSubmitting] = useState(false)
  const [errorMsg, setErrorMsg] = useState<string | null>(null)
  const [successMsg, setSuccessMsg] = useState<string | null>(null)

  useEffect(() => {
    let cancelled = false
    fetchAllowedTransitions(grievanceRefOrId)
      .then((res) => {
        if (cancelled) return
        setData(res)
        setSelectedStatus(res.allowed_transitions[0]?.to_status ?? '')
        setErrorMsg(null)
      })
      .catch((err) => {
        if (!cancelled) {
          setErrorMsg(err instanceof Error ? err.message : t('statusTransitions.loadError'))
        }
      })
      .finally(() => {
        if (!cancelled) setLoading(false)
      })
    return () => {
      cancelled = true
    }
  }, [grievanceRefOrId, t])

  const allowedTransitions = data?.allowed_transitions ?? []
  const activeOption = allowedTransitions.find((opt) => opt.to_status === selectedStatus)

  async function handleSubmit(event: React.FormEvent) {
    event.preventDefault()
    if (!data || !selectedStatus) return
    setSubmitting(true)
    setErrorMsg(null)
    setSuccessMsg(null)
    try {
      const updated = await commitStatusTransition(grievanceRefOrId, {
        to_status: selectedStatus,
        reason_code: reasonCode.trim() || undefined,
        safe_note: safeNote.trim() || undefined,
        expected_version: data.version,
      })
      setSuccessMsg(t('statusTransitions.successMessage', { status: updated.status_label }))
      setReasonCode('')
      setSafeNote('')
      const refreshed = await fetchAllowedTransitions(grievanceRefOrId)
      setData(refreshed)
      setSelectedStatus(refreshed.allowed_transitions[0]?.to_status ?? '')
      onTransitioned?.(updated)
    } catch (err) {
      const status =
        err && typeof err === 'object' && 'status' in err ? Number((err as { status: unknown }).status) : 0
      if (status === 409) {
        try {
          const refreshed = await fetchAllowedTransitions(grievanceRefOrId)
          setData(refreshed)
          setSelectedStatus(refreshed.allowed_transitions[0]?.to_status ?? '')
          onConflictRefreshed?.()
        } catch {
          // Keep existing notice if refresh also fails
        }
        setErrorMsg(
          'Case state changed concurrently (409). Latest status and version loaded — please review before submitting again.',
        )
      } else {
        setErrorMsg(err instanceof Error ? err.message : t('statusTransitions.submitError'))
      }
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <section
      aria-labelledby="status-transition-heading"
      className="rounded-lg border border-[var(--ls-border)] bg-white p-4 shadow-sm"
    >
      <h2 id="status-transition-heading" className="text-lg font-semibold text-[var(--ls-ink)]">
        {t('statusTransitions.heading')}
      </h2>

      {loading ? <p className="mt-2 text-sm text-[var(--ls-muted)]">{t('statusTransitions.loading')}</p> : null}

      {errorMsg ? (
        <div role="alert" className="mt-3 rounded border border-red-300 bg-red-50 p-3 text-sm text-red-900">
          {errorMsg}
        </div>
      ) : null}

      {successMsg ? (
        <div
          role="status"
          className="mt-3 rounded border border-emerald-300 bg-emerald-50 p-3 text-sm text-emerald-950"
        >
          {successMsg}
        </div>
      ) : null}

      {data ? (
        <form onSubmit={handleSubmit} className="mt-3 space-y-3">
          <p className="text-sm text-[var(--ls-ink)]">
            {t('statusTransitions.currentStatusLabel')}:{' '}
            <strong>{data.current_label}</strong> (v{data.version})
          </p>

          {allowedTransitions.length === 0 ? (
            <p className="text-sm text-[var(--ls-muted)]">{t('statusTransitions.noTransitions')}</p>
          ) : (
            <>
              <div>
                <label htmlFor={nextStatusId} className="block text-sm font-medium text-[var(--ls-ink)]">
                  {t('statusTransitions.nextStatusLabel')}
                </label>
                <select
                  id={nextStatusId}
                  value={selectedStatus}
                  onChange={(event) => setSelectedStatus(event.target.value)}
                  className="mt-1 w-full rounded-md border border-[var(--ls-border)] bg-white px-3 py-2 text-sm text-[var(--ls-ink)]"
                >
                  {allowedTransitions.map((opt) => (
                    <option key={opt.to_status} value={opt.to_status}>
                      {opt.label}
                    </option>
                  ))}
                </select>
              </div>

              <div>
                <label htmlFor={reasonId} className="block text-sm font-medium text-[var(--ls-ink)]">
                  {t('statusTransitions.reasonLabel')}
                  {activeOption?.requires_reason ? ' *' : ''}
                </label>
                <input
                  id={reasonId}
                  type="text"
                  required={Boolean(activeOption?.requires_reason)}
                  value={reasonCode}
                  onChange={(event) => setReasonCode(event.target.value)}
                  placeholder={t('statusTransitions.reasonPlaceholder')}
                  className="mt-1 w-full rounded-md border border-[var(--ls-border)] px-3 py-2 text-sm text-[var(--ls-ink)]"
                />
              </div>

              <div>
                <label htmlFor={noteId} className="block text-sm font-medium text-[var(--ls-ink)]">
                  {t('statusTransitions.noteLabel')}
                </label>
                <textarea
                  id={noteId}
                  rows={2}
                  value={safeNote}
                  onChange={(event) => setSafeNote(event.target.value)}
                  className="mt-1 w-full rounded-md border border-[var(--ls-border)] px-3 py-2 text-sm text-[var(--ls-ink)]"
                />
              </div>

              <button
                type="submit"
                disabled={submitting}
                className="rounded-md bg-[var(--ls-brand-800)] px-4 py-2 text-sm font-semibold text-white hover:bg-[var(--ls-brand-700)] disabled:opacity-60"
              >
                {submitting ? t('statusTransitions.submitting') : t('statusTransitions.submitAction')}
              </button>
            </>
          )}
        </form>
      ) : null}
    </section>
  )
}
