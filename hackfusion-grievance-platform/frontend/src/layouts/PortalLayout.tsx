import React, { useEffect, useRef } from 'react'
import { AccessibilityDialog } from '../components/AccessibilityDialog'
import { LanguageSelector } from '../components/LanguageSelector'
import { useLocale } from '../i18n/localeContextState'
import type { PortalRoute } from '../types/citizen'

interface PortalLayoutProps {
  activeRoute: PortalRoute
  showNavigation: boolean
  onNavigate: (route: PortalRoute) => void
  onSignOut: () => void
  routeAnnouncement?: string
  routeChangeCount?: number
  children: React.ReactNode
}

export const PortalLayout: React.FC<PortalLayoutProps> = ({
  activeRoute,
  showNavigation,
  onNavigate,
  onSignOut,
  routeAnnouncement = '',
  routeChangeCount = 0,
  children,
}) => {
  const {
    t,
    preferenceError,
    clearPreferenceError,
    isGoogleTranslated,
    googleTranslateUnavailable,
  } = useLocale()
  const mainRef = useRef<HTMLElement | null>(null)

  useEffect(() => {
    if (routeChangeCount > 0) {
      mainRef.current?.focus()
    }
  }, [routeChangeCount])

  const navItems: { id: Exclude<PortalRoute, 'grievance_detail'>; label: string }[] = [
    { id: 'dashboard', label: t('nav.dashboard') },
    { id: 'new_grievance', label: t('nav.newGrievance') },
    { id: 'my_grievances', label: t('nav.myGrievances') },
    { id: 'profile', label: t('nav.profile') },
  ]

  return (
    <div className="min-h-screen bg-slate-50 text-slate-900">
      <a
        href="#main-content"
        className="sr-only focus:not-sr-only focus:fixed focus:left-4 focus:top-4 focus:z-50 focus:rounded focus:bg-blue-700 focus:px-3 focus:py-2 focus:text-xs focus:font-medium focus:text-white"
      >
        {t('nav.skipToContent')}
      </a>

      <p role="status" aria-live="polite" className="sr-only">
        {routeAnnouncement}
      </p>

      <header className="border-b border-slate-200 bg-white">
        <div className="mx-auto flex max-w-5xl flex-wrap items-center justify-between gap-3 px-4 py-3.5 sm:px-6">
          <div>
            <span
              translate="no"
              className="notranslate block text-base font-semibold tracking-tight text-slate-900"
            >
              {t('brand.name')}
            </span>
            <span className="block text-xs text-slate-600">{t('brand.subtitle')}</span>
          </div>

          <div className="flex flex-wrap items-center gap-2 sm:gap-3">
            <LanguageSelector compact />
            <AccessibilityDialog />

            {showNavigation ? (
              <nav
                aria-label={t('nav.ariaLabel')}
                className="flex flex-wrap items-center gap-1.5"
              >
                {navItems.map((item) => {
                  const isActive =
                    activeRoute === item.id ||
                    (item.id === 'my_grievances' && activeRoute === 'grievance_detail')
                  return (
                    <button
                      key={item.id}
                      type="button"
                      aria-current={isActive ? 'page' : undefined}
                      onClick={() => onNavigate(item.id)}
                      className={`rounded-md px-3 py-1.5 text-sm font-medium transition-colors ${
                        isActive
                          ? 'bg-slate-900 text-white'
                          : 'text-slate-700 hover:bg-slate-100 hover:text-slate-900'
                      }`}
                    >
                      {item.label}
                    </button>
                  )
                })}
                <button
                  type="button"
                  onClick={onSignOut}
                  className="rounded-md border border-slate-200 bg-white px-3 py-1.5 text-sm font-medium text-slate-700 hover:bg-slate-100 hover:text-slate-900"
                >
                  {t('nav.signOut')}
                </button>
              </nav>
            ) : (
              <button
                type="button"
                onClick={onSignOut}
                className="rounded-md border border-slate-200 bg-white px-3 py-1.5 text-sm font-medium text-slate-700 hover:bg-slate-100 hover:text-slate-900"
              >
                {t('nav.signOut')}
              </button>
            )}
          </div>
        </div>
      </header>

      <main
        ref={mainRef}
        id="main-content"
        tabIndex={-1}
        className="mx-auto max-w-5xl px-4 py-6 focus:outline-none sm:px-6 sm:py-8"
      >
        {preferenceError ? (
          <div
            role="alert"
            className="mb-4 flex flex-wrap items-center justify-between gap-2 rounded-lg border border-red-200 bg-red-50 px-4 py-2.5 text-xs text-red-900"
          >
            <span>{preferenceError}</span>
            <button
              type="button"
              onClick={clearPreferenceError}
              className="rounded border border-red-300 bg-white px-2.5 py-1 text-xs font-medium text-red-900 hover:bg-red-100"
            >
              {t('common.cancel')}
            </button>
          </div>
        ) : null}

        {isGoogleTranslated ? (
          <p
            role="status"
            aria-live="polite"
            className="mb-4 rounded-md border border-slate-200 bg-white px-3.5 py-2 text-xs text-slate-600"
          >
            {googleTranslateUnavailable
              ? t('languageSelector.googleTranslateUnavailable')
              : t('languageSelector.googleTranslateActive')}
          </p>
        ) : null}

        {children}
      </main>
    </div>
  )
}
