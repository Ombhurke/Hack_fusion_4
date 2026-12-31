import React, { useCallback, useEffect, useRef, useState } from 'react'
import { useLocale } from '../../i18n/localeContextState'
import type { LanguageCode } from '../../types/citizen'
import {
  fetchCivicRights,
  type CivicRightsRequestPayload,
  type CivicRightsResponse,
} from './civicRightsApi'

export interface CivicRightsPanelProps {
  report: Omit<CivicRightsRequestPayload, 'locale'>
  variant?: 'inline' | 'compact'
  localeOverride?: LanguageCode
  className?: string
}

function getSafeHttpsUrl(rawUrl: string): string | null {
  try {
    const parsed = new URL(rawUrl)
    return parsed.protocol === 'https:' ? parsed.toString() : null
  } catch {
    return null
  }
}

const ScaleIcon: React.FC<{ className?: string }> = ({ className = 'h-4 w-4' }) => (
  <svg
    viewBox="0 0 24 24"
    fill="none"
    stroke="currentColor"
    strokeWidth={1.5}
    strokeLinecap="round"
    strokeLinejoin="round"
    aria-hidden="true"
    focusable="false"
    className={className}
  >
    <path d="m16 16 3-8 3 8c-.87.65-1.92 1-3 1s-2.13-.35-3-1Z" />
    <path d="m2 16 3-8 3 8c-.87.65-1.92 1-3 1s-2.13-.35-3-1Z" />
    <path d="M7 21h10" />
    <path d="M12 3v18" />
    <path d="M3 7h2c2 0 5-1 7-2 2 1 5 2 7 2h2" />
  </svg>
)

