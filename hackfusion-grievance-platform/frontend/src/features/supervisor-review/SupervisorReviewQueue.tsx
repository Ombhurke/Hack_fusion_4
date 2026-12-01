import React, { useEffect, useId, useState } from 'react'
import { useLocale } from '../../i18n/localeContextState'
import { LokSunoApiError } from '../../services/loksunoApi'
import { fetchSupervisorReviewQueue, submitSupervisorDecision } from './api'
import type {
  ReviewQueueFilterMode,
  SupervisorDecisionKind,
  SupervisorReviewQueueItem,
} from './types'

export const SupervisorReviewQueue: React.FC = () => {
  const { t, formatDateTime } = useLocale()
  const filterSelectId = useId()
  const noteInputId = useId()
  const [filterMode, setFilterMode] = useState<ReviewQueueFilterMode>('pending_review')
  const [items, setItems] = useState<SupervisorReviewQueueItem[]>([])
  const [selectedRef, setSelectedRef] = useState<string | null>(null)
  const [selectedVersion, setSelectedVersion] = useState<number | undefined>(undefined)
  const [decisionNote, setDecisionNote] = useState('')
  const [loading, setLoading] = useState(true)
  const [submitting, setSubmitting] = useState(false)
  const [errorMsg, setErrorMsg] = useState<string | null>(null)
  const [statusMsg, setStatusMsg] = useState<string | null>(null)

  useEffect(() => {
    let cancelled = false
    fetchSupervisorReviewQueue(filterMode)
      .then((res) => {
        if (cancelled) return
        setItems(res.items)
        setErrorMsg(null)
      })
      .catch((err) => {
        if (cancelled) return
        if (err instanceof LokSunoApiError && err.status === 403) {
          setErrorMsg(t('supervisorReview.forbiddenMessage'))
        } else {
          setErrorMsg(err instanceof Error ? err.message : t('supervisorReview.loadError'))
        }
      })
      .finally(() => {
        if (!cancelled) setLoading(false)
      })
    return () => {
      cancelled = true
    }
  }, [filterMode, t])

  async function handleDecision(decision: SupervisorDecisionKind) {
    if (!selectedRef || decisionNote.trim().length < 5) {
      setErrorMsg(t('supervisorReview.noteRequiredError'))
      return
    }
    setSubmitting(true)
    setErrorMsg(null)
    setStatusMsg(null)
    try {
      const result = await submitSupervisorDecision(selectedRef, {
        decision,
        decision_note: decisionNote.trim(),
        expected_version: selectedVersion,
      })
      setStatusMsg(
        t('supervisorReview.decisionSuccess', {
          ref: result.tracking_ref,
          status: result.status_label,
        }),
      )
      setSelectedRef(null)
      setDecisionNote('')
      const refreshed = await fetchSupervisorReviewQueue(filterMode)
      setItems(refreshed.items)
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : t('supervisorReview.decisionError'))
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <section
      aria-labelledby="supervisor-review-heading"
      className="rounded-lg border border-[var(--ls-border)] bg-white p-4 shadow-sm"
    >
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <p className="text-xs font-semibold uppercase tracking-wide text-indigo-700">
            {t('supervisorReview.eyebrow')}
          </p>
          <h2 id="supervisor-review-heading" className="text-lg font-semibold text-[var(--ls-ink)]">
            {t('supervisorReview.heading')}
          </h2>
        </div>

        <div className="min-w-[200px]">
          <label htmlFor={filterSelectId} className="block text-sm font-medium text-[var(--ls-ink)]">
            {t('supervisorReview.filterLabel')}
          </label>
          <select
            id={filterSelectId}
            value={filterMode}
            onChange={(event) => setFilterMode(event.target.value as ReviewQueueFilterMode)}
            className="mt-1 w-full rounded-md border border-[var(--ls-border)] bg-white px-3 py-2 text-sm text-[var(--ls-ink)]"
          >
            <option value="pending_review">{t('supervisorReview.filters.pending_review')}</option>
            <option value="reopened">{t('supervisorReview.filters.reopened')}</option>
            <option value="escalated">{t('supervisorReview.filters.escalated')}</option>
            <option value="all">{t('supervisorReview.filters.all')}</option>
          </select>
        </div>
      </div>

      {errorMsg ? (
        <div role="alert" className="mt-3 rounded border border-red-300 bg-red-50 p-3 text-sm text-red-900">
          {errorMsg}
        </div>
      ) : null}

      {statusMsg ? (
        <div
          role="status"
          className="mt-3 rounded border border-emerald-300 bg-emerald-50 p-3 text-sm text-emerald-950"
        >
          {statusMsg}
        </div>
      ) : null}

      <div className="mt-4">
        {loading ? (
          <p className="text-sm text-[var(--ls-muted)]">{t('supervisorReview.loading')}</p>
        ) : items.length === 0 ? (
          <p className="text-sm text-[var(--ls-muted)]">{t('supervisorReview.empty')}</p>
        ) : (
          <ul className="space-y-3" aria-label={t('supervisorReview.queueListLabel')}>
            {items.map((item) => (
              <li
                key={item.id}
                className="flex flex-wrap items-center justify-between gap-3 rounded border border-[var(--ls-border)] p-3"
              >
                <div>
                  <p className="text-xs font-semibold text-indigo-700">{item.tracking_ref}</p>
                  <p className="font-semibold text-[var(--ls-ink)]">{item.title}</p>
                  <p className="text-xs text-[var(--ls-muted)]">
                    {item.status_label} • {formatDateTime(item.updated_at)}
                  </p>
                </div>
                <button
                  type="button"
                  onClick={() => {
                    setSelectedRef(item.tracking_ref)
                    setSelectedVersion(item.version)
                  }}
                  className="rounded-md bg-indigo-700 px-3 py-1.5 text-xs font-semibold text-white hover:bg-indigo-800"
                >
                  {t('supervisorReview.reviewCaseAction')}
                </button>
              </li>
            ))}
          </ul>
        )}
      </div>

      {selectedRef ? (
        <div className="mt-5 rounded border border-indigo-200 bg-indigo-50/40 p-4">
          <h3 className="text-sm font-semibold text-[var(--ls-ink)]">
            {t('supervisorReview.decisionPanelTitle', { ref: selectedRef })}
          </h3>
          <div className="mt-2">
            <label htmlFor={noteInputId} className="block text-sm font-medium text-[var(--ls-ink)]">
              {t('supervisorReview.decisionNoteLabel')} *
            </label>
            <textarea
              id={noteInputId}
              rows={2}
              value={decisionNote}
              onChange={(event) => setDecisionNote(event.target.value)}
              placeholder={t('supervisorReview.decisionNotePlaceholder')}
              className="mt-1 w-full rounded-md border border-[var(--ls-border)] bg-white px-3 py-2 text-sm text-[var(--ls-ink)]"
            />
          </div>
          <div className="mt-3 flex flex-wrap gap-2">
            <button
              type="button"
              disabled={submitting}
              onClick={() => void handleDecision('APPROVE_RESOLUTION')}
              className="rounded-md bg-[var(--ls-brand-800)] px-3 py-1.5 text-xs font-semibold text-white hover:bg-[var(--ls-brand-700)] disabled:opacity-60"
            >
              {t('supervisorReview.approveAction')}
            </button>
            <button
              type="button"
              disabled={submitting}
              onClick={() => void handleDecision('RETURN_TO_OFFICER')}
              className="rounded-md bg-amber-700 px-3 py-1.5 text-xs font-semibold text-white hover:bg-amber-800 disabled:opacity-60"
            >
              {t('supervisorReview.returnAction')}
            </button>
            <button
              type="button"
              disabled={submitting}
              onClick={() => void handleDecision('CLOSE_CASE')}
              className="rounded-md bg-slate-800 px-3 py-1.5 text-xs font-semibold text-white hover:bg-[var(--ls-brand-800)] disabled:opacity-60"
            >
              {t('supervisorReview.closeAction')}
            </button>
          </div>
        </div>
      ) : null}
    </section>
  )
}
