import React, { useEffect, useState } from 'react'
import { InlineNotice } from '../../components/ui'
import { WorkspaceShell } from '../../components/WorkspaceShell'
import { verifyAdminMe } from '../../services/adminApi'
import { signOutCitizenSession } from '../../services/authService'
import { LokSunoApiError } from '../../services/loksunoApi'
import { navigateSpa } from '../ai-support/tourEngine'
import { AccessHierarchyMatrix } from '../access-hierarchy/AccessHierarchyMatrix'
import { fetchPermissionMatrix } from '../access-hierarchy/api'
import type { RolePermissionMatrixResponse } from '../access-hierarchy/types'
import { OperationsControlPanel } from '../department-ai/components/OperationsControlPanel'
import { NotificationOutboxMonitor } from '../notifications/NotificationOutboxMonitor'
import { fetchOutboxList } from '../notifications/api'
import type { OutboxListResponse } from '../notifications/types'
import { Open311AdapterSandbox } from '../open311'
import { RetentionPolicyDashboard } from '../retention-policies/RetentionPolicyDashboard'
import { fetchRetentionPolicies } from '../retention-policies/api'
import type { RetentionPoliciesListResponse } from '../retention-policies/types'
import { getAdminNavItems } from './adminNav'

type AdminOpsTab = 'ops_control' | 'access_p6' | 'retention_p8' | 'outbox_i3' | 'open311_i1'

const OPS_TABS: Array<[AdminOpsTab, string]> = [
  ['ops_control', 'AI Jobs & Department Splits'],
  ['access_p6', 'RBAC Access Matrix'],
  ['retention_p8', 'Retention & Legal Holds'],
  ['outbox_i3', 'Email Outbox Monitor'],
  ['open311_i1', 'Open311 GeoReport Adapter'],
]

export interface AdminOperationsPageProps {
  initialTab?: AdminOpsTab
  activeNavPath?: string
}

