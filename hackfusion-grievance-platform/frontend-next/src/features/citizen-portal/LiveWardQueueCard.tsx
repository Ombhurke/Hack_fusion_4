'use client'
import React, { useEffect, useState } from 'react'
import { useLocale } from '../../i18n/localeContextState'
import {
  fetchWardQueueStatus,
  type WardQueueStatusResponse,
} from '../../services/loksunoApi'

interface LiveWardQueueCardProps {
  trackingRef: string
}

export const LiveWardQueueCard: React.FC<LiveWardQueueCardProps> = ({ trackingRef }) => {
  const { t, formatDateTime } = useLocale()
  const [data, setData] = useState<WardQueueStatusResponse | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    let active = true
    setLoading(true)
    setError(null)
    void fetchWardQueueStatus(trackingRef)
      .then((res) => {
        if (active) setData(res)
      })
      .catch(() => {
        if (active) setError(t('wardQueue.unavailable'))
      })
      .finally(() => {
        if (active) setLoading(false)
      })
    return () => {
      active = false
    }
  }, [trackingRef, t])

  return (
    <section
      aria-label={t('wardQueue.ariaLabel')}
      className="rounded-xl border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-5 shadow-xs"
    >
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--ls-divider)] pb-3">
        <div>
          <h2 className="ls-serif text-lg font-bold text-[var(--ls-ink)]">
            {t('wardQueue.title')}
          </h2>
          <p className="mt-0.5 text-sm text-[var(--ls-muted)]">
            {t('wardQueue.subtitle')}
          </p>
        </div>
        {data?.queue_available && data.queue_position !== null && data.total_in_ward_queue !== null ? (
          <span className="inline-flex items-center gap-1 rounded-full border border-[var(--ls-state-info-border)] bg-[var(--ls-state-info-bg)] px-3 py-1 text-sm font-semibold text-[var(--ls-state-info-fg)] ls-tabular">
            {t('wardQueue.badge', {
              position: data.queue_position,
              total: data.total_in_ward_queue,
            })}
          </span>
        ) : null}
      </div>

      {loading ? (
        <p role="status" className="py-3 text-sm text-[var(--ls-muted)]">
          {t('wardQueue.loading')}
        </p>
      ) : error ? (
        <p role="status" className="py-3 text-sm text-[var(--ls-muted)]">
          {error}
        </p>
      ) : data ? (
        <dl className="mt-4 grid grid-cols-1 gap-4 text-sm sm:grid-cols-2">
          <div>
            <dt className="text-[var(--ls-muted)]">{t('wardQueue.processingStage')}</dt>
            <dd className="mt-0.5 text-base font-semibold text-[var(--ls-ink)]">
              {data.processing_stage}
            </dd>
          </div>
          <div>
            <dt className="text-[var(--ls-muted)]">{t('wardQueue.departmentHandling')}</dt>
            <dd translate="no" className="notranslate mt-0.5 text-base font-semibold text-[var(--ls-ink)]">
              {data.department_name}
              {data.taluka_name ? ` · ${data.taluka_name}` : ''}
            </dd>
          </div>
          <div>
            <dt className="text-[var(--ls-muted)]">{t('wardQueue.fieldTeamStatus')}</dt>
            <dd className="mt-0.5 text-base font-medium text-[var(--ls-ink)]">
              {data.contractor_status ?? t('wardQueue.pendingFieldTeam')}
            </dd>
          </div>
          <div>
            <dt className="text-[var(--ls-muted)]">{t('wardQueue.verifiedVisitWindow')}</dt>
            <dd className="mt-0.5 text-base font-medium text-[var(--ls-ink)]">
              {data.expected_visit_window ?? t('wardQueue.notScheduledYet')}
            </dd>
          </div>
          <div className="sm:col-span-2">
            <dt className="text-[var(--ls-muted)]">{t('wardQueue.queuePosition')}</dt>
            <dd className="mt-0.5 text-base font-medium text-[var(--ls-ink)]">
              {data.queue_available &&
              data.queue_position !== null &&
              data.total_in_ward_queue !== null
                ? t('wardQueue.queuePositionText', {
                    position: data.queue_position,
                    total: data.total_in_ward_queue,
                  })
                : t('wardQueue.queuePositionUnavailable')}
            </dd>
          </div>
          {data.latest_update_text ? (
            <div className="rounded-lg border border-[var(--ls-divider)] bg-[var(--ls-canvas)] p-3.5 sm:col-span-2">
              <dt className="text-sm font-medium text-[var(--ls-muted)]">
                {t('wardQueue.latestProgressUpdate')}
                {data.latest_update_at ? ` · ${formatDateTime(data.latest_update_at)}` : ''}
              </dt>
              <dd translate="no" className="notranslate mt-1 text-base text-[var(--ls-ink)]">
                {data.latest_update_text}
              </dd>
            </div>
          ) : null}
        </dl>
      ) : null}
    </section>
  )
}
