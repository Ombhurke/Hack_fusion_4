import React from 'react'
import { AccessibilityProvider } from '../../accessibility/AccessibilityContext'
import { WorkspaceShell } from '../../components/WorkspaceShell'
import { LocaleProvider } from '../../i18n/LocaleContext'
import { useLocale } from '../../i18n/localeContextState'
import { signOutCitizenSession } from '../../services/authService'
import { RadiusSearchPanel } from '../location/RadiusSearchPanel'
import { buildStandaloneCitizenNav } from './citizenNav'

const CitizenMapContent: React.FC = () => {
  const { t } = useLocale()
  const { navItems, extraNavItems, userMenuItems } = buildStandaloneCitizenNav('citizen_map')

  return (
    <WorkspaceShell
      workspaceLabel="CITIZEN WORKSPACE"
      breadcrumb="LOKSUNO / CITIZEN"
      title={t('citizenMap.title')}
      subtitle="Explore your own GPS-confirmed grievances and verified spatial layers. Coordinates from other citizens and sensitive cases are never exposed."
      navItems={navItems}
      extraNavItems={extraNavItems}
      userMenuItems={userMenuItems}
      onSignOut={() => void signOutCitizenSession().finally(() => window.location.assign('/login'))}
      showEmergencyCall={true}
    >
      <div className="space-y-4">
        <div className="rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface)] p-4 text-xs text-[var(--ls-muted)]">
          <p className="font-semibold text-[var(--ls-ink)]">Map Data &amp; Privacy Notice</p>
          <p className="mt-1">
            Jurisdiction boundary polygons are shown only when verified geometries exist in the
            database (unavailable boundaries are never fabricated).
          </p>
        </div>
        <RadiusSearchPanel categories={[]} onOpenDetail={() => window.location.assign('/portal?view=my_grievances')} />
      </div>
    </WorkspaceShell>
  )
}

export const CitizenMapPage: React.FC = () => (
  <AccessibilityProvider>
    <LocaleProvider>
      <CitizenMapContent />
    </LocaleProvider>
  </AccessibilityProvider>
)
