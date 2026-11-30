import React from 'react'
import { AccessibilityProvider } from '../../accessibility/AccessibilityContext'
import { AccessibilitySettingsPanel } from '../../components/AccessibilitySettingsPanel'
import { LanguageSelector } from '../../components/LanguageSelector'
import { WorkspaceShell, type WorkspaceNavItem } from '../../components/WorkspaceShell'
import { LocaleProvider } from '../../i18n/LocaleContext'
import { useLocale } from '../../i18n/localeContextState'
import { ConsentPreferencesPanel } from '../consent'

const CITIZEN_NAV: WorkspaceNavItem[] = [
  { id: 'dashboard', label: 'Dashboard', href: '/' },
  { id: 'assistant', label: 'AI Assistant', href: '/assistant' },
  { id: 'my_grievances', label: 'My Grievances', href: '/' },
  { id: 'citizen_map', label: 'Map View', href: '/citizen/map' },
  { id: 'settings', label: 'Settings', href: '/citizen/settings', active: true },
]

const CitizenSettingsContent: React.FC = () => {
  const { t } = useLocale()
  return (
    <WorkspaceShell
      workspaceLabel="CITIZEN WORKSPACE"
      breadcrumb="LOKSUNO / CITIZEN"
      title={t('citizenSettings.title')}
      subtitle="Manage your display language, accessibility preferences, and explicit data-processing consent."
      navItems={CITIZEN_NAV}
      showEmergencyCall={true}
    >
      <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
        <section className="rounded-xl border border-[var(--ls-border)] bg-[var(--ls-surface)] p-6 space-y-4">
          <h2 className="text-base font-bold text-[var(--ls-ink)]">Language &amp; Accessibility</h2>
          <div className="flex items-center justify-between border-b border-[var(--ls-border)] pb-4">
            <span className="text-sm text-[var(--ls-muted)]">
              {t('citizenSettings.preferredLanguage')}
            </span>
            <LanguageSelector />
          </div>
          <AccessibilitySettingsPanel />
        </section>

        <section className="rounded-xl border border-[var(--ls-border)] bg-[var(--ls-surface)] p-6">
          <ConsentPreferencesPanel />
        </section>
      </div>
    </WorkspaceShell>
  )
}

export const CitizenSettingsPage: React.FC = () => (
  <AccessibilityProvider>
    <LocaleProvider>
      <CitizenSettingsContent />
    </LocaleProvider>
  </AccessibilityProvider>
)
