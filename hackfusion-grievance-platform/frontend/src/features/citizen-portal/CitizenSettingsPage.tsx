import React from 'react'
import { AccessibilityProvider } from '../../accessibility/AccessibilityContext'
import { AccessibilitySettingsPanel } from '../../components/AccessibilitySettingsPanel'
import { LanguageSelector } from '../../components/LanguageSelector'
import { WorkspaceShell } from '../../components/WorkspaceShell'
import { LocaleProvider } from '../../i18n/LocaleContext'
import { useLocale } from '../../i18n/localeContextState'
import { ConsentPreferencesPanel } from '../consent'
import { buildStandaloneCitizenNav } from './citizenNav'

const CitizenSettingsContent: React.FC = () => {
  const { t } = useLocale()
  const { navItems, extraNavItems } = buildStandaloneCitizenNav('settings')

  return (
    <WorkspaceShell
      workspaceLabel="CITIZEN WORKSPACE"
      breadcrumb="LOKSUNO / CITIZEN"
      title={t('citizenSettings.title')}
      subtitle="Manage your display language, accessibility preferences, and explicit data-processing consent."
      navItems={navItems}
      extraNavItems={extraNavItems}
      showEmergencyCall={true}
    >
      <div className="space-y-6">
        <section className="rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface)] p-6 space-y-4">
          <div className="border-b border-[var(--ls-border)] pb-3">
            <h2 className="ls-serif text-lg font-bold text-[var(--ls-ink)]">
              {t('citizenSettings.preferredLanguage')}
            </h2>
          </div>
          <div className="flex flex-wrap items-center justify-between gap-4">
            <span className="text-sm text-[var(--ls-muted)]">
              {t('citizenSettings.preferredLanguage')}
            </span>
            <LanguageSelector />
          </div>
        </section>

        <section className="rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface)] p-6 space-y-4">
          <div className="border-b border-[var(--ls-border)] pb-3">
            <h2 className="ls-serif text-lg font-bold text-[var(--ls-ink)]">
              Accessibility Settings
            </h2>
          </div>
          <AccessibilitySettingsPanel idPrefix="citizen-settings-a11y" />
        </section>

        <ConsentPreferencesPanel />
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
