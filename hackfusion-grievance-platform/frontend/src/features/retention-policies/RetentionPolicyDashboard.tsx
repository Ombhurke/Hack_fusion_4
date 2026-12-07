import React, { useState } from 'react'
import { useLocale } from '../../i18n/localeContextState'
import type {
  DataCategory,
  RetentionExecutionResponse,
  RetentionPoliciesListResponse,
  RetentionSimulationResponse,
} from './types'

interface RetentionPolicyDashboardProps {
  initialData: RetentionPoliciesListResponse | null
  onClose?: () => void
}

export const RetentionPolicyDashboard: React.FC<RetentionPolicyDashboardProps> = ({
  initialData,
  onClose,
}) => {
  const { t } = useLocale()
  const [selectedCategory, setSelectedCategory] = useState<DataCategory>('EVIDENCE_ATTACHMENTS')
  const [simulationResult, setSimulationResult] = useState<RetentionSimulationResponse | null>(null)
  const [executionResult, setExecutionResult] = useState<RetentionExecutionResponse | null>(null)
  const [actionError, setActionError] = useState<string | null>(null)
  const [isLoading, setIsLoading] = useState(false)

  const handleSimulate = async () => {
    setIsLoading(true)
    setExecutionResult(null)
    setActionError(null)
    try {
      const { simulateRetentionRun } = await import('./api')
      const res = await simulateRetentionRun({ data_category: selectedCategory })
      setSimulationResult(res)
    } catch (err) {
      setSimulationResult(null)
      setActionError(
        err instanceof Error ? err.message : 'Unable to run retention simulation against backend.',
      )
    } finally {
      setIsLoading(false)
    }
  }

  const handleExecute = async () => {
    setIsLoading(true)
    setActionError(null)
    try {
      const { executeRetentionRun } = await import('./api')
      const res = await executeRetentionRun({ data_category: selectedCategory })
      setExecutionResult(res)
    } catch (err) {
      setExecutionResult(null)
      setActionError(
        err instanceof Error ? err.message : 'Retention execution failed or is unsupported for this category.',
      )
    } finally {
      setIsLoading(false)
    }
  }

  if (!initialData) {
    return (
      <div className="p-4 bg-gray-50 dark:bg-gray-800 rounded-lg text-sm text-gray-500">
        {t('retention.noData')}
      </div>
    )
  }

  return (
    <div
      data-testid="retention-policy-dashboard"
      className="bg-white dark:bg-gray-900 border border-gray-200 dark:border-gray-800 rounded-lg p-5 shadow-sm space-y-5 max-w-3xl"
    >
      <div className="flex items-center justify-between border-b pb-3 border-gray-100 dark:border-gray-800">
        <div>
          <h3 className="font-semibold text-gray-900 dark:text-gray-100">
            {t('retention.dashboardTitle')}
          </h3>
          <p className="text-xs text-gray-500">{t('retention.dashboardSubtitle')}</p>
        </div>
        {onClose && (
          <button
            type="button"
            onClick={onClose}
            className="text-xs px-2.5 py-1 text-gray-500 hover:text-gray-700 dark:text-gray-400"
          >
            {t('common.close')}
          </button>
        )}
      </div>

      {/* Summary KPI Cards */}
      {actionError && (
        <div
          role="alert"
          className="rounded-md border border-red-200 bg-red-50 px-3 py-2 text-xs text-red-800 dark:border-red-900 dark:bg-red-950/40 dark:text-red-200"
        >
          {actionError}
        </div>
      )}
      <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
        <div className="p-3 bg-[var(--ls-brand-100)] dark:bg-blue-950 rounded-lg border border-blue-100 dark:border-blue-900">
          <div className="text-[10px] text-[var(--ls-brand-800)] dark:text-blue-400 font-semibold uppercase">
            {t('retention.activePoliciesTitle')}
          </div>
          <div className="text-xl font-bold text-[var(--ls-brand-900)] dark:text-blue-100">
            {initialData.policies.length}
          </div>
        </div>
        <div className="p-3 bg-purple-50 dark:bg-purple-950 rounded-lg border border-purple-100 dark:border-purple-900">
          <div className="text-[10px] text-purple-600 dark:text-purple-400 font-semibold uppercase">
            {t('retention.activeHoldsTitle')}
          </div>
          <div className="text-xl font-bold text-purple-900 dark:text-purple-100">
            {initialData.active_holds_count}
          </div>
        </div>
        <div className="p-3 bg-amber-50 dark:bg-amber-950 rounded-lg border border-amber-100 dark:border-amber-900">
          <div className="text-[10px] text-amber-600 dark:text-amber-400 font-semibold uppercase">
            {t('retention.dpdpComplianceTitle')}
          </div>
          <div className="text-sm font-bold text-amber-900 dark:text-amber-100 mt-1">
            Section 8(7)
          </div>
        </div>
        <div className="p-3 bg-emerald-50 dark:bg-emerald-950 rounded-lg border border-emerald-100 dark:border-emerald-900">
          <div className="text-[10px] text-emerald-600 dark:text-emerald-400 font-semibold uppercase">
            {t('retention.auditPreserveTitle')}
          </div>
          <div className="text-sm font-bold text-emerald-900 dark:text-emerald-100 mt-1">
            10 Years
          </div>
        </div>
      </div>

      {/* Statutory Schedules Table */}
      <div className="space-y-2">
        <h4 className="text-xs font-semibold text-gray-800 dark:text-gray-200">
          {t('retention.schedulesTitle')}
        </h4>
        <div className="overflow-x-auto">
          <table className="w-full text-left text-xs border border-gray-100 dark:border-gray-800 rounded-lg overflow-hidden">
            <thead className="bg-gray-50 dark:bg-gray-800 text-gray-500 font-medium">
              <tr>
                <th className="p-2.5">Category</th>
                <th className="p-2.5">Retention</th>
                <th className="p-2.5">Action on Expiry</th>
                <th className="p-2.5">Legal Basis</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-gray-100 dark:divide-gray-800">
              {initialData.policies.map((p) => (
                <tr key={p.data_category} className="hover:bg-gray-50/50 dark:hover:bg-gray-800/50">
                  <td className="p-2.5 font-mono text-[11px] font-semibold text-gray-800 dark:text-gray-200">
                    {p.data_category}
                  </td>
                  <td className="p-2.5 text-gray-600 dark:text-gray-400">
                    {p.retention_years_approx} yrs ({p.retention_days} d)
                  </td>
                  <td className="p-2.5">
                    <span className="px-2 py-0.5 rounded text-[10px] font-medium bg-gray-100 dark:bg-gray-800 text-gray-700 dark:text-gray-300">
                      {p.action_on_expiry}
                    </span>
                  </td>
                  <td className="p-2.5 text-gray-500 text-[11px]">{p.legal_basis}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>

      {/* Simulation / Execution Action Panel */}
      <div className="pt-3 border-t border-gray-100 dark:border-gray-800 space-y-3">
        <h4 className="text-xs font-semibold text-gray-800 dark:text-gray-200">
          {t('retention.runSimulationTitle')}
        </h4>
        <div className="flex flex-wrap items-center gap-3">
          <select
            value={selectedCategory}
            onChange={(e) => setSelectedCategory(e.target.value as DataCategory)}
            className="text-xs p-2 border border-gray-200 dark:border-gray-700 rounded-lg bg-gray-50 dark:bg-gray-800 text-gray-800 dark:text-gray-200 font-mono"
          >
            <option value="EVIDENCE_ATTACHMENTS">EVIDENCE_ATTACHMENTS</option>
            <option value="GRIEVANCE_CASE_DATA" disabled>
              GRIEVANCE_CASE_DATA (Manual review only)
            </option>
            <option value="CITIZEN_PII_PRIVATE_DETAILS" disabled>
              CITIZEN_PII_PRIVATE_DETAILS (Manual review only)
            </option>
          </select>

          <button
            type="button"
            disabled={isLoading}
            onClick={handleSimulate}
            className="px-3.5 py-1.5 bg-gray-100 hover:bg-gray-200 dark:bg-gray-800 dark:hover:bg-gray-700 text-gray-800 dark:text-gray-200 rounded-lg text-xs font-medium disabled:opacity-50"
          >
            {t('retention.simulateButton')}
          </button>

          <button
            type="button"
            disabled={isLoading}
            onClick={handleExecute}
            className="px-3.5 py-1.5 bg-red-600 hover:bg-red-700 text-white rounded-lg text-xs font-medium disabled:opacity-50"
          >
            {t('retention.executeButton')}
          </button>
        </div>

        {/* Dry-run simulation preview card */}
        {simulationResult && (
          <div className="p-3 bg-gray-50 dark:bg-gray-950 rounded-lg border border-gray-200 dark:border-gray-800 text-xs space-y-1">
            <div className="font-semibold text-gray-800 dark:text-gray-200">
              Simulation Preview: {simulationResult.data_category}
            </div>
            <div className="grid grid-cols-3 gap-2 text-center pt-2">
              <div className="p-2 bg-white dark:bg-gray-900 rounded border border-gray-100 dark:border-gray-800">
                <div className="text-[10px] text-gray-400">Total Evaluated</div>
                <div className="text-sm font-bold text-gray-700 dark:text-gray-200">
                  {simulationResult.items_evaluated}
                </div>
              </div>
              <div className="p-2 bg-amber-50 dark:bg-amber-950 rounded border border-amber-200 dark:border-amber-900">
                <div className="text-[10px] text-amber-600">Eligible to Purge</div>
                <div className="text-sm font-bold text-amber-700 dark:text-amber-300">
                  {simulationResult.items_eligible_for_archival}
                </div>
              </div>
              <div className="p-2 bg-purple-50 dark:bg-purple-950 rounded border border-purple-200 dark:border-purple-900">
                <div className="text-[10px] text-purple-600">Held by Legal Hold</div>
                <div className="text-sm font-bold text-purple-700 dark:text-purple-300">
                  {simulationResult.items_protected_by_hold}
                </div>
              </div>
            </div>
          </div>
        )}

        {/* Execution outcome */}
        {executionResult && (
          <div className="p-3 bg-emerald-50 dark:bg-emerald-950 rounded-lg border border-emerald-200 dark:border-emerald-800 text-xs text-[var(--ls-brand-800)] dark:text-emerald-200 space-y-1">
            <div className="font-bold">✓ Archival Run Completed</div>
            <div>
              {executionResult.items_archived} items archived • {executionResult.items_held} items protected under legal hold.
            </div>
          </div>
        )}
      </div>
    </div>
  )
}
