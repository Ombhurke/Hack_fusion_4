import React, { useState } from 'react'
import { KeyRound, ShieldCheck } from 'lucide-react'
import { Button, InlineNotice, Input, StatusBadge } from '../../components/ui'
import { useLocale } from '../../i18n/localeContextState'
import type { AccessCheckResponse, RolePermissionMatrixResponse, UserTier } from './types'

interface AccessHierarchyMatrixProps {
  matrix: RolePermissionMatrixResponse | null
  loading?: boolean
  unavailable?: boolean
  isPlatformAdminSession?: boolean
  onClose?: () => void
}

export const AccessHierarchyMatrix: React.FC<AccessHierarchyMatrixProps> = ({
  matrix,
  loading = false,
  unavailable = false,
  isPlatformAdminSession = false,
  onClose,
}) => {
  const { t } = useLocale()
  const [activeTier, setActiveTier] = useState<UserTier | null>(null)
  const [testPerm, setTestPerm] = useState('grievance:view_dept')
  const [checkResult, setCheckResult] = useState<AccessCheckResponse | null>(null)
  const [checkError, setCheckError] = useState<string | null>(null)
  const [isChecking, setIsChecking] = useState(false)

  const handleRunCheck = async () => {
    if (!testPerm.trim()) return
    setIsChecking(true)
    setCheckError(null)
    try {
      const { checkAccessPermission } = await import('./api')
      const res = await checkAccessPermission({ permission_code: testPerm.trim() })
      setCheckResult(res)
    } catch (err) {
      setCheckResult(null)
      setCheckError(err instanceof Error ? err.message : 'Unable to evaluate effective access.')
    } finally {
      setIsChecking(false)
    }
  }

  if (!matrix) {
    return (
      <div className="rounded-[var(--ls-radius-panel)] border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-4 text-sm text-[var(--ls-muted)]">
        {loading
          ? 'Loading permission hierarchy…'
          : unavailable
            ? 'Permission hierarchy is currently unavailable.'
            : t('access.noMatrix')}
      </div>
    )
  }

  const selectedTier = activeTier
    ? (matrix.tiers.find((tier) => tier.role === activeTier) ?? null)
    : null

  return (
    <div
      data-testid="access-hierarchy-matrix"
      className="w-full space-y-5 rounded-[var(--ls-radius-panel)] border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-5"
    >
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--ls-divider)] pb-3">
        <div>
          <h2 className="inline-flex items-center gap-1.5 text-base font-semibold text-[var(--ls-heading)]">
            <KeyRound className="h-4 w-4 shrink-0 text-[var(--ls-muted)]" strokeWidth={1.75} aria-hidden="true" />
            {t('access.matrixTitle')}
          </h2>
          <p className="text-xs text-[var(--ls-muted)]">
            {t('access.matrixSubtitle')} Read-only reference hierarchy — does not reflect or edit your active staff role.
          </p>
        </div>
        <div className="flex items-center gap-2">
          {isPlatformAdminSession && (
            <StatusBadge label="Platform Scope: Active Admin" tone="info" />
          )}
          {onClose && (
            <Button variant="ghost" size="sm" onClick={onClose}>
              {t('common.close')}
            </Button>
          )}
        </div>
      </div>

      {/* Tier selector cards (read-only reference hierarchy — not caller role) */}
      <div className="grid grid-cols-2 gap-2.5 sm:grid-cols-4">
        {matrix.tiers.map((tier) => (
          <button
            key={tier.role}
            type="button"
            aria-pressed={activeTier === tier.role}
            onClick={() => setActiveTier((prev) => (prev === tier.role ? null : tier.role))}
            className={`rounded-[var(--ls-radius-panel)] border p-3 text-left text-xs transition-colors ${
              activeTier === tier.role
                ? 'border-[var(--ls-border-strong)] bg-[var(--ls-selected)] text-[var(--ls-heading)] font-semibold'
                : 'border-[var(--ls-divider)] bg-[var(--ls-surface-subtle)] text-[var(--ls-ink-secondary)] hover:bg-[var(--ls-hover)]'
            }`}
          >
            <div className="font-mono text-[10px] text-[var(--ls-muted)]">
              Reference tier {tier.tier_level}
            </div>
            <div className="mt-0.5 capitalize text-[var(--ls-ink)]">{tier.display_title}</div>
            <div className="mt-0.5 text-[11px] font-normal text-[var(--ls-muted)]">
              {tier.permissions.length} {t('access.permissionsCountLabel')}
            </div>
          </button>
        ))}
      </div>

      {/* Selected Reference Tier Permissions */}
      {selectedTier ? (
        <div className="space-y-2">
          <h3 className="inline-flex items-center gap-1.5 text-xs font-semibold text-[var(--ls-heading)]">
            <ShieldCheck className="h-3.5 w-3.5 shrink-0 text-[var(--ls-muted)]" strokeWidth={1.75} aria-hidden="true" />
            {t('access.grantedPermissionsTitle')} ({selectedTier.display_title} · reference only)
          </h3>
          <div className="grid grid-cols-1 gap-2 sm:grid-cols-2 lg:grid-cols-3">
            {selectedTier.permissions.map((p) => (
              <div
                key={p.permission_code}
                className="space-y-1 rounded-[var(--ls-radius-control)] border border-[var(--ls-divider)] bg-[var(--ls-surface-subtle)] p-2.5"
              >
                <div className="flex items-center justify-between gap-2">
                  <code className="font-mono text-[11px] font-semibold text-[var(--ls-ink)]">
                    {p.permission_code}
                  </code>
                  <StatusBadge label={p.category} tone="neutral" />
                </div>
                <p className="text-[11px] text-[var(--ls-muted)]">{p.description}</p>
              </div>
            ))}
          </div>
        </div>
      ) : (
        <p className="rounded-[var(--ls-radius-control)] border border-[var(--ls-divider)] bg-[var(--ls-surface-subtle)] px-3 py-2 text-xs text-[var(--ls-muted)]">
          Select a reference tier above to inspect its documented permissions. Selection is for reference only and does not represent your assigned session role.
        </p>
      )}

      {/* Live Access Evaluator (Caller Effective Access Check) */}
      <div className="space-y-2.5 border-t border-[var(--ls-divider)] pt-4">
        <div>
          <h3 className="text-xs font-semibold text-[var(--ls-ink)]">
            {t('access.evaluatorTitle')}
          </h3>
          <p className="text-[11px] text-[var(--ls-muted)]">
            Evaluates effective staff-assignment permissions held by your current signed-in session without mutating roles. Manage user staff scopes under People.
          </p>
        </div>

        <div className="flex flex-wrap gap-2">
          <Input
            type="text"
            aria-label="Permission Code"
            value={testPerm}
            onChange={(e) => setTestPerm(e.target.value)}
            placeholder="e.g. grievance:view_dept"
            className="min-w-[220px] flex-1 font-mono text-xs"
          />
          <Button
            variant="primary"
            size="sm"
            disabled={isChecking}
            onClick={() => void handleRunCheck()}
          >
            {isChecking ? 'Checking…' : t('access.checkButton')}
          </Button>
        </div>

        {checkError && <InlineNotice tone="danger" description={checkError} />}

        {checkResult && (
          <div
            className={`flex flex-wrap items-center justify-between gap-2 rounded-[var(--ls-radius-control)] border px-3 py-2 text-xs ${
              checkResult.is_allowed
                ? 'border-[var(--ls-state-success-border)] bg-[var(--ls-state-success-bg)] text-[var(--ls-state-success-fg)]'
                : 'border-[var(--ls-state-danger-border)] bg-[var(--ls-state-danger-bg)] text-[var(--ls-state-danger-fg)]'
            }`}
          >
            <span>
              {checkResult.is_allowed ? 'ALLOWED' : 'DENIED'} — {checkResult.reason}
            </span>
            <div className="flex flex-wrap items-center gap-1.5">
              {checkResult.is_platform_admin && (
                <StatusBadge label="Platform Admin" tone="info" />
              )}
              <StatusBadge
                label={`Case tier: ${checkResult.effective_role}`}
                tone="neutral"
              />
            </div>
          </div>
        )}
      </div>
    </div>
  )
}
