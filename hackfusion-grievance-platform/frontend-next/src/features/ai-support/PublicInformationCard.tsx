'use client'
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
      return 'border-emerald-300 bg-emerald-50 text-emerald-950'
    case 'announced':
      return 'border-sky-300 bg-sky-50 text-sky-950'
    case 'conflicting':
      return 'border-amber-300 bg-amber-50 text-amber-950'
    case 'news_reported':
      return 'border-slate-300 bg-slate-100 text-slate-900'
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
      className="w-full max-w-full min-w-0 break-words rounded-xl border border-[#CBD5E1] bg-white p-3 text-xs text-[#0F172A] shadow-2xs"
    >
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[#E2E8F0] pb-2">
        <span
          className={`inline-flex items-center rounded-md border px-2 py-0.5 text-[11px] font-semibold ${verificationBadgeClasses(
            info.verification_label,
          )}`}
        >
          {verificationLabelText(info.verification_label, t)}
        </span>
        <span className="text-[11px] text-[#475569]">
          {t('publicInfo.checkedAtLabel')}: {info.checked_at_display}
        </span>
      </div>

      {info.jurisdiction && (
        <p className="mt-1.5 text-[11px] font-medium text-[#334155]">
          {t('publicInfo.jurisdictionLabel')}: {info.jurisdiction}
        </p>
      )}

      {info.mixed_personal_notice && (
        <p className="mt-2 rounded-md border border-sky-200 bg-sky-50 px-2.5 py-1.5 text-[11px] text-sky-950">
          {info.mixed_personal_notice}
        </p>
      )}

      {info.checklist_items.length > 0 && (
        <div className="mt-2.5">
          <p className="text-[11px] font-semibold text-[#1E293B]">
            {t('publicInfo.checklistHeading')}
          </p>
          <ul className="mt-1 list-disc space-y-1 pl-4 text-[11px] text-[#334155]">
            {info.checklist_items.map((item, idx) => (
              <li key={`${idx}-${item.slice(0, 16)}`}>{item}</li>
            ))}
          </ul>
        </div>
      )}

      {info.claims.length > 0 && (
        <div className="mt-2.5 space-y-1.5">
          <p className="text-[11px] font-semibold text-[#1E293B]">
            {t('publicInfo.claimsHeading')}
          </p>
          {info.claims.map((claim, idx) => (
            <div
              key={`${idx}-${claim.statement.slice(0, 16)}`}
              className="rounded-md border border-[#E2E8F0] bg-[#F8FAFC] p-2 text-[11px]"
            >
              <div className="flex flex-wrap items-center gap-1.5 font-medium text-[#0F172A]">
                <span className="rounded bg-[#E2E8F0] px-1.5 py-0.5 text-[10px] font-semibold text-[#1E293B]">
                  {lifecycleLabelText(claim.status, t)}
                </span>
                {claim.effective_date && (
                  <span className="text-[10px] text-[#475569]">
                    {t('publicInfo.effectiveDateLabel')}: {claim.effective_date}
                  </span>
                )}
                {claim.expiry_or_deadline && (
                  <span className="text-[10px] text-[#475569]">
                    {t('publicInfo.deadlineLabel')}: {claim.expiry_or_deadline}
                  </span>
                )}
              </div>
              <p className="mt-1 leading-snug text-[#1E293B]">{claim.statement}</p>
              {claim.supersedes && (
                <p className="mt-0.5 text-[10px] text-[#475569]">
                  {t('publicInfo.supersedesLabel')}: {claim.supersedes}
                </p>
              )}
              {claim.disagreement_note && (
                <p className="mt-1 text-[10px] font-medium text-amber-900">
                  {claim.disagreement_note}
                </p>
              )}
            </div>
          ))}
        </div>
      )}

      {info.sources.length > 0 && (
        <div className="mt-2.5 space-y-1">
          <p className="text-[11px] font-semibold text-[#1E293B]">
            {t('publicInfo.sourcesHeading')}
          </p>
          <ol className="space-y-1 text-[11px]">
            {info.sources.map((src, idx) => {
              const safeHref = getSafeExternalUrl(src.url)
              return (
                <li
                  key={src.source_id}
                  className="flex flex-col rounded border border-[#E2E8F0] bg-white px-2 py-1"
                >
                  <div className="flex flex-wrap items-center gap-1.5">
                    <span className="font-semibold text-[#1E293B]">[{idx + 1}]</span>
                    {safeHref ? (
                      <a
                        href={safeHref}
                        target="_blank"
                        rel="noopener noreferrer"
                        className="font-medium text-[#0F4C81] underline break-all"
                      >
                        {src.title}
                      </a>
                    ) : (
                      <span className="font-medium text-[#334155]">{src.title}</span>
                    )}
                  </div>
                  <span className="text-[10px] text-[#64748B]">
                    {src.domain} · {src.authority_label}
                  </span>
                </li>
              )
            })}
          </ol>
        </div>
      )}

      {info.disclaimer && (
        <p className="mt-2 rounded-md border border-amber-200 bg-amber-50 px-2.5 py-1.5 text-[11px] text-amber-950">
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
                  className="rounded-md border border-[#14532D] bg-[#F0FDF4] px-2.5 py-1 text-[11px] font-semibold text-[#14532D] hover:bg-[#DCFCE7]"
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
                    className="rounded-md border border-[#0F4C81]/40 bg-white px-2.5 py-1 text-[11px] font-medium text-[#0F4C81] hover:bg-slate-50"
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
                  className="rounded-md border border-[#CBD5E1] bg-white px-2.5 py-1 text-[11px] font-medium text-[#1E293B] hover:bg-slate-50"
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
        <div className="mt-2.5 border-t border-[#E2E8F0] pt-2">
          <div className="flex flex-wrap items-center justify-between gap-1 text-[10px] text-[#64748B]">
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
                  className="rounded-full border border-[#CBD5E1] bg-[#F8FAFC] px-2.5 py-0.5 text-[10px] font-medium text-[#334155] hover:bg-[#E2E8F0]"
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
