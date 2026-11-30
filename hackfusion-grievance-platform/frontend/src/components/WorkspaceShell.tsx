import React, { useState } from 'react'
import { AccessibilityDialog } from './AccessibilityDialog'
import { EmergencyCallButton } from './EmergencyCallButton'
import { LanguageSelector } from './LanguageSelector'
import { LokSunoLogo } from './LokSunoLogo'

export interface WorkspaceNavItem {
  id: string
  label: string
  href?: string
  onClick?: () => void
  active?: boolean
  badge?: string | number
}

export interface WorkspaceShellProps {
  workspaceLabel: string
  breadcrumb?: string
  title?: string
  subtitle?: string
  headerAction?: React.ReactNode
  navItems: WorkspaceNavItem[]
  extraNavItems?: WorkspaceNavItem[]
  navAriaLabel?: string
  menuToggleLabel?: string
  signOutInNav?: boolean
  topNavItems?: WorkspaceNavItem[]
  bottomNavItems?: WorkspaceNavItem[]
  userLabel?: string | null
  showEmergencyCall?: boolean
  showLanguageAndA11y?: boolean
  onSignOut?: () => void
  signOutLabel?: string
  helpHref?: string
  helpLabel?: string
  mainRef?: React.RefObject<HTMLElement | null>
  bannerContent?: React.ReactNode
  children: React.ReactNode
}

function getInitials(label?: string | null): string {
  if (!label) return 'LS'
  const cleaned = label.split('@')[0].trim()
  const parts = cleaned.split(/[\s._-]+/).filter(Boolean)
  if (parts.length >= 2) {
    return `${parts[0][0]}${parts[1][0]}`.toUpperCase()
  }
  return cleaned.slice(0, 2).toUpperCase() || 'LS'
}

