import React from 'react'
import { translateCanonicalStatus, translatePriorityLevel } from '../../i18n/i18n'
import { useLocale } from '../../i18n/localeContextState'
import type { PivotDrilldownResponse } from '../../types/officer'

export interface PivotDrilldownPanelProps {
  rowLabel: string
  colLabel: string
  data: PivotDrilldownResponse | null
  isLoading: boolean
  errorMessage: string | null
  onClose: () => void
  onPageChange: (nextOffset: number) => void
}

export const PivotDrilldownPanel: React.FC<PivotDrilldownPanelProps> = ({
  rowLabel,
  colLabel,
  data,
  isLoading,
  errorMessage,
  onClose,
  onPageChange,
}) => {
  const { t, tDynamic, formatDateTime } = useLocale()

  return (
    <section
      aria-label={t('officerPivot.drilldownHeading')}
      className="space-y-4 rounded-xl border border-slate-300 bg-white p-5 shadow-xs"
    >
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-200 pb-3">
        <div>
          <h2 className="text-base font-semibold text-slate-900">
            {t('officerPivot.drilldownHeading')}: {rowLabel} · {colLabel}
          </h2>
          <p className="mt-0.5 text-xs text-slate-600">{t('officerPivot.drilldownPrivacyNote')}</p>
        </div>
        <button
          type="button"
          onClick={onClose}
          className="rounded-md border border-slate-300 bg-white px-3 py-1 text-xs font-medium text-slate-700 hover:bg-slate-50"
        >
          {t('officerQueue.closePreview')}
        </button>
      </div>

      {isLoading ? (
        <p role="status" className="text-sm text-slate-600">
          {t('officerPivot.loadingDrilldown')}
        </p>
      ) : errorMessage ? (
        <p role="alert" className="rounded-md border border-red-200 bg-red-50 p-3 text-xs text-red-800">
          {errorMessage}
        </p>
      ) : data ? (
        data.items.length === 0 ? (
          <p className="text-sm text-slate-600">{t('officerPivot.emptyDrilldown')}</p>
        ) : (
          <>
            <div className="overflow-x-auto">
              <table className="min-w-full divide-y divide-slate-200 text-left text-xs">
                <thead className="bg-slate-50 text-slate-600">
                  <tr>
                    <th scope="col" className="px-3 py-2 font-medium">
                      {t('officerPivot.columns.ref')}
                    </th>
                    <th scope="col" className="px-3 py-2 font-medium">
                      {t('officerPivot.columns.title')}
                    </th>
                    <th scope="col" className="px-3 py-2 font-medium">
                      {t('officerQueue.departmentLabel')}
                    </th>
                    <th scope="col" className="px-3 py-2 font-medium">
                      {t('officerQueue.categoryLabel')}
                    </th>
                    <th scope="col" className="px-3 py-2 font-medium">
                      {t('officerQueue.priorityLabel')}
                    </th>
                    <th scope="col" className="px-3 py-2 font-medium">
                      {t('officerQueue.statusLabel')}
                    </th>
                    <th scope="col" className="px-3 py-2 font-medium">
                      {t('officerPivot.columns.createdAt')}
                    </th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-200 bg-white">
                  {data.items.map((item) => (
                    <tr key={item.id}>
                      <td className="px-3 py-2 font-mono font-semibold text-slate-900">
                        {item.tracking_ref}
                      </td>
                      <td className="px-3 py-2 text-slate-800">{item.title}</td>
                      <td className="px-3 py-2 text-slate-700">{item.department_name}</td>
                      <td className="px-3 py-2 text-slate-700">{item.category_name}</td>
                      <td className="px-3 py-2 text-slate-700">
                        {item.priority ? translatePriorityLevel(tDynamic, item.priority) : '—'}
                      </td>
                      <td className="px-3 py-2 text-slate-700">
                        {translateCanonicalStatus(tDynamic, item.canonical_status, item.status_label)}
                      </td>
                      <td className="px-3 py-2 tabular-nums text-slate-600">
                        {formatDateTime(item.created_at)}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>

            <div className="flex items-center justify-between text-xs text-slate-600">
              <span>
                {data.offset + 1}–{data.offset + data.items.length} / {data.total}
              </span>
              <div className="flex gap-2">
                <button
                  type="button"
                  disabled={data.offset === 0}
                  onClick={() => onPageChange(Math.max(0, data.offset - data.limit))}
                  className="rounded border border-slate-300 bg-white px-2.5 py-1 font-medium text-slate-700 disabled:opacity-40"
                >
                  {t('officerQueue.prevPage')}
                </button>
                <button
                  type="button"
                  disabled={!data.has_more}
                  onClick={() => onPageChange(data.offset + data.limit)}
                  className="rounded border border-slate-300 bg-white px-2.5 py-1 font-medium text-slate-700 disabled:opacity-40"
                >
                  {t('officerQueue.nextPage')}
                </button>
              </div>
            </div>
          </>
        )
      ) : null}
    </section>
  )
}
