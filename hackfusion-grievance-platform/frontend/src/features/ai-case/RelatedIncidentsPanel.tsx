import React from 'react'
import { useLocale } from '../../i18n/localeContextState'
import type { RelatedIncidentDetectionResult } from './contracts'

interface RelatedIncidentsPanelProps {
  result: RelatedIncidentDetectionResult | null
  isLoading?: boolean
}

const matchBadgeClass = (matchType: RelatedIncidentDetectionResult['suggestions'][number]['match_type']) => {
  if (matchType === 'same_citizen_duplicate') return 'bg-amber-100 text-amber-900'
  if (matchType === 'similar_different_location') return 'bg-slate-200 text-slate-800'
  if (matchType === 'recurring_root_cause') return 'bg-indigo-100 text-indigo-800'
  return 'bg-blue-100 text-blue-800'
}

export const RelatedIncidentsPanel: React.FC<RelatedIncidentsPanelProps> = ({
  result,
  isLoading = false,
}) => {
  const { t } = useLocale()

  if (isLoading) {
    return (
      <div role="status" className="rounded-lg border border-slate-200 bg-slate-50 p-4 text-xs text-slate-600">
        {t('aiCase.relatedLoading')}
      </div>
    )
  }

  if (!result) return null

  return (
    <section
      aria-label={t('aiCase.relatedHeading')}
      className="space-y-3 rounded-lg border border-slate-200 bg-white p-4 shadow-2xs"
    >
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-100 pb-2">
        <div>
          <h3 className="text-sm font-semibold text-slate-900">{t('aiCase.relatedHeading')}</h3>
          <p className="font-mono text-[11px] text-slate-500">
            Source: {result.source_grievance_id} · No auto-merge
          </p>
        </div>
        <span className="text-[11px] text-slate-500">{t('aiCase.preserveRefsNote')}</span>
      </div>

      {result.suggestions.length === 0 ? (
        <p className="text-xs text-slate-500">{t('aiCase.relatedEmpty')}</p>
      ) : (
        <ul className="space-y-2">
          {result.suggestions.map((item) => (
            <li
              key={item.target_grievance_id}
              className="rounded-md border border-slate-200 bg-slate-50 p-3 text-xs"
            >
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="font-mono font-semibold text-slate-900">
                    {item.target_reference}
                  </span>
                  <span className="font-mono text-[11px] text-slate-500">
                    ID: {item.target_grievance_id}
                  </span>
                </div>
                <span
                  className={`rounded px-2 py-0.5 text-[11px] font-medium ${matchBadgeClass(item.match_type)}`}
                >
                  {item.match_type} ({Math.round(item.similarity_score * 100)}%)
                </span>
              </div>
              <p className="mt-1 text-slate-700">{item.explanation}</p>
              {item.matched_signals.length > 0 && (
                <p className="mt-1 text-[11px] text-slate-600">
                  Signals: {item.matched_signals.join(', ')}
                </p>
              )}
              {item.score_meaning && (
                <p className="mt-1 text-[11px] text-slate-500">{item.score_meaning}</p>
              )}
              {item.uncertainty_notes && item.uncertainty_notes.length > 0 && (
                <ul className="mt-1 list-disc pl-4 text-[11px] text-amber-800">
                  {item.uncertainty_notes.map((note) => (
                    <li key={note}>{note}</li>
                  ))}
                </ul>
              )}
            </li>
          ))}
        </ul>
      )}

      {result.limitations && result.limitations.length > 0 && (
        <div className="rounded-md border border-slate-200 bg-slate-50 px-3 py-2 text-[11px] text-slate-600">
          <span className="font-medium text-slate-700">Limitations:</span>{' '}
          {result.limitations.join(' ')}
        </div>
      )}
    </section>
  )
}
