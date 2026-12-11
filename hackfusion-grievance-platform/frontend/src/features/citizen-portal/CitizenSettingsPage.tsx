import React from 'react'
import { AccessibilityProvider } from '../../accessibility/AccessibilityContext'
import { AccessibilitySettingsPanel } from '../../components/AccessibilitySettingsPanel'
import { LanguageSelector } from '../../components/LanguageSelector'
import { LocaleProvider } from '../../i18n/LocaleContext'
import { useLocale } from '../../i18n/localeContextState'
import { PortalLayout } from '../../layouts/PortalLayout'
import { signOutCitizenSession } from '../../services/authService'
import { ConsentPreferencesPanel } from '../consent'

const CitizenSettingsContent: React.FC = () => {
  const { t } = useLocale()

  return (
    <PortalLayout
      activeRoute="profile"
      onSignOut={() => void signOutCitizenSession().finally(() => window.location.assign('/login'))}
    >
      <div className="space-y-6">
        <div className="flex flex-wrap items-center justify-between gap-4 border-b border-[var(--ls-border-strong)] pb-4">
          <div>
            <p className="text-[11px] font-bold uppercase tracking-wider text-[var(--ls-brand-800)]">
              LOKSUNO / CITIZEN
            </p>
            <h1 className="ls-serif mt-0.5 text-3xl font-bold text-[var(--ls-ink)]">
              {t('citizenSettings.title')}
            </h1>
            <p className="mt-1 text-sm text-[var(--ls-muted)]">
              Manage your display language, accessibility preferences, and explicit data-processing consent.
            </p>
          </div>
          <a
            href="/portal"
            className="inline-flex shrink-0 items-center gap-2 rounded-md border border-[#e5e5e5] bg-white px-4 py-2 text-sm font-medium text-[#14213d] shadow-2xs transition hover:border-[#fca311] hover:bg-[#fffbeb]"
          >
            <span aria-hidden="true">&larr;</span>
            <span>{t('common.backToDashboard')}</span>
          </a>
        </div>

        <div className="grid grid-cols-1 gap-6 lg:grid-cols-2 items-stretch">
          <section className="rounded-xl border border-[var(--ls-border)] bg-[var(--ls-surface)] p-6 sm:p-8 shadow-xs space-y-4">
            <div className="border-b border-[var(--ls-border)] pb-3">
              <h2 className="ls-serif text-lg font-bold text-[var(--ls-ink)]">
                {t('citizenSettings.preferredLanguage')}
              </h2>
              <p className="mt-1 text-sm text-[var(--ls-muted)]">
                Choose your preferred display language for the LokSuno portal.
              </p>
            </div>
            <div className="flex flex-wrap items-center justify-between gap-4 pt-2">
              <span className="text-sm font-medium text-[var(--ls-ink)]">
                {t('citizenSettings.preferredLanguage')}
              </span>
              <LanguageSelector />
            </div>
          </section>

          <section className="rounded-xl border border-[var(--ls-border)] bg-[var(--ls-surface)] p-6 sm:p-8 shadow-xs space-y-4">
            <div className="border-b border-[var(--ls-border)] pb-3">
              <h2 className="ls-serif text-lg font-bold text-[var(--ls-ink)]">
                Accessibility Settings
              </h2>
            </div>
            <AccessibilitySettingsPanel idPrefix="citizen-settings-a11y" />
          </section>
        </div>

        <ConsentPreferencesPanel />
      </div>
    </PortalLayout>
  )
}

export const CitizenSettingsPage: React.FC = () => (
  <AccessibilityProvider>
    <LocaleProvider>
      <CitizenSettingsContent />
    </LocaleProvider>
  </AccessibilityProvider>
)
