import React, { useCallback, useEffect, useState } from 'react'
import { Button, InlineNotice, StatusBadge } from '../../components/ui'
import { createTranslator } from '../../i18n/i18n'
import type { LanguageCode } from '../../types/citizen'
import {
  fetchPolicyReviews,
  fetchPolicySources,
  fetchPublicInfoHealth,
  fetchPublishedPolicyVersions,
  rollbackPolicyReview,
  submitPolicyReviewDecision,
  triggerPolicyPoll,
  type PolicyMonitorHealthSnapshot,
  type PolicyReviewItemView,
  type PolicySourceView,
  type PublishedPolicyVersionView,
} from './PolicyMonitorApi'

interface PolicyMonitorPanelProps {
  locale?: LanguageCode
}

export const PolicyMonitorPanel: React.FC<PolicyMonitorPanelProps> = ({ locale = 'en' }) => {
  const { t } = createTranslator(undefined, locale)
  const [health, setHealth] = useState<PolicyMonitorHealthSnapshot | null>(null)
  const [sources, setSources] = useState<PolicySourceView[]>([])
  const [reviews, setReviews] = useState<PolicyReviewItemView[]>([])
  const [published, setPublished] = useState<PublishedPolicyVersionView[]>([])
  const [loading, setLoading] = useState(false)
  const [busyId, setBusyId] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [scheduleDateByReview, setScheduleDateByReview] = useState<Record<string, string>>({})

  const loadAll = useCallback(async () => {
    setLoading(true)
    setError(null)
    try {
      const [h, s, r, p] = await Promise.all([
        fetchPublicInfoHealth(),
        fetchPolicySources(),
        fetchPolicyReviews(),
        fetchPublishedPolicyVersions(),
      ])
      setHealth(h)
      setSources(s)
      setReviews(r)
      setPublished(p)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to load policy monitor status.')
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    const timer = window.setTimeout(() => {
      void loadAll()
    }, 0)
    return () => {
      window.clearTimeout(timer)
    }
  }, [loadAll])

  const handlePollNow = async () => {
    setBusyId('poll')
    setError(null)
    try {
      await triggerPolicyPoll()
      await loadAll()
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Policy poll failed.')
    } finally {
      setBusyId(null)
    }
  }

  const handleDecision = async (
    item: PolicyReviewItemView,
    decision: 'approved' | 'rejected',
    scheduledIso?: string,
  ) => {
    setBusyId(item.review_id)
    setError(null)
    try {
      await submitPolicyReviewDecision(item.review_id, {
        decision,
        expected_version: item.version,
        effective_at: scheduledIso ? new Date(scheduledIso).toISOString() : undefined,
      })
      await loadAll()
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to submit review decision.')
    } finally {
      setBusyId(null)
    }
  }

  const handleRollback = async (item: PolicyReviewItemView) => {
    setBusyId(item.review_id)
    setError(null)
    try {
      await rollbackPolicyReview(item.review_id, {
        reason: 'Operator triggered safety rollback from Admin Operations.',
      })
      await loadAll()
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to roll back policy version.')
    } finally {
      setBusyId(null)
    }
  }

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-start justify-between gap-3 rounded-[var(--ls-radius-panel)] border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-4">
        <div>
          <h2 className="text-sm font-semibold text-[var(--ls-ink)]">{t('policyMonitor.title')}</h2>
          <p className="mt-1 text-xs text-[var(--ls-muted)]">{t('policyMonitor.subtitle')}</p>
        </div>
        <Button
          variant="secondary"
          size="sm"
          disabled={busyId === 'poll' || loading}
          onClick={() => void handlePollNow()}
        >
          {t('policyMonitor.pollNowAction')}
        </Button>
      </div>

      {error && <InlineNotice tone="danger" description={error} />}

      {health && (
        <div className="flex flex-wrap gap-2 text-xs">
          <StatusBadge
            label={`Lookup: ${health.lookup_enabled ? 'ON' : 'OFF'}`}
            tone={health.lookup_enabled ? 'success' : 'neutral'}
          />
          <StatusBadge
            label={`Monitoring: ${health.monitoring_enabled ? 'ON' : 'OFF'}`}
            tone={health.monitoring_enabled ? 'success' : 'neutral'}
          />
          <StatusBadge
            label={`Publication: ${health.publication_enabled ? 'ON' : 'OFF'}`}
            tone={health.publication_enabled ? 'success' : 'neutral'}
          />
          <StatusBadge
            label={`Notifications: ${health.notifications_enabled ? 'ON' : 'OFF'}`}
            tone={health.notifications_enabled ? 'success' : 'neutral'}
          />
          <StatusBadge
            label={`Circuit: ${health.circuit_breaker_state}`}
            tone={health.circuit_breaker_state === 'closed' ? 'info' : 'warning'}
          />
        </div>
      )}

      <section className="space-y-3 rounded-[var(--ls-radius-panel)] border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-4">
        <div className="flex items-center justify-between border-b border-[var(--ls-divider)] pb-2">
          <h3 className="text-xs font-semibold text-[var(--ls-ink)]">
            {t('policyMonitor.tabLabel')} ({reviews.length})
          </h3>
        </div>

        {reviews.length === 0 ? (
          <p className="py-3 text-xs text-[var(--ls-muted)]">{t('policyMonitor.emptyQueue')}</p>
        ) : (
          <div className="space-y-3">
            {reviews.map((item) => (
              <div
                key={item.review_id}
                className="space-y-2 rounded-lg border border-[var(--ls-divider)] bg-white p-3 text-xs"
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <div className="font-semibold text-[var(--ls-ink)]">{item.title}</div>
                    <div className="text-[11px] text-[var(--ls-muted)]">
                      {item.jurisdiction} · v{item.version} · {item.diff_summary}
                    </div>
                  </div>
                  <div className="flex flex-wrap items-center gap-1.5">
                    <StatusBadge
                      label={`${item.status} / ${item.publish_state}`}
                      tone={
                        item.status === 'approved'
                          ? 'success'
                          : item.status === 'rejected'
                            ? 'danger'
                            : 'warning'
                      }
                    />
                    {item.low_confidence_ocr && (
                      <StatusBadge label={t('policyMonitor.ocrWarningBadge')} tone="danger" />
                    )}
                  </div>
                </div>

                <p className="text-[11px] text-[var(--ls-muted)]">
                  {t('policyMonitor.affectedCountLabel')}: {item.affected_active_grievance_count} ·{' '}
                  {item.impact_summary}
                </p>

                {item.added_lines.length > 0 && (
                  <pre className="max-h-28 overflow-y-auto rounded bg-slate-50 p-2 text-[11px] text-slate-800 whitespace-pre-wrap">
                    {item.added_lines.slice(0, 6).map((l) => `+ ${l}`).join('\n')}
                  </pre>
                )}

                <div className="flex flex-wrap items-center gap-2 pt-1">
                  <a
                    href={item.replacement_pdf_url || item.source_url}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="text-[11px] font-medium text-[#0F4C81] underline"
                  >
                    {item.source_url}
                  </a>

                  {item.status === 'pending' && (
                    <>
                      <Button
                        size="sm"
                        disabled={busyId === item.review_id}
                        onClick={() => void handleDecision(item, 'approved')}
                      >
                        {t('policyMonitor.approvePublishAction')}
                      </Button>
                      <input
                        type="datetime-local"
                        aria-label={t('policyMonitor.schedulePublishAction')}
                        value={scheduleDateByReview[item.review_id] ?? ''}
                        onChange={(e) =>
                          setScheduleDateByReview((prev) => ({
                            ...prev,
                            [item.review_id]: e.target.value,
                          }))
                        }
                        className="rounded border border-[var(--ls-divider)] px-2 py-1 text-[11px]"
                      />
                      {scheduleDateByReview[item.review_id] && (
                        <Button
                          variant="secondary"
                          size="sm"
                          disabled={busyId === item.review_id}
                          onClick={() =>
                            void handleDecision(
                              item,
                              'approved',
                              scheduleDateByReview[item.review_id],
                            )
                          }
                        >
                          {t('policyMonitor.schedulePublishAction')}
                        </Button>
                      )}
                      <Button
                        variant="ghost"
                        size="sm"
                        disabled={busyId === item.review_id}
                        onClick={() => void handleDecision(item, 'rejected')}
                      >
                        {t('policyMonitor.rejectAction')}
                      </Button>
                    </>
                  )}

                  {item.publish_state === 'published' && (
                    <Button
                      variant="secondary"
                      size="sm"
                      disabled={busyId === item.review_id}
                      onClick={() => void handleRollback(item)}
                    >
                      {t('policyMonitor.rollbackAction')}
                    </Button>
                  )}
                </div>
              </div>
            ))}
          </div>
        )}
      </section>

      <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
        <section className="space-y-2 rounded-[var(--ls-radius-panel)] border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-4">
          <h3 className="text-xs font-semibold text-[var(--ls-ink)]">
            {t('policyMonitor.sourcesHeading')} ({sources.length})
          </h3>
          <div className="divide-y divide-[var(--ls-divider)] text-xs">
            {sources.map((src) => (
              <div key={src.source_id} className="flex items-center justify-between gap-2 py-2">
                <div className="min-w-0">
                  <div className="truncate font-medium text-[var(--ls-ink)]">{src.name}</div>
                  <div className="truncate text-[11px] text-[var(--ls-muted)]">
                    {src.jurisdiction} · Tier {src.authority_tier}
                  </div>
                </div>
                <StatusBadge
                  label={src.health_status}
                  tone={src.health_status === 'healthy' ? 'success' : 'warning'}
                />
              </div>
            ))}
          </div>
        </section>

        <section className="space-y-2 rounded-[var(--ls-radius-panel)] border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-4">
          <h3 className="text-xs font-semibold text-[var(--ls-ink)]">
            {t('policyMonitor.publishedHeading')} ({published.length})
          </h3>
          <div className="divide-y divide-[var(--ls-divider)] text-xs">
            {published.map((ver) => (
              <div key={ver.knowledge_version} className="flex items-center justify-between gap-2 py-2">
                <div className="min-w-0">
                  <div className="truncate font-medium text-[var(--ls-ink)]">
                    v{ver.knowledge_version} · {ver.title}
                  </div>
                  <div className="text-[11px] text-[var(--ls-muted)]">{ver.jurisdiction}</div>
                </div>
                <StatusBadge
                  label={ver.active ? 'active' : 'inactive'}
                  tone={ver.active ? 'success' : 'neutral'}
                />
              </div>
            ))}
          </div>
        </section>
      </div>
    </div>
  )
}
