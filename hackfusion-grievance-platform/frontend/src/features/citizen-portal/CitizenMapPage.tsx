import React from 'react'
import { AccessibilityProvider } from '../../accessibility/AccessibilityContext'
import { WorkspaceShell, type WorkspaceNavItem } from '../../components/WorkspaceShell'
import { LocaleProvider } from '../../i18n/LocaleContext'
import { useLocale } from '../../i18n/localeContextState'
import { RadiusSearchPanel } from '../location/RadiusSearchPanel'

const CITIZEN_NAV: WorkspaceNavItem[] = [
  { id: 'dashboard', label: 'Dashboard', href: '/' },
  { id: 'assistant', label: 'AI Assistant', href: '/assistant' },
  { id: 'my_grievances', label: 'My Grievances', href: '/' },
  { id: 'citizen_map', label: 'Map View', href: '/citizen/map', active: true },
  { id: 'settings', label: 'Settings', href: '/citizen/settings' },
]

const CitizenMapContent: React.FC = () => {
  const { t } = useLocale()
  return (
    <WorkspaceShell
      workspaceLabel="CITIZEN WORKSPACE"
      breadcrumb="LOKSUNO / CITIZEN"
      title={t('citizenMap.title')}
      subtitle="Explore public-safe aggregate grievance clusters and nearby non-sensitive requests. Sensitive coordinates are never exposed."
      navItems={CITIZEN_NAV}
      showEmergencyCall={true}
    >
      <div className="space-y-4">
        <div className="rounded-xl border border-[var(--ls-border)] bg-[var(--ls-surface)] p-4 text-xs text-[var(--ls-muted)]">
          <p className="font-semibold text-[var(--ls-ink)]">Map Data &amp; Privacy Notice</p>
          <p className="mt-1">
            Jurisdiction boundary polygons are shown only when verified geometries exist in the
            database (unavailable boundaries are never fabricated).
          </p>
        </div>
        <RadiusSearchPanel categories={[]} onOpenDetail={() => window.location.assign('/')} />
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
