import React from 'react'
import { AccessibilityProvider } from '../../accessibility/AccessibilityContext'
import { TemporalGeoViewPanel } from '../../components/TemporalGeoViewPanel'
import { WorkspaceShell } from '../../components/WorkspaceShell'
import { LocaleProvider } from '../../i18n/LocaleContext'
import { signOutAndRedirectToLogin } from '../../services/authService'
import { getOfficerNavItems } from './officerNav'

export const OfficerMapPage: React.FC = () => (
  <AccessibilityProvider>
    <LocaleProvider>
      <WorkspaceShell
        workspaceLabel="OFFICER WORKSPACE"
        breadcrumb="LOKSUNO / OFFICER"
        title="Officer Map Operations"
        subtitle="Inspect authorised temporal and geographic grievance distribution. Unavailable boundaries are never fabricated."
        navItems={getOfficerNavItems('/officer/map')}
        onSignOut={() => void signOutAndRedirectToLogin()}
        helpHref="/help"
      >
        <div className="rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface)] p-4">
          <TemporalGeoViewPanel />
        </div>
      </WorkspaceShell>
    </LocaleProvider>
  </AccessibilityProvider>
)
