import React, { useState } from 'react'
import { AccessibilityDialog } from '../components/AccessibilityDialog'
import { EmergencyCallButton } from '../components/EmergencyCallButton'
import { LanguageSelector } from '../components/LanguageSelector'
import { LokSunoLogo } from '../components/LokSunoLogo'
import { useLocale } from '../i18n/localeContextState'

export interface PublicLayoutProps {
  activePath?: string
  showAuthActions?: boolean
  children: React.ReactNode
}

const PUBLIC_NAV = [
  { href: '/', label: 'Home' },
  { href: '/services', label: 'Services' },
  { href: '/track', label: 'Track Request' },
  { href: '/help', label: 'Help' },
]

export const PublicLayout: React.FC<PublicLayoutProps> = ({
  activePath = '/',
  showAuthActions = true,
  children,
}) => {
  const { t } = useLocale()
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false)

  return (
    <div className="min-h-screen flex flex-col bg-[var(--ls-canvas)] text-[var(--ls-ink)]">
      <header className="sticky top-0 z-30 border-b border-[var(--ls-border)] bg-[var(--ls-surface)]">
        <div className="mx-auto flex h-16 max-w-[1360px] items-center justify-between gap-3 px-4 sm:px-6 lg:px-8">
          <div className="flex items-center gap-4">
            <button
              type="button"
              onClick={() => setMobileMenuOpen((prev) => !prev)}
              aria-expanded={mobileMenuOpen}
              aria-label={t('publicNav.toggle')}
              className="inline-flex h-10 w-10 items-center justify-center rounded-lg border border-[var(--ls-border)] text-[var(--ls-ink)] hover:bg-[var(--ls-brand-50)] md:hidden"
            >
              <svg viewBox="0 0 24 24" className="h-5 w-5" fill="none" stroke="currentColor" strokeWidth={2}>
                <path strokeLinecap="round" strokeLinejoin="round" d="M4 6h16M4 12h16M4 18h16" />
              </svg>
            </button>
            <a href="/" className="focus:outline-none">
              <LokSunoLogo />
            </a>
            <nav aria-label={t('publicNav.primaryAria')} className="hidden items-center gap-1 md:flex">
              {PUBLIC_NAV.map((item) => {
                const isActive =
                  item.href === '/'
                    ? activePath === '/'
                    : activePath.startsWith(item.href)
                return (
                  <a
                    key={item.href}
                    href={item.href}
                    aria-current={isActive ? 'page' : undefined}
                    className={`rounded-md px-3 py-1.5 text-sm font-medium transition-colors ${
                      isActive
                        ? 'bg-[var(--ls-brand-50)] text-[var(--ls-brand-800)]'
                        : 'text-[var(--ls-muted)] hover:bg-[var(--ls-brand-50)] hover:text-[var(--ls-ink)]'
                    }`}
                  >
                    {item.label}
                  </a>
                )
              })}
            </nav>
          </div>

          <div className="flex items-center gap-2">
            <div className="hidden sm:block">
              <EmergencyCallButton size="sm" />
            </div>
            <LanguageSelector compact />
            <AccessibilityDialog />
            {showAuthActions && (
              <div className="hidden items-center gap-2 sm:flex">
                <a
                  href="/login"
                  className="rounded-lg border border-[var(--ls-border)] bg-white px-3 py-1.5 text-xs font-semibold text-[var(--ls-ink)] hover:bg-[var(--ls-brand-50)]"
                >
                  Sign in
                </a>
                <a
                  href="/register"
                  className="rounded-lg bg-[var(--ls-brand-800)] px-3 py-1.5 text-xs font-semibold text-white hover:bg-[var(--ls-brand-700)]"
                >
                  Create account
                </a>
              </div>
            )}
          </div>
        </div>

        {mobileMenuOpen && (
          <div className="border-t border-[var(--ls-border)] bg-[var(--ls-surface)] px-4 py-3 md:hidden">
            <nav aria-label={t('publicNav.mobileAria')} className="space-y-1">
              {PUBLIC_NAV.map((item) => (
                <a
                  key={item.href}
                  href={item.href}
                  onClick={() => setMobileMenuOpen(false)}
                  className="block rounded-lg px-3 py-2 text-sm font-medium text-[var(--ls-ink)] hover:bg-[var(--ls-brand-50)]"
                >
                  {item.label}
                </a>
              ))}
              {showAuthActions && (
                <div className="flex gap-2 pt-2">
                  <a
                    href="/login"
                    className="flex-1 rounded-lg border border-[var(--ls-border)] px-3 py-2 text-center text-xs font-semibold text-[var(--ls-ink)]"
                  >
                    Sign in
                  </a>
                  <a
                    href="/register"
                    className="flex-1 rounded-lg bg-[var(--ls-brand-800)] px-3 py-2 text-center text-xs font-semibold text-white"
                  >
                    Create account
                  </a>
                </div>
              )}
              <div className="pt-2">
                <EmergencyCallButton size="sm" fullWidth />
              </div>
            </nav>
          </div>
        )}
      </header>

      <main id="main-content" tabIndex={-1} className="flex-1 focus:outline-none">
        {children}
      </main>

      <footer className="bg-[var(--ls-brand-900)] text-white">
        <div className="mx-auto flex max-w-[1360px] flex-wrap items-center justify-between gap-4 px-4 py-6 text-xs sm:px-6 lg:px-8">
          <div className="flex items-center gap-4">
            <span translate="no" className="notranslate text-sm font-bold">
              LokSuno
            </span>
            <nav aria-label={t('publicNav.footerAria')} className="flex flex-wrap gap-4 text-emerald-100/85">
              <a href="/services" className="hover:text-white hover:underline">
                Services
              </a>
              <a href="/track" className="hover:text-white hover:underline">
                Track Request
              </a>
              <a href="/help" className="hover:text-white hover:underline">
                Help
              </a>
              <a href="/policies/privacy" className="hover:text-white hover:underline">
                Privacy
              </a>
              <a href="/policies/terms" className="hover:text-white hover:underline">
                Terms
              </a>
              <a href="/accessibility" className="hover:text-white hover:underline">
                Accessibility
              </a>
            </nav>
          </div>
          <p className="text-emerald-100/75">
            Citizen grievance redressal · English · हिन्दी · मराठी
          </p>
        </div>
      </footer>
    </div>
  )
}
