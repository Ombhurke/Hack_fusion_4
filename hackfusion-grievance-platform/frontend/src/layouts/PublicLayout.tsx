import React, { useRef, useState } from 'react'
import { AccessibilityDialog } from '../components/AccessibilityDialog'
import { EmergencyCallButton } from '../components/EmergencyCallButton'
import { LanguageSelector } from '../components/LanguageSelector'
import { LokSunoLogo } from '../components/LokSunoLogo'
import { NandedSkylineArtwork } from '../components/NandedSkylineArtwork'
import { useFocusTrap } from '../components/ui/useFocusTrap'
import { useLocale } from '../i18n/localeContextState'

export interface PublicLayoutProps {
  activePath?: string
  variant?: 'public' | 'auth'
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
  variant = 'public',
  showAuthActions = true,
  showFooterArtwork = false,
  children,
}) => {
  const { t } = useLocale()
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false)
  const mobileDrawerRef = useRef<HTMLDivElement | null>(null)
  const closeButtonRef = useRef<HTMLButtonElement | null>(null)

  const isAuthVariant = variant === 'auth'

  useFocusTrap({
    open: mobileMenuOpen && !isAuthVariant,
    containerRef: mobileDrawerRef,
    onEscape: () => setMobileMenuOpen(false),
    initialFocusRef: closeButtonRef,
    returnFocusOnClose: true,
  })

  return (
    <div className="min-h-screen flex flex-col bg-[var(--ls-canvas)] text-[var(--ls-ink)]">
      {/* Single Horizontal Header */}
      <header className="sticky top-0 z-30 border-b border-[var(--ls-divider)] bg-[var(--ls-surface)]">
        <div className="mx-auto flex min-h-16 max-w-[1440px] flex-wrap items-center justify-between gap-2 px-3 py-2 sm:px-6 lg:px-8">
          <div className="flex min-w-0 items-center gap-2.5 sm:gap-4">
            {!isAuthVariant ? (
              <button
                type="button"
                onClick={() => setMobileMenuOpen((prev) => !prev)}
                aria-expanded={mobileMenuOpen}
                aria-label={t('publicNav.toggle')}
                className="inline-flex h-10 w-10 items-center justify-center rounded-[var(--ls-radius-control)] border border-[var(--ls-divider)] text-[var(--ls-ink)] hover:bg-[var(--ls-hover)] md:hidden"
              >
                <svg viewBox="0 0 24 24" className="h-5 w-5" fill="none" stroke="currentColor" strokeWidth={2}>
                  <path strokeLinecap="round" strokeLinejoin="round" d="M4 6h16M4 12h16M4 18h16" />
                </svg>
              </button>
            ) : null}
            <a href="/" className="shrink-0 focus:outline-none">
              <LokSunoLogo />
            </a>

            {!isAuthVariant ? (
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
                      className={`rounded-[var(--ls-radius-control)] px-3 py-1.5 text-sm transition-colors ${
                        isActive
                          ? 'bg-[var(--ls-selected)] font-semibold text-[var(--ls-brand)]'
                          : 'font-medium text-[var(--ls-ink-secondary)] hover:bg-[var(--ls-hover)] hover:text-[var(--ls-ink)]'
                      }`}
                    >
                      {item.label}
                    </a>
                  )
                })}
              </nav>
            ) : null}
          </div>

          <div className="flex items-center gap-2 sm:gap-3">
            <div className="hidden sm:block">
              <EmergencyCallButton size="sm" variant="outline" />
            </div>
            <LanguageSelector compact />
            <AccessibilityDialog />
            {!isAuthVariant && showAuthActions ? (
              <div className="hidden items-center gap-2 border-l border-[var(--ls-divider)] pl-3 sm:flex">
                <a
                  href="/login"
                  className="rounded-[var(--ls-radius-control)] border border-[var(--ls-divider)] bg-[var(--ls-surface)] px-3 py-1.5 text-xs font-semibold text-[var(--ls-ink)] hover:bg-[var(--ls-hover)]"
                >
                  {'Sign in'}
                </a>
                <a
                  href="/register"
                  className="rounded-[var(--ls-radius-control)] bg-[var(--ls-brand)] px-3 py-1.5 text-xs font-semibold text-[var(--ls-on-brand)] hover:bg-[var(--ls-brand-hover)]"
                >
                  {'Create account'}
                </a>
              </div>
            ) : null}
          </div>
        </div>

        {/* Accessible Mobile Menu Drawer */}
        {mobileMenuOpen && !isAuthVariant ? (
          <div className="fixed inset-0 z-40 flex md:hidden" role="dialog" aria-modal="true" aria-label={t('publicNav.mobileAria')}>
            <div
              className="fixed inset-0 bg-black/45"
              onClick={() => setMobileMenuOpen(false)}
              aria-hidden="true"
            />
            <div
              ref={mobileDrawerRef}
              className="relative z-50 flex w-72 max-w-[85vw] flex-col justify-between border-r border-[var(--ls-divider)] bg-[var(--ls-surface)] px-4 py-5 shadow-xl"
            >
              <div className="space-y-4">
                <div className="flex items-center justify-between border-b border-[var(--ls-divider)] pb-3">
                  <LokSunoLogo compact />
                  <button
                    ref={closeButtonRef}
                    type="button"
                    onClick={() => setMobileMenuOpen(false)}
                    className="rounded-[var(--ls-radius-control)] border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-2.5 py-1 text-xs font-medium text-[var(--ls-ink)]"
                  >
                    {'Close'}
                  </button>
                </div>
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
                        className={`block rounded-[var(--ls-radius-control)] px-3 py-2 text-sm font-semibold ${
                          isActive
                            ? 'bg-[var(--ls-selected)] text-[var(--ls-brand)]'
                            : 'text-[var(--ls-ink)] hover:bg-[var(--ls-hover)]'
                        }`}
                      >
                        {item.label}
                      </a>
                    )
                  })}
                </nav>
              </div>
              <div className="space-y-2 border-t border-[var(--ls-divider)] pt-4">
                {showAuthActions ? (
                  <div className="flex gap-2">
                    <a
                      href="/login"
                      onClick={() => setMobileMenuOpen(false)}
                      className="flex-1 rounded-[var(--ls-radius-control)] border border-[var(--ls-divider)] bg-[var(--ls-surface)] px-3 py-2 text-center text-xs font-semibold text-[var(--ls-ink)]"
                    >
                      {'Sign in'}
                    </a>
                    <a
                      href="/register"
                      onClick={() => setMobileMenuOpen(false)}
                      className="flex-1 rounded-[var(--ls-radius-control)] bg-[var(--ls-brand)] px-3 py-2 text-center text-xs font-semibold text-[var(--ls-on-brand)]"
                    >
                      {'Create account'}
                    </a>
                  </div>
                ) : null}
                <EmergencyCallButton size="sm" fullWidth />
              </div>
            </div>
          </div>
        ) : null}
      </header>

      <main id="main-content" tabIndex={-1} className="flex-1 focus:outline-none">
        {children}
      </main>

      {showFooterArtwork ? (
        <div className="mx-auto w-full max-w-[1440px] px-4 pt-4 sm:px-6 lg:px-8">
          <NandedSkylineArtwork />
        </div>
      ) : null}

      <footer className="mt-10 border-t border-[var(--ls-divider)] bg-[var(--ls-surface-subtle)] text-[var(--ls-ink)]">
        <div className="mx-auto max-w-[1440px] px-4 py-8 sm:px-6 lg:px-8">
          <div className="grid grid-cols-1 gap-6 border-b border-[var(--ls-divider)] pb-6 md:grid-cols-12">
            <div className="space-y-2 md:col-span-5">
              <span translate="no" className="notranslate ls-serif text-xl font-bold text-[var(--ls-brand)]">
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
                <a href="/" className="block text-[var(--ls-muted)] hover:text-[var(--ls-brand)] hover:underline">
                  {'Home'}
                </a>
                <a href="/services" className="block text-[var(--ls-muted)] hover:text-[var(--ls-brand)] hover:underline">
                  {'Services'}
                </a>
                <a href="/track" className="block text-[var(--ls-muted)] hover:text-[var(--ls-brand)] hover:underline">
                  {'Track Request'}
                </a>
              </div>
              <div className="space-y-1.5">
                <p className="font-bold uppercase tracking-wider text-[var(--ls-ink)]">
                  {'Help & Support'}
                </p>
                <a href="/help" className="block text-[var(--ls-muted)] hover:text-[var(--ls-brand)] hover:underline">
                  {'Help Center & FAQ'}
                </a>
                <a href="/accessibility" className="block text-[var(--ls-muted)] hover:text-[var(--ls-brand)] hover:underline">
                  {'Accessibility'}
                </a>
                <a href="tel:112" className="block font-semibold text-red-700 hover:underline">
                  {'Emergency Helpline: 112'}
                </a>
              </div>
              <div className="space-y-1.5">
                <p className="font-bold uppercase tracking-wider text-[var(--ls-ink)]">
                  {'Legal & Portals'}
                </p>
                <a href="/policies/privacy" className="block text-[var(--ls-muted)] hover:text-[var(--ls-brand)] hover:underline">
                  {'Privacy Policy'}
                </a>
                <a href="/policies/terms" className="block text-[var(--ls-muted)] hover:text-[var(--ls-brand)] hover:underline">
                  {'Terms of Use'}
                </a>
                <a href="/login" className="block text-[var(--ls-muted)] hover:text-[var(--ls-brand)] hover:underline">
                  {'Citizen & Officer Sign In'}
                </a>
              </div>
            </nav>
          </div>
          <p className="pt-4 text-[11px] text-[var(--ls-muted)]">
            {'LokSuno Civic Redressal Platform · Government of Maharashtra District Service'}
          </p>
        </div>
      </footer>
    </div>
  )
}
