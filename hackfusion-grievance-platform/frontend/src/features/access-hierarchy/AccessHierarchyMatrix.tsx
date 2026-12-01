import React, { useState } from 'react'
import { useLocale } from '../../i18n/localeContextState'
import type { AccessCheckResponse, RolePermissionMatrixResponse, UserTier } from './types'

interface AccessHierarchyMatrixProps {
  matrix: RolePermissionMatrixResponse | null
  onClose?: () => void
}

export const AccessHierarchyMatrix: React.FC<AccessHierarchyMatrixProps> = ({
  matrix,
  onClose,
}) => {
  const { t } = useLocale()
  const [activeTier, setActiveTier] = useState<UserTier>('officer')
  const [testPerm, setTestPerm] = useState('grievance:view_dept')
  const [checkResult, setCheckResult] = useState<AccessCheckResponse | null>(null)
  const [isChecking, setIsChecking] = useState(false)

  const handleRunCheck = async () => {
    if (!testPerm.trim()) return
    setIsChecking(true)
    try {
      const { checkAccessPermission } = await import('./api')
      const res = await checkAccessPermission({ permission_code: testPerm.trim() })
      setCheckResult(res)
    } catch {
      setCheckResult({
        permission_code: testPerm.trim(),
        is_allowed: false,
        effective_role: 'citizen',
        reason: 'Verification error or offline check',
      })
    } finally {
      setIsChecking(false)
    }
  }

  if (!matrix) {
    return (
      <div className="p-4 bg-gray-50 dark:bg-gray-800 rounded-lg text-sm text-gray-500">
        {t('access.noMatrix')}
      </div>
    )
  }

  const selectedTier = matrix.tiers.find((t) => t.role === activeTier) || matrix.tiers[0]

  return (
    <div
      data-testid="access-hierarchy-matrix"
      className="bg-white dark:bg-gray-900 border border-gray-200 dark:border-gray-800 rounded-lg p-5 shadow-sm space-y-4 max-w-2xl"
    >
      <div className="flex items-center justify-between border-b pb-3 border-gray-100 dark:border-gray-800">
        <div>
          <h3 className="font-semibold text-gray-900 dark:text-gray-100">
            {t('access.matrixTitle')}
          </h3>
          <p className="text-xs text-gray-500">{t('access.matrixSubtitle')}</p>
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

      {/* Tier Tabs */}
      <div className="grid grid-cols-2 sm:grid-cols-4 gap-2 border-b border-gray-100 dark:border-gray-800 pb-3">
        {matrix.tiers.map((tier) => (
          <button
            key={tier.role}
            type="button"
            onClick={() => setActiveTier(tier.role)}
            className={`p-2.5 rounded-lg text-left text-xs transition-colors border ${
              activeTier === tier.role
                ? 'bg-[var(--ls-brand-100)] border-blue-500 text-[var(--ls-brand-800)] dark:bg-blue-950 dark:border-blue-400 dark:text-blue-300 font-semibold'
                : 'bg-gray-50 dark:bg-gray-800 border-transparent text-gray-600 dark:text-gray-300 hover:bg-gray-100'
            }`}
          >
            <div className="text-[10px] text-gray-400 uppercase tracking-wider font-mono">
              Tier {tier.tier_level}
            </div>
            <div className="capitalize">{tier.display_title}</div>
            <div className="text-[10px] text-gray-400 font-normal">
              {tier.permissions.length} {t('access.permissionsCountLabel')}
            </div>
          </button>
        ))}
      </div>

      {/* Active Tier Permissions */}
      <div className="space-y-2">
        <h4 className="text-xs font-semibold text-gray-800 dark:text-gray-200">
          {t('access.grantedPermissionsTitle')} ({selectedTier.display_title})
        </h4>
        <div className="grid grid-cols-1 sm:grid-cols-2 gap-2 max-h-56 overflow-y-auto pr-1">
          {selectedTier.permissions.map((p) => (
            <div
              key={p.permission_code}
              className="p-2.5 rounded-lg border border-gray-100 dark:border-gray-800 bg-gray-50 dark:bg-gray-950 space-y-1"
            >
              <div className="flex items-center justify-between">
                <span className="font-mono text-[11px] font-semibold text-gray-900 dark:text-gray-100">
                  {p.permission_code}
                </span>
                <span className="px-1.5 py-0.5 rounded text-[9px] font-medium bg-gray-200 dark:bg-gray-800 text-gray-600 dark:text-gray-400">
                  {p.category}
                </span>
              </div>
              <p className="text-[11px] text-gray-500">{p.description}</p>
            </div>
          ))}
        </div>
      </div>

      {/* Live Access Evaluator */}
      <div className="pt-3 border-t border-gray-100 dark:border-gray-800 space-y-2">
        <h4 className="text-xs font-semibold text-gray-800 dark:text-gray-200">
          {t('access.evaluatorTitle')}
        </h4>
        <div className="flex gap-2">
          <input
            type="text"
            aria-label="Permission Code"
            value={testPerm}
            onChange={(e) => setTestPerm(e.target.value)}
            placeholder="e.g. grievance:view_dept"
            className="flex-1 text-xs p-2 border border-gray-200 dark:border-gray-700 rounded-lg bg-gray-50 dark:bg-gray-800 text-gray-800 dark:text-gray-200 font-mono"
          />
          <button
            type="button"
            disabled={isChecking}
            onClick={handleRunCheck}
            className="px-3 py-1.5 bg-[var(--ls-brand-800)] hover:bg-[var(--ls-brand-800)] text-white rounded-lg text-xs font-medium disabled:opacity-50"
          >
            {isChecking ? '…' : t('access.checkButton')}
          </button>
        </div>

        {checkResult && (
          <div
            className={`p-2.5 rounded-lg text-xs flex items-center justify-between border ${
              checkResult.is_allowed
                ? 'bg-emerald-50 border-emerald-200 text-[var(--ls-brand-800)] dark:bg-emerald-950 dark:border-emerald-800 dark:text-emerald-200'
                : 'bg-red-50 border-red-200 text-red-800 dark:bg-red-950 dark:border-red-800 dark:text-red-200'
            }`}
          >
            <span>
              {checkResult.is_allowed ? '✓ ALLOWED' : '✗ DENIED'} — {checkResult.reason}
            </span>
            <span className="font-mono uppercase font-bold text-[10px]">
              {checkResult.effective_role}
            </span>
          </div>
        )}
      </div>
    </div>
  )
}
