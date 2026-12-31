import React, { useEffect, useRef, useState } from 'react'
import { Menu, X } from 'lucide-react'
import { createPortal } from 'react-dom'
import { EmergencyCallButton } from '../components/EmergencyCallButton'
import { DEFAULT_ICON_STROKE } from '../components/icons/iconSizes'
import { LanguageSelector } from '../components/LanguageSelector'
import { LokSunoLogo } from '../components/LokSunoLogo'
import { ThemeToggle } from '../components/ThemeToggle'
import { IconButton } from '../components/ui/Button'
import { useFocusTrap } from '../components/ui/useFocusTrap'
import { useLocale } from '../i18n/localeContextState'

export interface PublicLayoutProps {
  activePath?: string
  variant?: 'public' | 'auth'
  showAuthActions?: boolean
  showFooterArtwork?: boolean
  /** Replaces the standard footer. */
  footer?: React.ReactNode
  children: React.ReactNode
}

const PUBLIC_NAV = [
  { href: '/services', label: 'Services' },
  { href: '/track', label: 'Track Grievance' },
  { href: '/#how-it-works', label: 'How It Works' },
  { href: '/help', label: 'Help & Support' },
]

export const PublicLayout: React.FC<PublicLayoutProps> = ({
  activePath = '/',
  variant = 'public',
  showAuthActions = true,
  footer,
  children,
}) => {
  const { t } = useLocale()
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false)
  const [scrolled, setScrolled] = useState(false)
  const mobileDrawerRef = useRef<HTMLDivElement | null>(null)
  const closeButtonRef = useRef<HTMLButtonElement | null>(null)

  useEffect(() => {
    const onScroll = () => setScrolled(window.scrollY > 12)
    onScroll()
    window.addEventListener('scroll', onScroll, { passive: true })
    return () => window.removeEventListener('scroll', onScroll)
  }, [])

  const isAuthVariant = variant === 'auth'

  useFocusTrap({
    open: mobileMenuOpen && !isAuthVariant,
    containerRef: mobileDrawerRef,
    onEscape: () => setMobileMenuOpen(false),
    initialFocusRef: closeButtonRef,
    returnFocusOnClose: true,
  })

  return (
    <div className="flex min-h-screen flex-col bg-[var(--ls-canvas)] text-[var(--ls-ink)]">
      {/* Single Minimalist Geist Header */}
      <header
        className={`sticky top-0 z-30 border-b ls-transition-color ${
          scrolled
            ? 'border-[var(--ls-divider)] bg-[var(--ls-surface)]'
            : 'border-transparent bg-[var(--ls-canvas)]'
        }`}
      >
        <div className="mx-auto flex min-h-14 max-w-[1440px] items-center justify-between gap-3 px-4 py-2 sm:px-6 lg:px-8">
          <div className="flex min-w-0 items-center gap-3 sm:gap-5">
            {!isAuthVariant ? (
              <IconButton
                label={t('publicNav.toggle')}
                variant="outline"
                size="md"
                aria-expanded={mobileMenuOpen}
                onClick={() => setMobileMenuOpen((prev) => !prev)}
                className="md:hidden"
                icon={<Menu size={18} strokeWidth={DEFAULT_ICON_STROKE} />}
              />
            ) : null}
            <a
              href="/"
              aria-label={t('publicNav.homeAria')}
              className="flex shrink-0 items-center rounded focus-visible:outline focus-visible:outline-2 focus-visible:outline-[var(--ls-focus-ring)]"
            >
              <LokSunoLogo compact />
            </a>

            {!isAuthVariant ? (
              <nav aria-label={t('publicNav.primaryAria')} className="hidden items-center gap-0.5 md:flex">
                {PUBLIC_NAV.map((item) => {
                  const isActive = activePath.startsWith(item.href)
                  return (
                    <a
                      key={item.href}
                      href={item.href}
                      aria-current={isActive ? 'page' : undefined}
                      className={`rounded-[var(--ls-radius-button)] px-3 py-1.5 text-sm ls-transition-color ${
                        isActive
                          ? 'bg-[var(--ls-selected)] font-medium text-[var(--ls-heading)]'
                          : 'font-normal text-[var(--ls-ink-secondary)] hover:bg-[var(--ls-hover)] hover:text-[var(--ls-ink)]'
                      }`}
                    >
                      {item.label}
                    </a>
                  )
                })}
              </nav>
            ) : null}
          </div>

          <div className="flex items-center gap-2">
            <LanguageSelector compact />
            <ThemeToggle />
            {isAuthVariant ? (
              <a
                href="/"
                className="hidden min-h-8 items-center rounded-[var(--ls-radius-button)] border border-[var(--ls-border)] bg-[var(--ls-surface)] px-3 text-xs font-medium text-[var(--ls-ink-secondary)] ls-transition-color hover:border-[var(--ls-border-strong)] hover:bg-[var(--ls-hover)] hover:text-[var(--ls-ink)] sm:inline-flex"
              >
                Public website
              </a>
            ) : null}
            {!isAuthVariant && showAuthActions ? (
              <div className="hidden items-center gap-2 sm:flex">
                <a
                  href="/login"
                  className="inline-flex min-h-8 items-center rounded-[var(--ls-radius-button)] bg-[var(--ls-brand)] px-3.5 text-xs font-medium text-[var(--ls-on-brand)] ls-transition-color hover:bg-[var(--ls-brand-hover)]"
                >
                  Sign in
                </a>
              </div>
            ) : null}
          </div>
        </div>

        {/* Accessible Mobile Menu Drawer */}
        {mobileMenuOpen && !isAuthVariant && typeof document !== 'undefined'
          ? createPortal(
              <div
                className="fixed inset-0 z-[9990] flex md:hidden"
                role="dialog"
                aria-modal="true"
                aria-label={t('publicNav.mobileAria')}
              >
                <div
                  className="fixed inset-0 bg-black/50"
                  onClick={() => setMobileMenuOpen(false)}
                  aria-hidden="true"
                />
                <div
                  ref={mobileDrawerRef}
                  style={{ boxShadow: 'var(--ls-shadow-dialog)' }}
                  className="relative z-[9995] flex w-[min(300px,86vw)] flex-col justify-between border-r border-[var(--ls-border)] bg-[var(--ls-surface-elevated)] p-4"
                >
                  <div className="space-y-4 overflow-y-auto overscroll-contain">
                    <div className="flex items-center justify-between border-b border-[var(--ls-divider)] pb-3">
                      <LokSunoLogo compact />
                      <IconButton
                        ref={closeButtonRef}
                        label="Close menu"
                        size="sm"
                        variant="ghost"
                        onClick={() => setMobileMenuOpen(false)}
                        icon={<X size={16} strokeWidth={DEFAULT_ICON_STROKE} />}
                      />
                    </div>
                    <nav aria-label={t('publicNav.mobileAria')} className="space-y-0.5">
                      {[{ href: '/', label: 'Home' }, ...PUBLIC_NAV].map((item) => {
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
                            className={`flex min-h-10 items-center rounded-[var(--ls-radius-button)] px-3 py-2 text-sm ls-transition-color ${
                              isActive
                                ? 'bg-[var(--ls-selected)] font-medium text-[var(--ls-heading)]'
                                : 'text-[var(--ls-ink-secondary)] hover:bg-[var(--ls-hover)] hover:text-[var(--ls-ink)]'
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
                          className="flex min-h-9 flex-1 items-center justify-center rounded-[var(--ls-radius-button)] border border-[var(--ls-border)] bg-[var(--ls-surface)] px-3 text-xs font-medium text-[var(--ls-ink)] hover:bg-[var(--ls-hover)]"
                        >
                          Sign in
                        </a>
                        <a
                          href="/register"
                          onClick={() => setMobileMenuOpen(false)}
                          className="flex min-h-9 flex-1 items-center justify-center rounded-[var(--ls-radius-button)] bg-[var(--ls-brand)] px-3 text-xs font-medium text-[var(--ls-on-brand)] hover:bg-[var(--ls-brand-hover)]"
                        >
                          Create account
                        </a>
                      </div>
                    ) : null}
                    <EmergencyCallButton size="sm" fullWidth />
                  </div>
                </div>
              </div>,
              document.body,
            )
          : null}
      </header>

      <main id="main-content" tabIndex={-1} className="flex flex-1 flex-col focus:outline-none">
        {children}
      </main>

      {footer ?? (
        <footer className="border-t border-[var(--ls-divider)] bg-[var(--ls-surface)] text-[var(--ls-ink)]">
          <div
            className={`mx-auto flex max-w-[1440px] flex-wrap items-center justify-between gap-4 px-4 py-4 text-xs text-[var(--ls-muted)] sm:px-6 lg:px-8 ${
              isAuthVariant ? '' : 'pb-16 sm:pb-4 lg:pr-44'
            }`}
          >
            <nav aria-label={t('publicNav.footerAria')} className="flex flex-wrap items-center gap-4 sm:gap-6">
              <a href="/policies/privacy" className="hover:text-[var(--ls-ink)] hover:underline">
                Privacy
              </a>
              <a href="/policies/terms" className="hover:text-[var(--ls-ink)] hover:underline">
                Terms of use
              </a>
              <a href="/accessibility" className="hover:text-[var(--ls-ink)] hover:underline">
                Accessibility
              </a>
              <a href="/help" className="hover:text-[var(--ls-ink)] hover:underline">
                Help
              </a>
              <a href="/admin/login" className="hover:text-[var(--ls-ink)] hover:underline">
                Admin sign-in
              </a>
            </nav>
            <div className="flex flex-wrap items-center gap-3">
              <a href="tel:112" className="font-medium text-[var(--ls-state-danger-fg)] hover:underline">
                Emergency 112
              </a>
              <span aria-hidden="true">·</span>
              <span>{t('publicNav.footerBrand')}</span>
            </div>
          </div>
        </footer>
      )}
    </div>
  )
}
