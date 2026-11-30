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
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight text-slate-900">
            {renderWelcomeHeading()}
          </h1>
          <p className="mt-1 text-sm text-slate-600">{t('dashboard.subtitle')}</p>
        </div>
        <button
          type="button"
          onClick={onRaiseGrievance}
          className="rounded-md bg-[var(--ls-brand-800)] px-4 py-2.5 text-sm font-medium text-white shadow-xs hover:bg-[var(--ls-brand-700)]"
        >
          {t('dashboard.raiseGrievance')}
        </button>
      </div>

      {errorMessage ? (
        <div
          role="alert"
          className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-900"
        >
          <span>{errorMessage}</span>
          <button
            type="button"
            onClick={onRetry}
            className="rounded border border-red-300 bg-white px-3 py-1 text-xs font-medium text-red-900"
          >
            {t('common.retry')}
          </button>
        </div>
      ) : null}

      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
          <p className="text-xs font-medium text-slate-600">{t('dashboard.totalGrievances')}</p>
          <p className="mt-2 text-2xl font-semibold tabular-nums text-slate-900">
            {isLoading ? '—' : counts.total}
          </p>
        </div>
        <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
          <p className="text-xs font-medium text-slate-600">{t('dashboard.underReview')}</p>
          <p className="mt-2 text-2xl font-semibold tabular-nums text-slate-900">
            {isLoading ? '—' : counts.under_review}
          </p>
        </div>
        <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
          <p className="text-xs font-medium text-slate-600">{t('dashboard.inProgress')}</p>
          <p className="mt-2 text-2xl font-semibold tabular-nums text-slate-900">
            {isLoading ? '—' : counts.in_progress}
          </p>
        </div>
        <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
          <p className="text-xs font-medium text-slate-600">{t('dashboard.resolved')}</p>
          <p className="mt-2 text-2xl font-semibold tabular-nums text-slate-900">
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

      <section className="rounded-xl border border-slate-200 bg-white shadow-xs">
        <div className="flex items-center justify-between border-b border-slate-100 px-5 py-4">
          <h2 className="text-sm font-semibold text-slate-900">
            {t('dashboard.recentGrievances')}
          </h2>
          {recent.length > 0 ? (
            <button
              type="button"
              onClick={onViewAll}
              className="text-xs font-medium text-blue-700 hover:underline"
            >
              {t('dashboard.viewAll')}
            </button>
          ) : null}
        </div>

        {receiptError ? (
          <p
            role="alert"
            className="border-b border-red-200 bg-red-50 px-5 py-2.5 text-sm text-red-900"
          >
            {receiptError}
          </p>
        ) : null}

        {isLoading ? (
          <p role="status" aria-live="polite" className="px-5 py-8 text-sm text-slate-600">
            {t('dashboard.loadingGrievances')}
          </p>
        ) : recent.length === 0 ? (
          <div className="px-5 py-10 text-center">
            <p className="text-sm font-medium text-slate-900">{t('dashboard.emptyTitle')}</p>
            <p className="mt-1 text-sm text-slate-600">{t('dashboard.emptyDescription')}</p>
            <button
              type="button"
              onClick={onRaiseGrievance}
              className="mt-4 rounded-md bg-blue-700 px-4 py-2 text-sm font-medium text-white hover:bg-blue-800"
            >
              {t('dashboard.createFirstGrievance')}
            </button>
          </div>
        ) : (
          <ul className="divide-y divide-slate-100">
            {recent.map((item) => {
              const categoryLabel = resolveCategoryLabel(
                item.category_id,
                item.category_name,
                nativeLanguage,
              )
              return (
                <li
                  key={item.id}
                  className="flex flex-wrap items-center justify-between gap-3 px-5 py-4"
                >
                  <div className="min-w-0">
                    <div className="flex flex-wrap items-center gap-2">
                      <span
                        translate="no"
                        className="notranslate font-mono text-xs text-slate-500"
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
                      className="notranslate mt-1 text-sm font-medium text-slate-900"
                    >
                      {item.title}
                    </p>
                    <p className="mt-0.5 text-xs text-slate-600">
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
                      className="rounded-md border border-slate-200 bg-white px-3 py-1.5 text-xs font-medium text-slate-800 hover:bg-slate-50"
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
