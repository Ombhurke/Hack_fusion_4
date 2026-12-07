import React, { useState } from 'react'
import { AccessibilityDialog } from '../components/AccessibilityDialog'
import { EmergencyCallButton } from '../components/EmergencyCallButton'
import { LanguageSelector } from '../components/LanguageSelector'
import { LokSunoLogo } from '../components/LokSunoLogo'
import { NandedSkylineArtwork } from '../components/NandedSkylineArtwork'
import { useLocale } from '../i18n/localeContextState'

export interface PublicLayoutProps {
  activePath?: string
  showAuthActions?: boolean
  showFooterArtwork?: boolean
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
  showFooterArtwork = false,
  children,
}) => {
  const { t } = useLocale()
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false)

  return (
    <div className="min-h-screen flex flex-col bg-[var(--ls-canvas)] text-[var(--ls-ink)]">
      {/* Public Ledger Top Masthead */}
      <header className="sticky top-0 z-30 bg-[var(--ls-surface)] border-b border-[var(--ls-border-strong)]">
        <div className="border-b border-[var(--ls-border)]">
          <div className="mx-auto flex min-h-16 max-w-[1360px] flex-wrap items-center justify-between gap-3 px-4 py-2 sm:px-6 lg:px-8">
            <div className="flex items-center gap-3">
              <button
                type="button"
                onClick={() => setMobileMenuOpen((prev) => !prev)}
                aria-expanded={mobileMenuOpen}
                aria-label={t('publicNav.toggle')}
                className="inline-flex h-10 w-10 items-center justify-center rounded-md border border-[var(--ls-border)] text-[var(--ls-ink)] hover:bg-[var(--ls-brand-50)] md:hidden"
              >
                <svg viewBox="0 0 24 24" className="h-5 w-5" fill="none" stroke="currentColor" strokeWidth={2}>
                  <path strokeLinecap="round" strokeLinejoin="round" d="M4 6h16M4 12h16M4 18h16" />
                </svg>
              </button>
              <a href="/" className="focus:outline-none">
                <LokSunoLogo />
              </a>
            </div>

            <div className="flex items-center gap-2 sm:gap-3">
              <div className="hidden sm:block">
                <EmergencyCallButton size="sm" variant="outline" />
              </div>
              <LanguageSelector compact />
              <AccessibilityDialog />
              {showAuthActions && (
                <div className="hidden items-center gap-2 sm:flex border-l border-[var(--ls-border)] pl-3">
                  <a
                    href="/login"
                    className="rounded-md border border-[var(--ls-border)] bg-white px-3 py-1.5 text-xs font-semibold text-[var(--ls-ink)] hover:bg-[var(--ls-brand-50)]"
                  >
                    {'Sign in'}
                  </a>
                  <a
                    href="/register"
                    className="rounded-md bg-[var(--ls-brand-800)] px-3 py-1.5 text-xs font-semibold text-white hover:bg-[var(--ls-brand-700)]"
                  >
                    {'Create account'}
                  </a>
                </div>
              )}
            </div>
          </div>
        </div>

        {/* Desktop Secondary Nav Strip */}
        <div className="hidden bg-[var(--ls-surface)] md:block">
          <div className="mx-auto flex max-w-[1360px] items-center justify-between px-4 sm:px-6 lg:px-8">
            <nav aria-label={t('publicNav.primaryAria')} className="flex items-center gap-6">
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
                    className={`border-b-2 py-2.5 text-sm font-semibold transition-colors ${
                      isActive
                        ? 'border-[var(--ls-brand-800)] text-[var(--ls-brand-800)]'
                        : 'border-transparent text-[var(--ls-ink)] hover:border-[var(--ls-border)] hover:text-[var(--ls-brand-800)]'
                    }`}
                  >
                    {item.label}
                  </a>
                )
              })}
            </nav>
            <span className="text-[11px] font-semibold uppercase tracking-widest text-[var(--ls-muted)]">
              {'A Public Ledger for Civic Grievances'}
            </span>
          </div>
        </div>

        {/* Mobile Drawer */}
        {mobileMenuOpen && (
          <div className="border-t border-[var(--ls-border)] bg-[var(--ls-surface)] px-4 py-3 md:hidden">
            <nav aria-label={t('publicNav.mobileAria')} className="space-y-1">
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
                    onClick={() => setMobileMenuOpen(false)}
                    className={`block rounded-md px-3 py-2 text-sm font-semibold ${
                      isActive
                        ? 'bg-[var(--ls-brand-800)] text-white'
                        : 'text-[var(--ls-ink)] hover:bg-[var(--ls-brand-50)]'
                    }`}
                  >
                    {item.label}
                  </a>
                )
              })}
              {showAuthActions && (
                <div className="flex gap-2 pt-2">
                  <a
                    href="/login"
                    className="flex-1 rounded-md border border-[var(--ls-border)] bg-white px-3 py-2 text-center text-xs font-semibold text-[var(--ls-ink)]"
                  >
                    {'Sign in'}
                  </a>
                  <a
                    href="/register"
                    className="flex-1 rounded-md bg-[var(--ls-brand-800)] px-3 py-2 text-center text-xs font-semibold text-white"
                  >
                    {'Create account'}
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

      {showFooterArtwork && (
        <div className="mx-auto w-full max-w-[1360px] px-4 pt-4 sm:px-6 lg:px-8">
          <NandedSkylineArtwork />
        </div>
      )}

      <footer className="mt-10 border-t-2 border-[var(--ls-border-strong)] bg-[var(--ls-surface-paper)] text-[var(--ls-ink)]">
        <div className="mx-auto max-w-[1360px] px-4 py-8 sm:px-6 lg:px-8">
          <div className="grid grid-cols-1 gap-6 border-b border-[var(--ls-border)] pb-6 md:grid-cols-12">
            <div className="space-y-2 md:col-span-5">
              <span translate="no" className="notranslate ls-serif text-xl font-bold text-[var(--ls-brand-800)]">
                LokSuno
              </span>
              <p className="max-w-sm text-xs leading-relaxed text-[var(--ls-muted)]">
                {'Citizen grievance redressal portal for Nanded Municipal Corporation — structured intake, transparent SLA tracking, and accountable civic resolution.'}
              </p>
            </div>

            <nav aria-label={t('publicNav.footerAria')} className="grid grid-cols-2 gap-6 text-xs sm:grid-cols-3 md:col-span-7">
              <div className="space-y-1.5">
                <p className="font-bold uppercase tracking-wider text-[var(--ls-ink)]">
                  {'Public Links'}
                </p>
                <a href="/" className="block text-[var(--ls-muted)] hover:text-[var(--ls-brand-800)] hover:underline">
                  {'Home'}
                </a>
                <a href="/services" className="block text-[var(--ls-muted)] hover:text-[var(--ls-brand-800)] hover:underline">
                  {'Services'}
                </a>
                <a href="/track" className="block text-[var(--ls-muted)] hover:text-[var(--ls-brand-800)] hover:underline">
                  {'Track Request'}
                </a>
              </div>
              <div className="space-y-1.5">
                <p className="font-bold uppercase tracking-wider text-[var(--ls-ink)]">
                  {'Help & Support'}
                </p>
                <a href="/help" className="block text-[var(--ls-muted)] hover:text-[var(--ls-brand-800)] hover:underline">
                  {'Help'}
                </a>
                <a href="/login" className="block text-[var(--ls-muted)] hover:text-[var(--ls-brand-800)] hover:underline">
                  {'Citizen Sign In'}
                </a>
                <a href="/register" className="block text-[var(--ls-muted)] hover:text-[var(--ls-brand-800)] hover:underline">
                  {'Create Account'}
                </a>
              </div>
              <div className="space-y-1.5">
                <p className="font-bold uppercase tracking-wider text-[var(--ls-ink)]">
                  {'Policies'}
                </p>
                <a href="/policies/privacy" className="block text-[var(--ls-muted)] hover:text-[var(--ls-brand-800)] hover:underline">
                  {'Privacy'}
                </a>
                <a href="/policies/terms" className="block text-[var(--ls-muted)] hover:text-[var(--ls-brand-800)] hover:underline">
                  {'Terms'}
                </a>
                <a href="/accessibility" className="block text-[var(--ls-muted)] hover:text-[var(--ls-brand-800)] hover:underline">
                  {'Accessibility'}
                </a>
              </div>
            </nav>
          </div>

          <div className="flex flex-wrap items-center justify-between gap-2 pt-4 text-xs text-[var(--ls-muted)]">
            <span>{'Nanded Municipal Corporation · Civic Grievance Portal'}</span>
            <span>{'Citizen grievance redressal · English · हिन्दी · मराठी'}</span>
          </div>
        </div>
      </footer>
    </div>
  )
}
