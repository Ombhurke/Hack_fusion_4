import React, { useCallback, useEffect, useState } from 'react'
import { Button, InlineNotice, StatusBadge } from '../../components/ui'
import { createTranslator } from '../../i18n/i18n'
import type { LanguageCode } from '../../types/citizen'
import {
  discoverPolicyNotices,
  fetchPolicyReviews,
  fetchPolicySources,
  fetchPublicInfoHealth,
  fetchPublishedPolicyVersions,
  rollbackPolicyReview,
  submitPolicyReviewDecision,
  triggerPolicyPoll,
  type PolicyCandidateFactsView,
  type PolicyMonitorHealthSnapshot,
  type PolicyReviewItemView,
  type PolicySourceView,
  type PublishedPolicyVersionView,
} from './PolicyMonitorApi'

type Translate = ReturnType<typeof createTranslator>['t']

const CandidateFacts: React.FC<{ facts: PolicyCandidateFactsView; t: Translate }> = ({ facts, t }) => {
  const rows: [string, string][] = [
    [t('policyMonitor.authorityLabel'), facts.issuing_authority],
    [t('policyMonitor.publishedOnLabel'), facts.publication_date ?? t('policyMonitor.notFound')],
    [t('policyMonitor.effectiveOnLabel'), facts.effective_date ?? t('policyMonitor.notFound')],
    [t('policyMonitor.factsFoundLabel'), `${Math.round(facts.confidence * 100)}%`],
    [t('policyMonitor.hashLabel'), facts.document_hash.slice(0, 16)],
  ]
  return (
    <div className="space-y-1.5 rounded border border-[var(--ls-divider)] bg-[var(--ls-surface-subtle)] p-2 text-[11px]">
      <dl className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-0.5">
        {rows.map(([label, value]) => (
          <React.Fragment key={label}>
            <dt className="text-[var(--ls-muted)]">{label}</dt>
            <dd className="break-words font-medium text-[var(--ls-ink)]">{value}</dd>
          </React.Fragment>
        ))}
      </dl>
      {facts.blocking_issues.map((issue) => (
        <p key={issue} className="font-medium text-[var(--ls-state-danger-fg)]">{issue}</p>
      ))}
      {facts.warnings.map((warning) => (
        <p key={warning} className="text-[var(--ls-state-warning-fg)]">{warning}</p>
      ))}
      <p className="text-[var(--ls-muted)]">{t('policyMonitor.unverifiedNote')}</p>
    </div>
  )
}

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
  const [discovery, setDiscovery] = useState<string | null>(null)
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

  // The server refuses these too. This only avoids offering a button that cannot work.
  const cannotPublish = (item: PolicyReviewItemView) =>
    Boolean(item.facts && (health?.lab_dataset_authoritative || item.facts.blocking_issues.length))

  const handleDiscover = async (sourceId: string) => {
    setBusyId(sourceId)
    setError(null)
    setDiscovery(null)
    try {
      const result = await discoverPolicyNotices(sourceId)
      await loadAll()
      setDiscovery(
        t('policyMonitor.findNoticesResult', {
          created: result.created_review_ids.length,
          known: result.already_known,
          unreadable: result.unreadable,
          used: result.credits_used_today,
          limit: result.daily_credit_limit,
        }),
      )
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Notice search failed.')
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
      {discovery && <InlineNotice tone="info" description={discovery} />}
      {health?.olostep_enabled && health.lab_dataset_authoritative ? (
        <InlineNotice tone="warning" description={t('policyMonitor.labNotice')} />
      ) : null}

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
                className="space-y-2 rounded-lg border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-3 text-xs"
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
                    {item.facts && (
                      <StatusBadge
                        label={t(
                          item.facts.change_kind === 'new'
                            ? 'policyMonitor.changeNew'
                            : item.facts.change_kind === 'updated'
                              ? 'policyMonitor.changeUpdated'
                              : 'policyMonitor.changeWithdrawn',
                        )}
                        tone={item.facts.change_kind === 'withdrawn' ? 'danger' : 'info'}
                      />
                    )}
                    {item.low_confidence_ocr && (
                      <StatusBadge label={t('policyMonitor.ocrWarningBadge')} tone="danger" />
                    )}
                  </div>
                </div>

                {item.facts ? (
                  <CandidateFacts facts={item.facts} t={t} />
                ) : (
                  <p className="text-[11px] text-[var(--ls-muted)]">
                    {t('policyMonitor.affectedCountLabel')}: {item.affected_active_grievance_count} ·{' '}
                    {item.impact_summary}
                  </p>
                )}

                {item.added_lines.length > 0 && (
                  <pre className="max-h-28 overflow-y-auto rounded bg-[var(--ls-surface-subtle)] p-2 text-[11px] text-[var(--ls-ink)] whitespace-pre-wrap">
                    {item.added_lines.slice(0, 6).map((l) => `+ ${l}`).join('\n')}
                  </pre>
                )}

                <div className="flex flex-wrap items-center gap-2 pt-1">
                  <a
                    href={item.replacement_pdf_url || item.source_url}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="text-[11px] font-medium text-[var(--ls-link)] underline"
                  >
                    {item.source_url}
                  </a>

                  {item.status === 'pending' && (
                    <>
                      <Button
                        size="sm"
                        disabled={busyId === item.review_id || cannotPublish(item)}
                        onClick={() => void handleDecision(item, 'approved')}
                      >
                        {t('policyMonitor.approvePublishAction')}
                      </Button>
                      <input
                        type="datetime-local"
                        disabled={cannotPublish(item)}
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
                <div className="flex shrink-0 items-center gap-2">
                  {health?.olostep_enabled && !src.parent_source_id ? (
                    <Button
                      size="sm"
                      title={t('policyMonitor.findNoticesHint')}
                      aria-label={`${t('policyMonitor.findNoticesAction')}: ${src.name}`}
                      loading={busyId === src.source_id}
                      disabled={busyId !== null}
                      onClick={() => void handleDiscover(src.source_id)}
                    >
                      {t('policyMonitor.findNoticesAction')}
                    </Button>
                  ) : null}
                  <StatusBadge
                    label={src.health_status}
                    tone={src.health_status === 'healthy' ? 'success' : 'warning'}
                  />
                </div>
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
