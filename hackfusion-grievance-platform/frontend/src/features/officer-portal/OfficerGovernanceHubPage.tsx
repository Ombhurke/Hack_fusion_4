import React, { useEffect, useState } from 'react'
import { AccessibilityProvider } from '../../accessibility/AccessibilityContext'
import { WorkspaceShell } from '../../components/WorkspaceShell'
import { LocaleProvider } from '../../i18n/LocaleContext'
import { AccessHierarchyMatrix } from '../access-hierarchy/AccessHierarchyMatrix'
import { fetchPermissionMatrix } from '../access-hierarchy/api'
import type { RolePermissionMatrixResponse } from '../access-hierarchy/types'
import { NotificationOutboxMonitor } from '../notifications/NotificationOutboxMonitor'
import { fetchOutboxList } from '../notifications/api'
import type { OutboxListResponse } from '../notifications/types'
import { OfficerDashboardShell } from '../officer-dashboard/OfficerDashboardShell'
import { Open311AdapterSandbox } from '../open311'
import { RetentionPolicyDashboard } from '../retention-policies/RetentionPolicyDashboard'
import { fetchRetentionPolicies } from '../retention-policies/api'
import type { RetentionPoliciesListResponse } from '../retention-policies/types'
import { getOfficerNavItems } from './officerNav'

type HubTab = 'overview' | 'access_p6' | 'retention_p8' | 'outbox_i3' | 'open311_i1'

const OfficerGovernanceHubContent: React.FC = () => {
  const navItems = getOfficerNavItems('/officer/governance')
  const [activeTab, setActiveTab] = useState<HubTab>('overview')

  const [matrix, setMatrix] = useState<RolePermissionMatrixResponse | null>(null)
  const [retention, setRetention] = useState<RetentionPoliciesListResponse | null>(null)
  const [outbox, setOutbox] = useState<OutboxListResponse | null>(null)

  useEffect(() => {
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
  }, [activeTab, matrix, outbox, retention])

  return (
    <WorkspaceShell
      workspaceLabel="OFFICER & GOVERNANCE WORKSPACE"
      breadcrumb="LOKSUNO / OFFICER / GOVERNANCE & INTEGRATIONS"
      title="Governance, Privacy & Integrations Hub"
      subtitle="Unified access to My Officer Scope (O1), RBAC Matrix (P6), Retention & Legal Holds (P8), Email Outbox (I3), and Open311 GeoReport v2 (I1)."
      navItems={navItems}
      showEmergencyCall={false}
    >
      <div className="space-y-5">
        <div className="flex flex-wrap gap-1.5 border-b border-[var(--ls-border)] pb-2" role="tablist">
          {(
            [
              ['overview', 'My Assigned Scope (O1)'],
              ['access_p6', 'RBAC Access Matrix (P6)'],
              ['retention_p8', 'Retention & Legal Holds (P8)'],
              ['outbox_i3', 'Email Outbox Monitor (I3)'],
              ['open311_i1', 'Open311 GeoReport v2 (I1)'],
            ] as Array<[HubTab, string]>
          ).map(([key, label]) => (
            <button
              key={key}
              type="button"
              role="tab"
              aria-selected={activeTab === key}
              onClick={() => setActiveTab(key)}
              className={`rounded-md px-3 py-1.5 text-xs font-semibold transition-colors ${
                activeTab === key
                  ? 'bg-[var(--ls-brand-800)] text-white'
                  : 'border border-[var(--ls-border)] bg-white text-[var(--ls-ink)] hover:bg-[var(--ls-surface-paper)]'
              }`}
            >
              {label}
            </button>
          ))}
        </div>

        {activeTab === 'overview' && <OfficerDashboardShell />}
        {activeTab === 'access_p6' && <AccessHierarchyMatrix matrix={matrix} />}
        {activeTab === 'retention_p8' && <RetentionPolicyDashboard initialData={retention} />}
        {activeTab === 'outbox_i3' && <NotificationOutboxMonitor initialOutbox={outbox} />}
        {activeTab === 'open311_i1' && <Open311AdapterSandbox />}
      </div>
    </WorkspaceShell>
  )
}

export const OfficerGovernanceHubPage: React.FC = () => {
  return (
    <AccessibilityProvider>
      <LocaleProvider>
        <OfficerGovernanceHubContent />
      </LocaleProvider>
    </AccessibilityProvider>
  )
}