export const WorkspaceShell: React.FC<WorkspaceShellProps> = ({
  workspaceLabel,
  breadcrumb,
  title,
  subtitle,
  headerAction,
  navItems,
  extraNavItems = [],
  navAriaLabel,
  menuToggleLabel = 'Toggle navigation menu',
  signOutInNav = false,
  userLabel,
  showEmergencyCall = false,
  showLanguageAndA11y = true,
  onSignOut,
  signOutLabel = 'Sign out',
  helpHref = '/help',
  helpLabel = 'Help & Support',
  mainRef,
  bannerContent,
  children,
}) => {
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false)

  const renderSidebarItem = (item: WorkspaceNavItem, closeDrawer = false) => {
    const baseCls = `flex w-full items-center justify-between rounded-lg px-3 py-2.5 text-left text-sm font-medium transition-colors ${
      item.active
        ? 'bg-[var(--ls-brand-700)] text-white'
        : 'text-emerald-100/85 hover:bg-[var(--ls-brand-800)] hover:text-white'
    }`
    if (item.href && !item.onClick) {
      return (
        <a
          key={item.id}
          href={item.href}
          aria-current={item.active ? 'page' : undefined}
          onClick={() => {
            if (closeDrawer) setMobileMenuOpen(false)
          }}
          className={baseCls}
        >
          <span className="truncate">{item.label}</span>
          {item.badge !== undefined && (
            <span className="ml-2 rounded-full bg-white/15 px-2 py-0.5 text-xs tabular-nums">
              {item.badge}
            </span>
          )}
        </a>
      )
    }
    return (
      <button
        key={item.id}
        type="button"
        aria-current={item.active ? 'page' : undefined}
        onClick={() => {
          item.onClick?.()
          if (closeDrawer) setMobileMenuOpen(false)
        }}
        className={baseCls}
      >
        <span className="truncate">{item.label}</span>
        {item.badge !== undefined && (
          <span className="ml-2 rounded-full bg-white/15 px-2 py-0.5 text-xs tabular-nums">
            {item.badge}
          </span>
        )}
      </button>
    )
  }

  return (
    <div className="min-h-screen bg-[var(--ls-canvas)] text-[var(--ls-ink)]">
      {/* Top Header */}
      <header className="sticky top-0 z-30 border-b border-[var(--ls-border)] bg-[var(--ls-surface)]">
        <div className="flex h-16 items-center justify-between gap-3 px-4 sm:px-6">
          <div className="flex items-center gap-3">
            <button
              type="button"
              onClick={() => setMobileMenuOpen((prev) => !prev)}
              aria-expanded={mobileMenuOpen}
              aria-label={menuToggleLabel}
              className="inline-flex h-10 w-10 items-center justify-center rounded-lg border border-[var(--ls-border)] text-[var(--ls-ink)] hover:bg-[var(--ls-brand-50)] lg:hidden"
            >
              <svg viewBox="0 0 24 24" className="h-5 w-5" fill="none" stroke="currentColor" strokeWidth={2}>
                <path strokeLinecap="round" strokeLinejoin="round" d="M4 6h16M4 12h16M4 18h16" />
              </svg>
            </button>
            <a href="/" className="focus:outline-none">
              <LokSunoLogo />
            </a>
          </div>

          <div className="flex items-center gap-2">
            {showEmergencyCall && (
              <div className="hidden sm:block">
                <EmergencyCallButton size="sm" />
              </div>
            )}
            {showLanguageAndA11y && (
              <>
                <LanguageSelector compact />
                <AccessibilityDialog />
              </>
            )}
            {userLabel && (
              <span
                title={userLabel}
                className="hidden h-9 w-9 items-center justify-center rounded-full bg-[var(--ls-brand-100)] text-xs font-bold text-[var(--ls-brand-900)] sm:inline-flex"
              >
                {getInitials(userLabel)}
              </span>
            )}
          </div>
        </div>
      </header>

      <div className="flex min-h-[calc(100vh-4rem)]">
        {/* Desktop Sidebar (248px) */}
        <aside
          aria-label={workspaceLabel}
          className="hidden w-62 shrink-0 flex-col justify-between bg-[var(--ls-brand-900)] px-3 py-5 text-white lg:flex"
        >
          <div className="space-y-4">
            <p className="px-3 text-[11px] font-semibold uppercase tracking-wider text-emerald-200/75">
              {workspaceLabel}
            </p>
            <nav aria-label={navAriaLabel ?? workspaceLabel} className="space-y-1">
              {navItems.map((item) => renderSidebarItem(item))}
              {signOutInNav && onSignOut && (
                <button
                  type="button"
                  onClick={onSignOut}
                  className="flex w-full items-center rounded-lg px-3 py-2.5 text-left text-sm font-medium text-emerald-100/85 hover:bg-[var(--ls-brand-800)] hover:text-white"
                >
                  {signOutLabel}
                </button>
              )}
            </nav>
            {extraNavItems.length > 0 && (
              <div className="space-y-1 border-t border-white/10 pt-3">
                {extraNavItems.map((item) => renderSidebarItem(item))}
              </div>
            )}
          </div>

          <div className="space-y-1 border-t border-white/10 pt-4">
            <a
              href={helpHref}
              className="flex w-full items-center rounded-lg px-3 py-2 text-sm font-medium text-emerald-100/85 hover:bg-[var(--ls-brand-800)] hover:text-white"
            >
              {helpLabel}
            </a>
            {!signOutInNav && onSignOut && (
              <button
                type="button"
                onClick={onSignOut}
                className="flex w-full items-center rounded-lg px-3 py-2 text-left text-sm font-medium text-emerald-100/85 hover:bg-[var(--ls-brand-800)] hover:text-white"
              >
                {signOutLabel}
              </button>
            )}
          </div>
        </aside>

        {/* Tablet / Mobile Slide-over Drawer */}
        {mobileMenuOpen && (
          <div className="fixed inset-0 z-40 flex lg:hidden" role="dialog" aria-modal="true">
            <div
              className="fixed inset-0 bg-black/40"
              onClick={() => setMobileMenuOpen(false)}
              aria-hidden="true"
            />
            <aside className="relative z-50 flex w-64 max-w-[80vw] flex-col justify-between bg-[var(--ls-brand-900)] px-3 py-5 text-white shadow-xl">
              <div className="space-y-4 overflow-y-auto">
                <div className="flex items-center justify-between px-2">
                  <LokSunoLogo compact inverted />
                  <button
                    type="button"
                    onClick={() => setMobileMenuOpen(false)}
                    className="rounded-md px-2 py-1 text-xs text-emerald-100 hover:bg-[var(--ls-brand-800)]"
                  >
                    Close
                  </button>
                </div>
                <p className="px-3 text-[11px] font-semibold uppercase tracking-wider text-emerald-200/75">
                  {workspaceLabel}
                </p>
                <nav className="space-y-1">
                  {navItems.map((item) => renderSidebarItem(item, true))}
                </nav>
              </div>
              <div className="space-y-2 border-t border-white/10 pt-4">
                {showEmergencyCall && <EmergencyCallButton size="sm" fullWidth />}
                <a
                  href={helpHref}
                  className="flex w-full items-center rounded-lg px-3 py-2 text-sm font-medium text-emerald-100/85 hover:bg-[var(--ls-brand-800)]"
                >
                  {helpLabel}
                </a>
                {onSignOut && (
                  <button
                    type="button"
                    onClick={() => {
                      setMobileMenuOpen(false)
                      onSignOut()
                    }}
                    className="flex w-full items-center rounded-lg px-3 py-2 text-left text-sm font-medium text-emerald-100/85 hover:bg-[var(--ls-brand-800)]"
                  >
                    {signOutLabel}
                  </button>
                )}
              </div>
            </aside>
          </div>
        )}

        {/* Main Content */}
        <main
          ref={mainRef}
          id="main-content"
          tabIndex={-1}
          className="min-w-0 flex-1 px-4 py-6 pb-24 focus:outline-none sm:px-6 lg:px-8 lg:pb-10"
        >
          <div className="mx-auto max-w-[1360px] space-y-6">
            {bannerContent}

            {(breadcrumb || title || headerAction) && (
              <div className="flex flex-wrap items-start justify-between gap-4">
                <div className="min-w-0">
                  {breadcrumb && (
                    <p className="text-xs font-semibold uppercase tracking-wider text-[var(--ls-brand-700)]">
                      {breadcrumb}
                    </p>
                  )}
                  {title && (
                    <h1 className="mt-1 text-2xl font-bold tracking-tight text-[var(--ls-ink)]">
                      {title}
                    </h1>
                  )}
                  {subtitle && <p className="mt-1 text-sm text-[var(--ls-muted)]">{subtitle}</p>}
                </div>
                {headerAction && <div className="shrink-0">{headerAction}</div>}
              </div>
            )}

            {children}
          </div>
        </main>
      </div>
    </div>
  )
}
