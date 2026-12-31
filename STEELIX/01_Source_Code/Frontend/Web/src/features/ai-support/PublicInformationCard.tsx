import React from 'react'
import { createTranslator, type Translator } from '../../i18n/i18n'
import type { LanguageCode } from '../../types/citizen'
import type {
  PublicInfoVerificationLabel,
  PublicInformationResultPayload,
  PublicPolicyLifecycleStatus,
} from './supportTypes'

interface PublicInformationCardProps {
  info: PublicInformationResultPayload
  locale?: LanguageCode
  onNavigateSafe: (route: string) => void
  onTriggerDraftWorkflow: () => void
}

function getSafeExternalUrl(rawUrl: string): string | null {
  try {
    const parsed = new URL(rawUrl)
    if (parsed.protocol === 'https:') {
      return parsed.toString()
    }
    return null
  } catch {
    return null
  }
}

function verificationBadgeClasses(label: PublicInfoVerificationLabel): string {
  switch (label) {
    case 'officially_confirmed':
      return 'border-[var(--ls-state-success-border)] bg-[var(--ls-state-success-bg)] text-[var(--ls-state-success-fg)]'
    case 'announced':
      return 'border-[var(--ls-state-info-border)] bg-[var(--ls-state-info-bg)] text-[var(--ls-state-info-fg)]'
    case 'conflicting':
      return 'border-[var(--ls-state-warning-border)] bg-[var(--ls-state-warning-bg)] text-[var(--ls-state-warning-fg)]'
    case 'news_reported':
      return 'border-[var(--ls-border-strong)] bg-[var(--ls-surface-subtle)] text-[var(--ls-heading)]'
    default:
      return 'border-stone-300 bg-stone-100 text-stone-900'
  }
}

function verificationLabelText(
  label: PublicInfoVerificationLabel,
  t: Translator['t'],
): string {
  switch (label) {
    case 'officially_confirmed':
      return t('publicInfo.statusOfficiallyConfirmed')
    case 'announced':
      return t('publicInfo.statusAnnounced')
    case 'news_reported':
      return t('publicInfo.statusNewsReported')
    case 'conflicting':
      return t('publicInfo.statusConflicting')
    default:
      return t('publicInfo.statusUnverified')
  }
}

function lifecycleLabelText(
  status: PublicPolicyLifecycleStatus,
  t: Translator['t'],
): string {
  switch (status) {
    case 'announced':
      return t('publicInfo.lifecycleAnnounced')
    case 'effective':
      return t('publicInfo.lifecycleEffective')
    case 'expired':
      return t('publicInfo.lifecycleExpired')
    case 'superseded':
      return t('publicInfo.lifecycleSuperseded')
    default:
      return t('publicInfo.lifecycleUnknown')
  }
}

