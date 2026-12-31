import React from 'react'
import { Activity, LogOut, ShieldCheck, UserRound } from 'lucide-react'
import { WorkspaceShell } from '../../components/WorkspaceShell'
import { Button, InlineNotice, StatusBadge } from '../../components/ui'
import { navigateSpa } from '../ai-support/tourEngine'
import { WhatsAppChannelStatusPanel } from '../agent-operations/WhatsAppChannelStatusPanel'
import { AdminAuthStateView } from './AdminAuthGate'
import { getAdminNavItems } from './adminNav'
import { useAdminSessionGate } from './useAdminSessionGate'

export const AdminSettingsPage: React.FC = () => {
  const auth = useAdminSessionGate()

  if (auth.status !== 'authorized') {
    return <AdminAuthStateView auth={auth} />
  }

  return (
    <WorkspaceShell
      workspaceLabel="LokSuno Administration"
      navAriaLabel="Administration navigation"
      navItems={getAdminNavItems('/admin/settings')}
      title="Administrator Settings"
      subtitle="Platform session scope and sign-out controls."
      userLabel={auth.email}
      onSignOut={() => void auth.signOutToLogin()}
      showEmergencyCall={false}
    >
      <div className="space-y-4">
        <section className="rounded-[var(--ls-radius-panel)] border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-5 space-y-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <h2 className="inline-flex items-center gap-1.5 text-sm font-semibold text-[var(--ls-ink)]">
                <ShieldCheck className="h-4 w-4 shrink-0 text-[var(--ls-muted)]" strokeWidth={1.75} aria-hidden="true" />
                Active Session Scope
              </h2>
              <p className="mt-0.5 inline-flex items-center gap-1.5 text-xs text-[var(--ls-muted)]">
                <UserRound className="h-3.5 w-3.5 shrink-0" strokeWidth={1.75} aria-hidden="true" />
                {auth.email || auth.userId}
              </p>
            </div>
            <StatusBadge label="Platform Administrator" tone="info" />
          </div>

          <InlineNotice
            tone="info"
            description="Platform administrator access covers People, Departments, AI Employees, Operations, and Governance. Individual grievance case workflows require a separate active departmental staff assignment."
          />

          <div className="flex flex-wrap gap-2 pt-2">
            <Button
              variant="secondary"
              size="sm"
              leadingIcon={<Activity className="h-3.5 w-3.5" strokeWidth={1.75} />}
              onClick={() => navigateSpa('/admin/operations')}
            >
              Go to Operations
            </Button>
            <Button
              variant="danger"
              size="sm"
              leadingIcon={<LogOut className="h-3.5 w-3.5" strokeWidth={1.75} />}
              onClick={() => void auth.signOutToLogin()}
            >
              Sign out
            </Button>
          </div>
        </section>

        <WhatsAppChannelStatusPanel />
      </div>
    </WorkspaceShell>
  )
}

