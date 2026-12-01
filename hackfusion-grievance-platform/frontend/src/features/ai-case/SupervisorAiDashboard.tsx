import React from 'react'
import { useLocale } from '../../i18n/localeContextState'
import type { ProblemMapState, SupervisorOperationsDashboard } from './contracts'

interface SupervisorAiDashboardProps {
  dashboard: SupervisorOperationsDashboard | null
}

const STATE_STYLES: Record<ProblemMapState, string> = {
  green: 'bg-emerald-100 text-emerald-900 border-emerald-200',
  blue: 'bg-blue-100 text-blue-900 border-blue-200',
  amber: 'bg-amber-100 text-amber-900 border-amber-200',
  red: 'bg-red-100 text-red-900 border-red-200',
  grey: 'bg-slate-100 text-slate-700 border-slate-200',
}

export const SupervisorAiDashboard: React.FC<SupervisorAiDashboardProps> = ({ dashboard }) => {
  const { t } = useLocale()
  if (!dashboard) return null

  const m = dashboard.case_ai_metrics

  return (
    <div className="space-y-5 rounded-xl border border-slate-200 bg-white p-6 shadow-xs">
      <div className="border-b border-slate-100 pb-3">
        <h2 className="text-lg font-bold text-slate-900">{t('aiCase.supervisorDashboardTitle')}</h2>
        <p className="mt-1 text-xs text-slate-500">{dashboard.combined_a_b_notice}</p>
      </div>

      <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
        <div className="rounded-lg border border-slate-200 bg-slate-50 p-3">
          <div className="text-[11px] text-slate-500">{t('aiCase.metricPreparedDrafts')}</div>
          <div className="text-lg font-bold text-slate-900">{m.ai_prepared_drafts}</div>
        </div>
        <div className="rounded-lg border border-slate-200 bg-slate-50 p-3">
          <div className="text-[11px] text-slate-500">{t('aiCase.metricSubmittedDrafts')}</div>
          <div className="text-lg font-bold text-emerald-700">{m.explicitly_submitted_drafts}</div>
        </div>
        <div className="rounded-lg border border-slate-200 bg-slate-50 p-3">
          <div className="text-[11px] text-slate-500">{t('aiCase.metricTriageCount')}</div>
          <div className="text-lg font-bold text-slate-900">{m.triage_recommendations_count}</div>
        </div>
        <div className="rounded-lg border border-slate-200 bg-slate-50 p-3">
          <div className="text-[11px] text-slate-500">{t('aiCase.metricCopilotCount')}</div>
          <div className="text-lg font-bold text-slate-900">{m.copilot_briefs_count}</div>
        </div>
      </div>

      <div>
        <h3 className="mb-2 text-xs font-semibold uppercase tracking-wider text-slate-600">
          {t('aiCase.geoProblemMapHeading')}
        </h3>
        <div className="grid grid-cols-1 gap-2 sm:grid-cols-3">
          {dashboard.geo_cells.map((cell) => (
            <div
              key={cell.zone_code}
              className={`rounded-lg border p-3 text-xs ${STATE_STYLES[cell.map_state]}`}
            >
              <div className="font-semibold">{cell.zone_name}</div>
              <div className="mt-1">
                {cell.suppressed_for_privacy
                  ? t('aiCase.suppressedPrivacyLabel')
                  : `${cell.display_count ?? 0} (${cell.map_state})`}
              </div>
            </div>
          ))}
        </div>
      </div>
    </div>
  )
}