export const CivicRightsPanel: React.FC<CivicRightsPanelProps> = ({
  report,
  variant = 'inline',
  localeOverride,
  className = '',
}) => {
  const { t, nativeLanguage } = useLocale()
  const activeLocale: LanguageCode = localeOverride ?? nativeLanguage

  const [expanded, setExpanded] = useState(false)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [data, setData] = useState<CivicRightsResponse | null>(null)
  const lastLocaleRef = useRef<LanguageCode | null>(null)

  const reportSignature = [
    report.category_id ?? '',
    report.category_name ?? '',
    report.subcategory ?? '',
    report.title ?? '',
    (report.description ?? '').slice(0, 120),
    report.sla_days ?? '',
  ].join('|')

  const loadRights = useCallback(async () => {
    setLoading(true)
    setError(null)
    try {
      const result = await fetchCivicRights({
        ...report,
        locale: activeLocale,
      })
      setData(result)
      lastLocaleRef.current = activeLocale
    } catch (err) {
      setError(
        err instanceof Error && err.message.trim()
          ? err.message
          : t('civicRights.errorFallback'),
      )
    } finally {
      setLoading(false)
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeLocale, reportSignature])

  // Refresh automatically if user switches app language while the panel is open
  useEffect(() => {
    if (expanded && data && lastLocaleRef.current && lastLocaleRef.current !== activeLocale) {
      void loadRights()
    }
  }, [activeLocale, expanded, data, loadRights])

  const handleToggle = () => {
    if (!expanded) {
      setExpanded(true)
      if (!data || lastLocaleRef.current !== activeLocale) {
        void loadRights()
      }
      return
    }
    setExpanded(false)
  }

  const sourceBadgeLabel = data
    ? data.source_mode === 'olostep_live'
      ? t('civicRights.sourceOlostepLive')
      : data.source_mode === 'olostep_cached'
        ? t('civicRights.sourceOlostepCached')
        : t('civicRights.sourceCurated')
    : ''

  const isCompact = variant === 'compact'

  return (
    <div
      className={`rounded-lg border border-[var(--ls-divider)] bg-[var(--ls-surface-paper)]/60 ${
        isCompact ? 'px-3 py-2' : 'p-3.5'
      } ${className}`}
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex min-w-0 items-center gap-2 text-xs text-[var(--ls-ink)]">
          <ScaleIcon className="h-4 w-4 shrink-0 text-[var(--ls-muted)]" />
          <span className="font-normal text-[var(--ls-muted)]">
            {t('civicRights.promptSentence')}
          </span>
        </div>
        <button
          type="button"
          onClick={handleToggle}
          aria-expanded={expanded}
          className="shrink-0 rounded-md border border-[var(--ls-border)] bg-[var(--ls-surface)] px-2.5 py-1 text-xs font-medium text-[var(--ls-brand)] transition-colors hover:border-[var(--ls-brand)] hover:bg-[var(--ls-hover)]"
        >
          {expanded ? t('civicRights.hideButton') : t('civicRights.showButton')}
        </button>
      </div>

      {expanded ? (
        <div className="mt-3 space-y-3 border-t border-[var(--ls-divider)] pt-3 text-xs text-[var(--ls-ink)]">
          {loading ? (
            <div role="status" aria-live="polite" className="space-y-2 text-[var(--ls-muted)]">
              <p>{t('civicRights.loading')}</p>
            </div>
          ) : error ? (
            <div
              role="alert"
              className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-[var(--ls-state-danger-border)] bg-[var(--ls-state-danger-bg)] px-3 py-2 text-[var(--ls-state-danger-fg)]"
            >
              <span>{error}</span>
              <button
                type="button"
                onClick={() => void loadRights()}
                className="rounded border border-[var(--ls-state-danger-border)] bg-[var(--ls-surface)] px-2.5 py-1 text-xs font-medium text-[var(--ls-state-danger-fg)] hover:bg-[var(--ls-state-danger-bg)]"
              >
                {t('common.retry')}
              </button>
            </div>
          ) : data ? (
            <>
              <div className="flex flex-wrap items-center justify-between gap-2">
                <h4 className="text-xs font-semibold text-[var(--ls-ink)]">
                  {t('civicRights.heading')}
                </h4>
                <span className="rounded border border-[var(--ls-border)] bg-[var(--ls-surface)] px-2 py-0.5 text-[11px] font-medium text-[var(--ls-muted)]">
                  {sourceBadgeLabel}
                </span>
              </div>

              <p
                translate="no"
                className="notranslate text-[13px] leading-relaxed text-[var(--ls-ink)]"
              >
                {data.summary_paragraph}
              </p>

              {data.laws_cited.length > 0 ? (
                <div className="space-y-1.5">
                  <p className="text-[11px] font-medium text-[var(--ls-muted)]">
                    {t('civicRights.lawsHeading')}
                  </p>
                  <ul className="space-y-1">
                    {data.laws_cited.map((law, idx) => (
                      <li
                        key={`${idx}-${law.act_name}`}
                        className="rounded-md border border-[var(--ls-divider)] bg-[var(--ls-surface)] px-2.5 py-1.5"
                      >
                        <span className="block font-medium text-[var(--ls-ink)]">
                          {law.act_name}
                        </span>
                        <span className="block text-[11px] text-[var(--ls-muted)]">
                          {law.article_or_section}
                        </span>
                      </li>
                    ))}
                  </ul>
                </div>
              ) : null}

              {data.key_rights.length > 0 ? (
                <div className="space-y-1">
                  <p className="text-[11px] font-medium text-[var(--ls-muted)]">
                    {t('civicRights.rightsHeading')}
                  </p>
                  <ul className="list-disc space-y-1 pl-4 text-xs text-[var(--ls-ink)]">
                    {data.key_rights.map((item, idx) => (
                      <li key={`${idx}-${item.slice(0, 12)}`}>{item}</li>
                    ))}
                  </ul>
                </div>
              ) : null}

              {data.things_to_know.length > 0 ? (
                <div className="space-y-1">
                  <p className="text-[11px] font-medium text-[var(--ls-muted)]">
                    {t('civicRights.thingsToKnowHeading')}
                  </p>
                  <ul className="list-disc space-y-1 pl-4 text-xs text-[var(--ls-ink)]">
                    {data.things_to_know.map((item, idx) => (
                      <li key={`${idx}-${item.slice(0, 12)}`}>{item}</li>
                    ))}
                  </ul>
                </div>
              ) : null}

              {data.sources.length > 0 ? (
                <div className="space-y-1">
                  <p className="text-[11px] font-medium text-[var(--ls-muted)]">
                    {t('civicRights.sourcesHeading')}
                  </p>
                  <ul className="flex flex-wrap gap-2">
                    {data.sources.map((src) => {
                      const safeUrl = getSafeHttpsUrl(src.url)
                      if (!safeUrl) return null
                      return (
                        <li key={src.url}>
                          <a
                            href={safeUrl}
                            target="_blank"
                            rel="noopener noreferrer"
                            className="inline-flex items-center rounded border border-[var(--ls-border)] bg-[var(--ls-surface)] px-2 py-0.5 text-[11px] font-medium text-[var(--ls-brand)] hover:border-[var(--ls-brand)] hover:underline"
                          >
                            {src.domain}
                          </a>
                        </li>
                      )
                    })}
                  </ul>
                </div>
              ) : null}

              <p className="border-t border-[var(--ls-divider)] pt-2 text-[11px] text-[var(--ls-muted)]">
                {data.disclaimer}
              </p>
            </>
          ) : null}
        </div>
      ) : null}
    </div>
  )
}
