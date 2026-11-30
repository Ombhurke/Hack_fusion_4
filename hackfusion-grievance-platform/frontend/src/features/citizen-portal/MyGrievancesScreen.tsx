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
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-xl font-semibold text-slate-900">{t('myGrievances.title')}</h1>
          <p className="mt-1 text-sm text-slate-600">{t('myGrievances.subtitle')}</p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            aria-expanded={showRadiusSearch}
            onClick={() => setShowRadiusSearch((prev) => !prev)}
            className="rounded-md border border-slate-300 bg-white px-3.5 py-2 text-sm font-medium text-slate-800 hover:bg-slate-50"
          >
            {showRadiusSearch
              ? t('myGrievances.radiusSearch.toggleClose')
              : t('myGrievances.radiusSearch.toggleOpen')}
          </button>
          <button
            type="button"
            onClick={onRaiseNew}
            className="rounded-md bg-[var(--ls-brand-800)] px-4 py-2 text-sm font-medium text-white hover:bg-[var(--ls-brand-700)]"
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
              className={`rounded-md border px-3 py-1.5 text-xs font-medium transition-colors ${
                active
                  ? 'border-blue-700 bg-blue-700 text-white'
                  : 'border-slate-200 bg-white text-slate-700 hover:bg-slate-50'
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

      <div id={panelId} role="tabpanel" className="rounded-xl border border-slate-200 bg-white shadow-xs">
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
            {t('myGrievances.loading')}
          </p>
        ) : items.length === 0 ? (
          <div className="px-5 py-10 text-center">
            <p className="text-sm font-medium text-slate-900">
              {activeFilter === 'all'
                ? t('myGrievances.emptyAllTitle')
                : t('myGrievances.emptyFilteredTitle')}
            </p>
            <p className="mt-1 text-sm text-slate-600">
              {activeFilter === 'all'
                ? t('myGrievances.emptyAllDescription')
                : t('myGrievances.emptyFilteredDescription')}
            </p>
          </div>
        ) : (
          <ul className="divide-y divide-slate-100">
            {items.map((item) => {
              const categoryLabel = resolveCategoryLabel(
                item.category_id,
                item.category_name,
                nativeLanguage,
              )
              return (
                <li
                  key={item.id}
                  className="flex flex-wrap items-center justify-between gap-4 px-5 py-4"
                >
                  <div className="min-w-0">
                    <div className="flex flex-wrap items-center gap-2">
                      <span
                        translate="no"
                        className="notranslate font-mono text-xs font-medium text-slate-600"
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
                      className="rounded-md border border-slate-200 bg-white px-3.5 py-1.5 text-xs font-medium text-slate-800 hover:bg-slate-50"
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