export const PublicInformationCard: React.FC<PublicInformationCardProps> = ({
  info,
  locale = 'en',
  onNavigateSafe,
  onTriggerDraftWorkflow,
}) => {
  const { t } = createTranslator(undefined, locale)

  return (
    <section
      aria-label={t('publicInfo.heading')}
      className="w-full max-w-full min-w-0 break-words rounded-xl border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] p-3 text-xs text-[var(--ls-heading)] shadow-2xs"
    >
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--ls-border)] pb-2">
        <span
          className={`inline-flex items-center rounded-md border px-2 py-0.5 text-[11px] font-semibold ${verificationBadgeClasses(
            info.verification_label,
          )}`}
        >
          {verificationLabelText(info.verification_label, t)}
        </span>
        <span className="text-[11px] text-[var(--ls-muted)]">
          {t('publicInfo.checkedAtLabel')}: {info.checked_at_display}
        </span>
      </div>

      {info.jurisdiction && (
        <p className="mt-1.5 text-[11px] font-medium text-[var(--ls-ink-secondary)]">
          {t('publicInfo.jurisdictionLabel')}: {info.jurisdiction}
        </p>
      )}

      {info.mixed_personal_notice && (
        <p className="mt-2 rounded-md border border-[var(--ls-state-info-border)] bg-[var(--ls-state-info-bg)] px-2.5 py-1.5 text-[11px] text-[var(--ls-state-info-fg)]">
          {info.mixed_personal_notice}
        </p>
      )}

      {info.checklist_items.length > 0 && (
        <div className="mt-2.5">
          <p className="text-[11px] font-semibold text-[var(--ls-ink)]">
            {t('publicInfo.checklistHeading')}
          </p>
          <ul className="mt-1 list-disc space-y-1 pl-4 text-[11px] text-[var(--ls-ink-secondary)]">
            {info.checklist_items.map((item, idx) => (
              <li key={`${idx}-${item.slice(0, 16)}`}>{item}</li>
            ))}
          </ul>
        </div>
      )}

      {info.claims.length > 0 && (
        <div className="mt-2.5 space-y-1.5">
          <p className="text-[11px] font-semibold text-[var(--ls-ink)]">
            {t('publicInfo.claimsHeading')}
          </p>
          {info.claims.map((claim, idx) => (
            <div
              key={`${idx}-${claim.statement.slice(0, 16)}`}
              className="rounded-md border border-[var(--ls-border)] bg-[var(--ls-surface-subtle)] p-2 text-[11px]"
            >
              <div className="flex flex-wrap items-center gap-1.5 font-medium text-[var(--ls-heading)]">
                <span className="rounded bg-[var(--ls-surface-muted)] px-1.5 py-0.5 text-[10px] font-semibold text-[var(--ls-ink)]">
                  {lifecycleLabelText(claim.status, t)}
                </span>
                {claim.effective_date && (
                  <span className="text-[10px] text-[var(--ls-muted)]">
                    {t('publicInfo.effectiveDateLabel')}: {claim.effective_date}
                  </span>
                )}
                {claim.expiry_or_deadline && (
                  <span className="text-[10px] text-[var(--ls-muted)]">
                    {t('publicInfo.deadlineLabel')}: {claim.expiry_or_deadline}
                  </span>
                )}
              </div>
              <p className="mt-1 leading-snug text-[var(--ls-ink)]">{claim.statement}</p>
              {claim.supersedes && (
                <p className="mt-0.5 text-[10px] text-[var(--ls-muted)]">
                  {t('publicInfo.supersedesLabel')}: {claim.supersedes}
                </p>
              )}
              {claim.disagreement_note && (
                <p className="mt-1 text-[10px] font-medium text-[var(--ls-state-warning-fg)]">
                  {claim.disagreement_note}
                </p>
              )}
            </div>
          ))}
        </div>
      )}

      {info.sources.length > 0 && (
        <div className="mt-2.5 space-y-1">
          <p className="text-[11px] font-semibold text-[var(--ls-ink)]">
            {t('publicInfo.sourcesHeading')}
          </p>
          <ol className="space-y-1 text-[11px]">
            {info.sources.map((src, idx) => {
              const safeHref = getSafeExternalUrl(src.url)
              return (
                <li
                  key={src.source_id}
                  className="flex flex-col rounded border border-[var(--ls-border)] bg-[var(--ls-surface)] px-2 py-1"
                >
                  <div className="flex flex-wrap items-center gap-1.5">
                    <span className="font-semibold text-[var(--ls-ink)]">[{idx + 1}]</span>
                    {safeHref ? (
                      <a
                        href={safeHref}
                        target="_blank"
                        rel="noopener noreferrer"
                        className="font-medium text-[var(--ls-link)] underline break-all"
                      >
                        {src.title}
                      </a>
                    ) : (
                      <span className="font-medium text-[var(--ls-ink-secondary)]">{src.title}</span>
                    )}
                  </div>
                  <span className="text-[10px] text-[var(--ls-muted)]">
                    {src.domain} · {src.authority_label}
                  </span>
                </li>
              )
            })}
          </ol>
        </div>
      )}

      {info.disclaimer && (
        <p className="mt-2 rounded-md border border-[var(--ls-state-warning-border)] bg-[var(--ls-state-warning-bg)] px-2.5 py-1.5 text-[11px] text-[var(--ls-state-warning-fg)]">
          {info.disclaimer}
        </p>
      )}

      {info.next_actions.length > 0 && (
        <div className="mt-2.5 flex flex-wrap gap-1.5">
          {info.next_actions.map((act) => {
            if (act.kind === 'draft_grievance') {
              return (
                <button
                  key={act.action_id}
                  type="button"
                  onClick={() => onTriggerDraftWorkflow()}
                  className="rounded-md border border-[var(--ls-state-success-border)] bg-[var(--ls-state-success-bg)] px-2.5 py-1 text-[11px] font-semibold text-[var(--ls-state-success-fg)] hover:opacity-90"
                >
                  {act.label}
                </button>
              )
            }
            if (act.kind === 'open_portal' && act.route) {
              const safeUrl = getSafeExternalUrl(act.route)
              if (safeUrl) {
                return (
                  <a
                    key={act.action_id}
                    href={safeUrl}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="rounded-md border border-[var(--ls-link)]/40 bg-[var(--ls-surface)] px-2.5 py-1 text-[11px] font-medium text-[var(--ls-link)] hover:bg-[var(--ls-surface-subtle)]"
                  >
                    {act.label}
                  </a>
                )
              }
            }
            if (act.route && act.route.startsWith('/')) {
              return (
                <button
                  key={act.action_id}
                  type="button"
                  onClick={() => onNavigateSafe(act.route!)}
                  className="rounded-md border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-2.5 py-1 text-[11px] font-medium text-[var(--ls-ink)] hover:bg-[var(--ls-surface-subtle)]"
                >
                  {act.label}
                </button>
              )
            }
            return null
          })}
        </div>
      )}

      {info.search_attribution && info.search_attribution.suggestions.length > 0 && (
        <div className="mt-2.5 border-t border-[var(--ls-border)] pt-2">
          <div className="flex flex-wrap items-center justify-between gap-1 text-[10px] text-[var(--ls-muted)]">
            <span>{t('publicInfo.searchAttributionLabel')}</span>
            <span>{t('publicInfo.suggestionsHeading')}</span>
          </div>
          <div className="mt-1 flex flex-wrap gap-1.5">
            {info.search_attribution.suggestions.map((chip) => {
              const safeHref = getSafeExternalUrl(chip.search_url)
              if (!safeHref) return null
              return (
                <a
                  key={chip.label}
                  href={safeHref}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="rounded-full border border-[var(--ls-border-strong)] bg-[var(--ls-surface-subtle)] px-2.5 py-0.5 text-[10px] font-medium text-[var(--ls-ink-secondary)] hover:bg-[var(--ls-surface-muted)]"
                >
                  {chip.label}
                </a>
              )
            })}
          </div>
        </div>
      )}
    </section>
  )
}
