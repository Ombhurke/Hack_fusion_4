import React, { useId, useRef, useState } from 'react'
import { ReceiptDownloadButton } from '../../components/ReceiptDownloadButton'
import { StatusPill } from '../../components/StatusPill'
import { RadiusSearchPanel } from '../location/RadiusSearchPanel'
import { resolveCategoryLabel } from '../../i18n/controlledCatalog'
import { translateCanonicalStatus } from '../../i18n/i18n'
import { useLocale } from '../../i18n/localeContextState'
import type {
  CategoryMasterItem,
  GrievanceFilterGroup,
  GrievanceListResponse,
} from '../../types/citizen'

interface MyGrievancesScreenProps {
  data: GrievanceListResponse | null
  categories?: CategoryMasterItem[]
  activeFilter: GrievanceFilterGroup
  isLoading: boolean
  errorMessage: string | null
  onChangeFilter: (filter: GrievanceFilterGroup) => void
  onRetry: () => void
  onOpenDetail: (refOrId: string) => void
  onRaiseNew: () => void
}

const FILTER_IDS: GrievanceFilterGroup[] = [
  'all',
  'under_review',
  'in_progress',
  'resolved',
  'closed',
]

export const MyGrievancesScreen: React.FC<MyGrievancesScreenProps> = ({
  data,
  categories = [],
  activeFilter,
  isLoading,
  errorMessage,
  onChangeFilter,
  onRetry,
  onOpenDetail,
  onRaiseNew,
}) => {
  const { t, tDynamic, nativeLanguage, formatDate } = useLocale()
  const [receiptError, setReceiptError] = useState<string | null>(null)
  const [showRadiusSearch, setShowRadiusSearch] = useState(false)
  const items = data?.items ?? []
  const tabRefs = useRef<(HTMLButtonElement | null)[]>([])
  const panelId = useId()

  const handleTabKeyDown = (event: React.KeyboardEvent, index: number) => {
    let nextIndex = -1
    if (event.key === 'ArrowRight') {
      nextIndex = (index + 1) % FILTER_IDS.length
    } else if (event.key === 'ArrowLeft') {
      nextIndex = (index - 1 + FILTER_IDS.length) % FILTER_IDS.length
    } else if (event.key === 'Home') {
      nextIndex = 0
    } else if (event.key === 'End') {
      nextIndex = FILTER_IDS.length - 1
    }

    if (nextIndex >= 0) {
      event.preventDefault()
      onChangeFilter(FILTER_IDS[nextIndex])
      tabRefs.current[nextIndex]?.focus()
    }
  }

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-4 rounded-xl border border-[var(--ls-border)] bg-white/95 px-5 py-4 shadow-xs backdrop-blur-sm">
        <div>
          <h1 className="ls-serif text-3xl font-bold text-[var(--ls-ink)]">
            {t('myGrievances.title')}
          </h1>
          <p className="mt-1 text-sm text-[var(--ls-muted)]">{t('myGrievances.subtitle')}</p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            aria-expanded={showRadiusSearch}
            onClick={() => setShowRadiusSearch((prev) => !prev)}
            className="rounded-md border border-[var(--ls-border)] bg-white px-3.5 py-2 text-sm font-medium text-[var(--ls-ink)] hover:bg-[var(--ls-brand-50)]"
          >
            {showRadiusSearch
              ? t('myGrievances.radiusSearch.toggleClose')
              : t('myGrievances.radiusSearch.toggleOpen')}
          </button>
          <button
            type="button"
            onClick={onRaiseNew}
            className="rounded-md bg-[var(--ls-brand-800)] px-4 py-2 text-sm font-semibold text-white hover:bg-[var(--ls-brand-700)]"
          >
            {t('myGrievances.newGrievance')}
          </button>
        </div>
      </div>

      {showRadiusSearch ? (
        <RadiusSearchPanel categories={categories} onOpenDetail={onOpenDetail} />
      ) : null}

      <div
        role="tablist"
        aria-label={t('myGrievances.filterAriaLabel')}
        className="flex flex-wrap gap-2"
      >
        {FILTER_IDS.map((filterId, idx) => {
          const active = activeFilter === filterId
          return (
            <button
              key={filterId}
              ref={(el) => {
                tabRefs.current[idx] = el
              }}
              type="button"
              role="tab"
              aria-selected={active}
              aria-controls={panelId}
              tabIndex={active ? 0 : -1}
              onClick={() => onChangeFilter(filterId)}
              onKeyDown={(e) => handleTabKeyDown(e, idx)}
              className={`rounded-md border px-3.5 py-1.5 text-xs font-semibold transition-colors ${
                active
                  ? 'border-[var(--ls-brand-800)] bg-[var(--ls-brand-800)] text-white'
                  : 'border-[var(--ls-border)] bg-white text-[var(--ls-ink)] hover:bg-[var(--ls-brand-50)]'
              }`}
            >
              {t(`myGrievances.filters.${filterId}`)}
            </button>
          )
        })}
      </div>

      {!isLoading && !errorMessage ? (
        <p role="status" aria-live="polite" className="sr-only">
          {t('myGrievances.resultsCount', { count: items.length })}
        </p>
      ) : null}

      {errorMessage ? (
        <div
          role="alert"
          className="flex flex-wrap items-center justify-between gap-3 rounded-md border border-red-300 bg-[#FDECEC] px-4 py-3 text-sm text-red-900"
        >
          <span>{errorMessage}</span>
          <button
            type="button"
            onClick={onRetry}
            className="rounded border border-red-300 bg-white px-3 py-1 text-xs font-semibold text-red-900"
          >
            {t('common.retry')}
          </button>
        </div>
      ) : null}

      <div id={panelId} role="tabpanel" className="rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface)]">
        {receiptError ? (
          <p
            role="alert"
            className="border-b border-red-300 bg-[#FDECEC] px-5 py-2.5 text-sm text-red-900"
          >
            {receiptError}
          </p>
        ) : null}
        {isLoading ? (
          <div role="status" aria-live="polite" aria-label={t('myGrievances.loading')} className="divide-y divide-[#e5e5e5] p-5 animate-pulse">
            {[0, 1, 2, 3].map((row) => (
              <div key={row} className="flex items-center justify-between gap-4 py-4 first:pt-0 last:pb-0">
                <div className="space-y-2 flex-1">
                  <div className="h-4 w-44 rounded bg-[#e5e5e5]" />
                  <div className="h-3 w-72 max-w-full rounded bg-[#e5e5e5]" />
                </div>
                <div className="h-6 w-24 rounded-full bg-[#fff4dc]" />
              </div>
            ))}
            <span className="sr-only">{t('myGrievances.loading')}</span>
          </div>
        ) : items.length === 0 ? (
          <div className="px-5 py-10 text-center">
            <p className="text-sm font-semibold text-[var(--ls-ink)]">
              {activeFilter === 'all'
                ? t('myGrievances.emptyAllTitle')
                : t('myGrievances.emptyFilteredTitle')}
            </p>
            <p className="mt-1 text-sm text-[var(--ls-muted)]">
              {activeFilter === 'all'
                ? t('myGrievances.emptyAllDescription')
                : t('myGrievances.emptyFilteredDescription')}
            </p>
          </div>
        ) : (
          <ul className="divide-y divide-[var(--ls-border)]">
            {items.map((item) => {
              const categoryLabel = resolveCategoryLabel(
                item.category_id,
                item.category_name,
                nativeLanguage,
              )
              return (
                <li
                  key={item.id}
                  className="flex flex-wrap items-center justify-between gap-4 px-5 py-4 hover:bg-[var(--ls-surface-paper)]/40"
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
                      · {t('myGrievances.submittedOn', { date: formatDate(item.created_at) })}
                      {item.updated_at !== item.created_at
                        ? ` · ${t('myGrievances.updatedOn', { date: formatDate(item.updated_at) })}`
                        : ''}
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
                      className="rounded-md border border-[var(--ls-border)] bg-white px-3.5 py-1.5 text-xs font-semibold text-[var(--ls-ink)] hover:bg-[var(--ls-brand-50)] hover:border-[var(--ls-brand-800)]"
                    >
                      {t('myGrievances.openDetails')}
                    </button>
                  </div>
                </li>
              )
            })}
          </ul>
        )}
      </div>
    </div>
  )
}