export const AdminOperationsPage: React.FC<AdminOperationsPageProps> = ({
  initialTab = 'ops_control',
  activeNavPath = '/admin/operations',
}) => {
  const [adminEmail, setAdminEmail] = useState<string | null>(null)
  const [authChecking, setAuthChecking] = useState(true)
  const [accessDenied, setAccessDenied] = useState<string | null>(null)
  const [authServiceError, setAuthServiceError] = useState<string | null>(null)
  const [retryNonce, setRetryNonce] = useState(0)
  const [activeTab, setActiveTab] = useState<AdminOpsTab>(initialTab)
  const [caseRedirectNotice, setCaseRedirectNotice] = useState<string | null>(null)

  const [matrix, setMatrix] = useState<RolePermissionMatrixResponse | null>(null)
  const [retention, setRetention] = useState<RetentionPoliciesListResponse | null>(null)
  const [outbox, setOutbox] = useState<OutboxListResponse | null>(null)

  useEffect(() => {
    let active = true
    void verifyAdminMe()
      .then((me) => {
        if (!active) return
        setAdminEmail(me.email)
        setAuthChecking(false)
      })
      .catch((err) => {
        if (!active) return
        if (err instanceof LokSunoApiError && (err.status === 401 || err.status === 403)) {
          setAccessDenied(err.message)
        } else {
          setAuthServiceError(
            err instanceof Error
              ? err.message
              : 'Unable to verify administrator session right now.',
          )
        }
        setAuthChecking(false)
      })
    return () => {
      active = false
    }
  }, [retryNonce])

  useEffect(() => {
    if (authChecking || accessDenied) return
    let active = true
    if (activeTab === 'access_p6' && !matrix) {
      void fetchPermissionMatrix()
        .then((res) => active && setMatrix(res))
        .catch(() => undefined)
    } else if (activeTab === 'retention_p8' && !retention) {
      void fetchRetentionPolicies()
        .then((res) => active && setRetention(res))
        .catch(() => undefined)
    } else if (activeTab === 'outbox_i3' && !outbox) {
      void fetchOutboxList()
        .then((res) => active && setOutbox(res))
        .catch(() => undefined)
    }
    return () => {
      active = false
    }
  }, [activeTab, authChecking, accessDenied, matrix, outbox, retention])

  const handleSignOut = async () => {
    await signOutCitizenSession()
    navigateSpa('/admin/login')
  }

  if (authChecking) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-[var(--ls-canvas)] text-sm text-[var(--ls-muted)]">
        Verifying platform administrator session...
      </div>
    )
  }

  if (authServiceError) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-[var(--ls-canvas)] p-6">
        <div role="alert" className="w-full max-w-md space-y-4 rounded-lg border border-amber-300 bg-[var(--ls-surface)] p-6 text-center">
          <h1 className="ls-serif text-xl font-bold text-[var(--ls-ink)]">
            Unable to Verify Administrator Session
          </h1>
          <p className="text-sm text-[var(--ls-muted)]">{authServiceError}</p>
          <div className="flex justify-center gap-3">
            <button
              type="button"
              onClick={() => {
                setAuthChecking(true)
                setAccessDenied(null)
                setAuthServiceError(null)
                setRetryNonce((prev) => prev + 1)
              }}
              className="rounded-md bg-[var(--ls-brand-800)] px-4 py-2 text-sm font-medium text-white"
            >
              Retry
            </button>
          </div>
        </div>
      </div>
    )
  }

  if (accessDenied) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-[var(--ls-canvas)] p-6">
        <div className="max-w-md w-full rounded-lg border border-rose-300 bg-[var(--ls-surface)] p-6 text-center space-y-4">
          <h1 className="ls-serif text-xl font-bold text-[var(--ls-brand-800)]">Access Denied</h1>
          <p className="text-sm text-[var(--ls-muted)]">{accessDenied}</p>
          <a
            href="/admin/login"
            className="inline-block rounded-md bg-[var(--ls-brand-800)] px-4 py-2 text-sm font-medium text-white"
          >
            Go to Admin Login
          </a>
        </div>
      </div>
    )
  }

  return (
    <WorkspaceShell
      workspaceLabel="ADMIN WORKSPACE"
      breadcrumb="LOKSUNO / ADMINISTRATOR / COMPLIANCE & OPS"
      title="Compliance & System Operations"
      subtitle="Platform-level RBAC matrix, data retention schedules, notification outbox, job queue controls, and Open311 interoperability."
      navItems={getAdminNavItems(activeNavPath)}
      userLabel={adminEmail}
      showLanguageAndA11y={true}
      onSignOut={() => void handleSignOut()}
      signOutLabel="Sign Out"
      helpHref="/help"
    >
      <div className="space-y-5">
        {caseRedirectNotice ? (
          <InlineNotice
            tone="warning"
            title="Departmental assignment required for case workspace"
            description={caseRedirectNotice}
            onDismiss={() => setCaseRedirectNotice(null)}
          />
        ) : null}
        <div
          className="flex flex-wrap gap-2 border-b border-[var(--ls-border)] pb-3"
          role="tablist"
          aria-label="Compliance and System Operations sections"
        >
          {OPS_TABS.map(([key, label]) => (
            <button
              key={key}
              type="button"
              role="tab"
              aria-selected={activeTab === key}
              onClick={() => setActiveTab(key)}
              className={`rounded-md px-3 py-1.5 text-xs font-medium transition-colors ${
                activeTab === key
                  ? 'bg-[#14213d] text-white'
                  : 'border border-[var(--ls-border)] bg-white text-[var(--ls-ink)] hover:bg-[var(--ls-surface-paper)]'
              }`}
            >
              {label}
            </button>
          ))}
        </div>

        {activeTab === 'ops_control' && (
          <OperationsControlPanel
            scope="platform_admin"
            onOpenGrievance={(ref) =>
              setCaseRedirectNotice(
                `Operational reference ${ref}: Grievance case detail is restricted to assigned municipal officers and supervisors.`,
              )
            }
          />
        )}
        {activeTab === 'access_p6' && <AccessHierarchyMatrix matrix={matrix} />}
        {activeTab === 'retention_p8' && <RetentionPolicyDashboard initialData={retention} />}
        {activeTab === 'outbox_i3' && <NotificationOutboxMonitor initialOutbox={outbox} />}
        {activeTab === 'open311_i1' && <Open311AdapterSandbox />}
      </div>
    </WorkspaceShell>
  )
}

