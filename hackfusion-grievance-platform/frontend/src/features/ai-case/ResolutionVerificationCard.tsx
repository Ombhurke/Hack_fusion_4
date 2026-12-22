import React from 'react'
import { useLocale } from '../../i18n/localeContextState'
import type { ResolutionVerificationResult } from './contracts'

interface ResolutionVerificationCardProps {
  verification: ResolutionVerificationResult | null
}

const evidenceStatusBadgeClass = (
  status: ResolutionVerificationResult['evidence_comparison_status'],
) => {
  if (status === 'matched') return 'border-emerald-200 bg-emerald-50 text-emerald-800'
  if (status === 'irrelevant') return 'border-red-200 bg-red-50 text-red-800'
  return 'border-amber-200 bg-amber-50 text-amber-900'
}

export const ResolutionVerificationCard: React.FC<ResolutionVerificationCardProps> = ({
  verification,
}) => {
  const { t } = useLocale()
  if (!verification) return null

  return (
    <section
      aria-label={t('aiCase.resolutionHeading')}
      className="space-y-3 rounded-lg border border-slate-200 bg-white p-4 shadow-2xs"
    >
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-100 pb-2">
        <h3 className="text-sm font-semibold text-slate-900">{t('aiCase.resolutionHeading')}</h3>
        <div className="flex flex-wrap items-center gap-1.5">
          <span className="rounded-full border border-amber-200 bg-amber-50 px-2 py-0.5 text-[11px] font-medium text-amber-900">
            Non-binding deterministic check
          </span>
          {verification.evidence_comparison_status && (
            <span
              className={`rounded-full border px-2 py-0.5 text-[11px] font-medium ${evidenceStatusBadgeClass(verification.evidence_comparison_status)}`}
            >
              Evidence: {verification.evidence_comparison_status}
            </span>
          )}
          <span className="rounded-full bg-slate-100 px-2.5 py-0.5 text-xs font-medium text-slate-700">
            {verification.recommends_reopen_or_dispute
              ? 'Checklist outcome: Review recommended'
              : 'Checklist outcome: Text terms match'}
          </span>
        </div>
      </div>

      <p className="text-xs text-slate-700">{verification.citizen_explanation}</p>

      {verification.addressed_points.length > 0 && (
        <ul className="list-disc space-y-0.5 pl-5 text-xs text-emerald-800">
          {verification.addressed_points.map((pt) => (
            <li key={pt}>{pt}</li>
          ))}
        </ul>
      )}

      {verification.unresolved_points.length > 0 && (
        <div
          role="note"
          className="rounded-md border border-amber-200 bg-amber-50 p-3 text-xs text-amber-900"
        >
          <div className="font-semibold">{t('aiCase.unresolvedPointsHeading')}</div>
          <ul className="mt-1 list-disc pl-5">
            {verification.unresolved_points.map((pt) => (
              <li key={pt}>{pt}</li>
            ))}
          </ul>
        </div>
      )}
    </section>
  )
}
