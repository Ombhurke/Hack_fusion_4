import React, { useState } from 'react'
import { ReceiptDownloadButton } from '../../components/ReceiptDownloadButton'
import { StatusPill } from '../../components/StatusPill'
import { resolveCategoryLabel } from '../../i18n/controlledCatalog'
import { translateCanonicalStatus } from '../../i18n/i18n'
import { useLocale } from '../../i18n/localeContextState'
import type { CitizenProfile, GrievanceListResponse } from '../../types/citizen'
import {
  OfflineDraftBanner,
  useOfflineDraft,
  type OfflineDraftStorage,
} from '../offline-drafts'

interface DashboardScreenProps {
  profile: CitizenProfile
  grievanceData: GrievanceListResponse | null
  isLoading: boolean
  errorMessage: string | null
  onRetry: () => void
  onRaiseGrievance: () => void
  onResumeDraft?: () => void
  onViewAll: () => void
  onOpenDetail: (refOrId: string) => void
  draftStorage?: OfflineDraftStorage
}

export const DashboardScreen: React.FC<DashboardScreenProps> = ({
  profile,
  grievanceData,
  isLoading,
  errorMessage,
  onRetry,
  onRaiseGrievance,
  onResumeDraft,
  onViewAll,
  onOpenDetail,
  draftStorage,
}) => {
  const { t, tDynamic, nativeLanguage, formatDate } = useLocale()
  const [receiptError, setReceiptError] = useState<string | null>(null)
  const { existingDraft, clearDraft } = useOfflineDraft({
    userId: profile.id,
    storage: draftStorage,
  })
  const counts = grievanceData?.counts ?? {
    total: 0,
    under_review: 0,
    in_progress: 0,
    resolved: 0,
    closed: 0,
  }
  const recent = grievanceData?.items.slice(0, 5) ?? []

  const renderWelcomeHeading = () => {
    if (!profile.display_name) {
      return t('dashboard.welcome', { name: t('dashboard.defaultCitizenName') })
    }
    const template = t('dashboard.welcome', { name: '__CITIZEN_NAME__' })
    const [before, after = ''] = template.split('__CITIZEN_NAME__')
    return (
      <>
        {before}
        <span translate="no" className="notranslate">
          {profile.display_name}
        </span>
        {after}
      </>
    )
  }

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-4 rounded-xl border border-[var(--ls-border)] bg-white/95 px-5 py-4 shadow-xs backdrop-blur-sm">
        <div>
          <h1 className="ls-serif text-3xl font-bold tracking-tight text-[var(--ls-ink)]">
            {renderWelcomeHeading()}
          </h1>
          <p className="mt-1 text-sm text-[var(--ls-muted)]">{t('dashboard.subtitle')}</p>
        </div>
        <button
          type="button"
          onClick={onRaiseGrievance}
          className="rounded-md bg-[var(--ls-brand-800)] px-4 py-2.5 text-sm font-semibold text-white hover:bg-[var(--ls-brand-700)]"
        >
          {t('dashboard.raiseGrievance')}
        </button>
      </div>

      {errorMessage ? (
        <div
          role="alert"
          className="flex flex-wrap items-center justify-between gap-3 rounded-md border border-red-300 bg-[#FDECEC] px-4 py-3 text-sm text-red-900"
        >
          <span>{errorMessage}</span>
          <button
            type="button"
            onClick={onRetry}
            className="rounded border border-red-300 bg-white px-3 py-1 text-xs font-semibold text-red-900 hover:bg-red-50"
          >
            {t('common.retry')}
          </button>
        </div>
      ) : null}

      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <div className="rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface)] p-4">
          <p className="text-xs font-medium text-[var(--ls-muted)]">{t('dashboard.totalGrievances')}</p>
          <p className="mt-2 text-3xl font-bold tabular-nums text-[var(--ls-ink)]">
            {isLoading ? '—' : counts.total}
          </p>
        </div>
        <div className="rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface)] p-4">
          <p className="text-xs font-medium text-[var(--ls-muted)]">{t('dashboard.underReview')}</p>
          <p className="mt-2 text-3xl font-bold tabular-nums text-[var(--ls-ink)]">
            {isLoading ? '—' : counts.under_review}
          </p>
        </div>
        <div className="rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface)] p-4">
          <p className="text-xs font-medium text-[var(--ls-muted)]">{t('dashboard.inProgress')}</p>
          <p className="mt-2 text-3xl font-bold tabular-nums text-[var(--ls-ink)]">
            {isLoading ? '—' : counts.in_progress}
          </p>
        </div>
        <div className="rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface)] p-4">
          <p className="text-xs font-medium text-[var(--ls-muted)]">{t('dashboard.resolved')}</p>
          <p className="mt-2 text-3xl font-bold tabular-nums text-[var(--ls-ink)]">
            {isLoading ? '—' : counts.resolved + counts.closed}
          </p>
        </div>
      </div>

      {existingDraft ? (
        <OfflineDraftBanner
          draft={existingDraft}
          variant="dashboard"
          onResume={() => {
            if (onResumeDraft) {
              onResumeDraft()
            } else {
              onRaiseGrievance()
            }
          }}
          onDiscard={() => void clearDraft()}
        />
      ) : null}

      <section className="rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface)]">
        <div className="flex items-center justify-between border-b border-[var(--ls-border-strong)] px-5 py-4">
          <h2 className="ls-serif text-lg font-bold text-[var(--ls-ink)]">
            {t('dashboard.recentGrievances')}
          </h2>
          {recent.length > 0 ? (
            <button
              type="button"
              onClick={onViewAll}
              className="rounded border border-[var(--ls-brand-800)]/40 bg-white px-3 py-1 text-xs font-semibold text-[var(--ls-brand-800)] hover:bg-[var(--ls-brand-50)]"
            >
              {t('dashboard.viewAll')}
            </button>
          ) : null}
        </div>

        {receiptError ? (
          <p
            role="alert"
            className="border-b border-red-300 bg-[#FDECEC] px-5 py-2.5 text-sm text-red-900"
          >
            {receiptError}
          </p>
        ) : null}

        {isLoading ? (
          <div role="status" aria-live="polite" aria-label={t('dashboard.loadingGrievances')} className="divide-y divide-[#e5e5e5] p-5 animate-pulse">
            {[0, 1, 2].map((row) => (
              <div key={row} className="flex items-center justify-between gap-4 py-3.5 first:pt-0 last:pb-0">
                <div className="space-y-2 flex-1">
                  <div className="h-4 w-44 rounded bg-[#e5e5e5]" />
                  <div className="h-3 w-64 max-w-full rounded bg-[#e5e5e5]" />
                </div>
                <div className="h-6 w-20 rounded-full bg-[#fff4dc]" />
              </div>
            ))}
            <span className="sr-only">{t('dashboard.loadingGrievances')}</span>
          </div>
        ) : recent.length === 0 ? (
          <div className="px-5 py-10 text-center">
            <p className="text-sm font-semibold text-[var(--ls-ink)]">{t('dashboard.emptyTitle')}</p>
            <p className="mt-1 text-sm text-[var(--ls-muted)]">{t('dashboard.emptyDescription')}</p>
            <button
              type="button"
              onClick={onRaiseGrievance}
              className="mt-4 rounded-md bg-[var(--ls-brand-800)] px-4 py-2 text-sm font-semibold text-white hover:bg-[var(--ls-brand-700)]"
            >
              {t('dashboard.createFirstGrievance')}
            </button>
          </div>
        ) : (
          <ul className="divide-y divide-[var(--ls-border)]">
            {recent.map((item) => {
              const categoryLabel = resolveCategoryLabel(
                item.category_id,
                item.category_name,
                nativeLanguage,
              )
              return (
                <li
                  key={item.id}
                  className="flex flex-wrap items-center justify-between gap-3 px-5 py-4 hover:bg-[var(--ls-surface-paper)]/40"
                >
                  <div className="min-w-0">
                    <div className="flex flex-wrap items-center gap-2">
                      <span
                        translate="no"
                        className="notranslate rounded border border-[var(--ls-border)] bg-[var(--ls-surface-paper)] px-2 py-0.5 font-mono text-xs font-semibold text-[var(--ls-ink)]"
                      >
                        {item.tracking_ref}
                      </span>
                      <StatusPill
                        canonicalStatus={item.canonical_status}
                        label={translateCanonicalStatus(
                          tDynamic,
                          item.canonical_status,
                          item.status_label,
                        )}
                      />
                    </div>
                    <p
                      translate="no"
                      className="notranslate mt-1.5 text-sm font-semibold text-[var(--ls-ink)]"
                    >
                      {item.title}
                    </p>
                    <p className="mt-0.5 text-xs text-[var(--ls-muted)]">
                      <span translate="no" className="notranslate">
                        {categoryLabel}
                      </span>{' '}
                      ·{' '}
                      <span translate="no" className="notranslate">
                        {item.department_name}
                      </span>{' '}
                      · {t('dashboard.submittedOn', { date: formatDate(item.created_at) })}
                    </p>
                  </div>
                  <div className="flex flex-wrap items-center gap-2">
                    <ReceiptDownloadButton
                      trackingRef={item.tracking_ref}
                      variant="compact"
                      onError={setReceiptError}
                    />
                    <button
                      type="button"
                      onClick={() => onOpenDetail(item.tracking_ref)}
                      className="rounded-md border border-[var(--ls-border)] bg-white px-3 py-1.5 text-xs font-semibold text-[var(--ls-ink)] hover:bg-[var(--ls-brand-50)] hover:border-[var(--ls-brand-800)]"
                    >
                      {t('dashboard.viewDetails')}
                    </button>
                  </div>
                </li>
              )
            })}
          </ul>
        )}
      </section>
    </div>
  )
}
