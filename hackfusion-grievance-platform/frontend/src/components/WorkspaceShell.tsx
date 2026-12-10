import React, { useEffect, useRef, useState } from 'react'
import { getOfficerUserMenuItems } from '../features/officer-portal/officerNav'
import { useLocale } from '../i18n/localeContextState'
import { getStoredAvatar, subscribeAvatarUpdates } from '../services/avatarStorage'
import { AccessibilityDialog } from './AccessibilityDialog'
import { EmergencyCallButton } from './EmergencyCallButton'
import { LanguageSelector } from './LanguageSelector'
import { LokSunoLogo } from './LokSunoLogo'
import { NandedSkylineArtwork } from './NandedSkylineArtwork'

export interface WorkspaceNavItem {
  id: string
  label: string
  href?: string
  onClick?: () => void
  active?: boolean
  badge?: string | number
  icon?: React.ReactNode
}

export interface WorkspaceShellProps {
  workspaceLabel: string
  breadcrumb?: string
  title?: string
  subtitle?: string
  headerAction?: React.ReactNode
  navItems: WorkspaceNavItem[]
  extraNavItems?: WorkspaceNavItem[]
  userMenuItems?: WorkspaceNavItem[]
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
  userMenuItems = [],
  navAriaLabel,
  menuToggleLabel = 'Toggle navigation menu',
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
  const { t } = useLocale()
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false)
  const [sidebarCollapsed, setSidebarCollapsed] = useState<boolean>(() => {
    if (typeof window === 'undefined') return false
    try {
      return window.localStorage.getItem('loksuno_sidebar_collapsed') === 'true'
    } catch {
      return false
    }
  })
  const [userMenuOpen, setUserMenuOpen] = useState(false)
  const [avatarUrl, setAvatarUrl] = useState<string | null>(() => getStoredAvatar())
  const userMenuRef = useRef<HTMLDivElement | null>(null)

  useEffect(() => {
    return subscribeAvatarUpdates(setAvatarUrl)
  }, [])

  const toggleDesktopSidebar = () => {
    setSidebarCollapsed((prev) => {
      const next = !prev
      if (typeof window !== 'undefined') {
        try {
          window.localStorage.setItem('loksuno_sidebar_collapsed', String(next))
        } catch {
          // ignore storage errors
        }
      }
      return next
    })
  }
  const effectiveUserMenuItems =
    userMenuItems.length > 0
      ? userMenuItems
      : workspaceLabel.toUpperCase().includes('OFFICER')
        ? getOfficerUserMenuItems()
        : []

  useEffect(() => {
    if (!userMenuOpen) return
    const handleOutsideClick = (e: MouseEvent) => {
      if (userMenuRef.current && !userMenuRef.current.contains(e.target as Node)) {
        setUserMenuOpen(false)
      }
    }
    const handleEscape = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        setUserMenuOpen(false)
      }
    }
    document.addEventListener('mousedown', handleOutsideClick)
    document.addEventListener('keydown', handleEscape)
    return () => {
      document.removeEventListener('mousedown', handleOutsideClick)
      document.removeEventListener('keydown', handleEscape)
    }
  }, [userMenuOpen])

  const renderSidebarItem = (item: WorkspaceNavItem, closeDrawer = false, collapsed = false) => {
    const baseCls = `group relative flex w-full items-center rounded-md text-left text-sm font-medium transition-all duration-150 ${
      collapsed
        ? 'justify-center px-0 py-2.5 border-l-4'
        : 'justify-between gap-2.5 px-3 py-2 border-l-4'
    } ${
      item.active
        ? 'border-[#fca311] bg-[var(--ls-brand-800)] text-white shadow-xs'
        : `border-transparent text-[var(--ls-ink)] hover:bg-[#14213d]/10 hover:text-[var(--ls-brand-800)] ${
            collapsed ? '' : 'hover:translate-x-0.5'
          }`
    }`
    const content = (
      <>
        <span className={`flex min-w-0 items-center ${collapsed ? 'justify-center' : 'gap-2.5'}`}>
          {item.icon ? (
            <span
              className={`flex shrink-0 items-center justify-center opacity-90 transition-transform duration-150 group-hover:scale-110 ${
                collapsed ? '[&>svg]:h-[22px] [&>svg]:w-[22px]' : '[&>svg]:h-5 [&>svg]:w-5'
              }`}
            >
              {item.icon}
            </span>
          ) : null}
          <span className={collapsed ? 'sr-only' : 'truncate'}>{item.label}</span>
        </span>
        {!collapsed && item.badge !== undefined && (
          <span
            className={`ml-2 rounded-full px-2 py-0.5 text-xs tabular-nums ${
              item.active ? 'bg-white/20 text-white' : 'bg-white text-[var(--ls-ink)] border border-[var(--ls-border)]'
            }`}
          >
            {item.badge}
          </span>
        )}
      </>
    )

    if (item.href && !item.onClick) {
      return (
        <a
          key={item.id}
          href={item.href}
          title={collapsed ? item.label : undefined}
          data-support-target={`citizen.nav.${item.id}`}
          aria-current={item.active ? 'page' : undefined}
          onClick={(e) => {
            if (closeDrawer) setMobileMenuOpen(false)
            if (
              item.href &&
              item.href.startsWith('/officer') &&
              !e.metaKey &&
              !e.ctrlKey &&
              !e.shiftKey &&
              !e.altKey &&
              e.button === 0
            ) {
              e.preventDefault()
              if (window.location.pathname !== item.href) {
                window.history.pushState({}, '', item.href)
                window.dispatchEvent(new PopStateEvent('popstate'))
              }
            }
          }}
          className={baseCls}
        >
          {content}
        </a>
      )
    }
    return (
      <button
        key={item.id}
        type="button"
        title={collapsed ? item.label : undefined}
        data-support-target={`citizen.nav.${item.id}`}
        aria-current={item.active ? 'page' : undefined}
        onClick={() => {
          item.onClick?.()
          if (closeDrawer) setMobileMenuOpen(false)
        }}
        className={baseCls}
      >
        {content}
      </button>
    )
  }

  return (
    <div className="flex min-h-screen flex-col bg-[var(--ls-canvas)] text-[var(--ls-ink)] lg:h-screen lg:overflow-hidden print:h-auto print:overflow-visible">
      {/* Top Masthead */}
      <header className="sticky top-0 z-30 shrink-0 border-b-2 border-[var(--ls-border-strong)] bg-[var(--ls-surface)] lg:static">
        <div className="flex min-h-16 items-center justify-between gap-3 px-4 py-2 sm:px-6">
          <div className="flex items-center gap-3">
            <button
              type="button"
              onClick={() => setMobileMenuOpen((prev) => !prev)}
              aria-expanded={mobileMenuOpen}
              aria-label={menuToggleLabel}
              className="inline-flex h-10 w-10 items-center justify-center rounded-md border border-[var(--ls-border)] text-[var(--ls-ink)] hover:bg-[var(--ls-brand-50)] lg:hidden"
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
            <div className="hidden xl:block">
              <NandedSkylineArtwork variant="compact" className="h-9 w-auto opacity-75" />
            </div>
            {showEmergencyCall && (
              <div className="hidden sm:block">
                <EmergencyCallButton size="sm" variant="outline" />
              </div>
            )}
            {showLanguageAndA11y && (
              <>
                <LanguageSelector compact />
                <AccessibilityDialog />
              </>
            )}
            {(userLabel || effectiveUserMenuItems.length > 0 || onSignOut) && (
              <div ref={userMenuRef} className="relative">
                <button
                  type="button"
                  onClick={() => setUserMenuOpen((prev) => !prev)}
                  aria-haspopup="menu"
                  aria-expanded={userMenuOpen}
                  aria-label={t('common.userMenuAria')}
                  className="inline-flex h-9 items-center gap-2 rounded-md border border-[var(--ls-border)] bg-white px-2.5 text-sm font-medium text-[var(--ls-ink)] shadow-2xs transition hover:border-[#fca311] hover:bg-[var(--ls-brand-50)]"
                >
                  <span className="inline-flex h-6 w-6 shrink-0 items-center justify-center overflow-hidden rounded-full bg-[var(--ls-brand-800)] text-[11px] font-bold text-white">
                    {avatarUrl ? (
                      <img src={avatarUrl} alt="" className="h-full w-full object-cover" />
                    ) : (
                      getInitials(userLabel)
                    )}
                  </span>
                  <span className="hidden sm:inline">{t('common.userLabel')}</span>
                  <svg viewBox="0 0 20 20" className="h-4 w-4 text-[var(--ls-muted)]" fill="currentColor" aria-hidden="true">
                    <path
                      fillRule="evenodd"
                      d="M5.23 7.21a.75.75 0 0 1 1.06.02L10 11.168l3.71-3.938a.75.75 0 1 1 1.08 1.04l-4.25 4.5a.75.75 0 0 1-1.08 0l-4.25-4.5a.75.75 0 0 1 .02-1.06Z"
                      clipRule="evenodd"
                    />
                  </svg>
                </button>

                {userMenuOpen && (
                  <div
                    role="menu"
                    aria-label={t('common.userOptionsAria')}
                    className="absolute right-0 mt-2 w-56 rounded-lg border border-[var(--ls-border)] bg-white py-1.5 shadow-lg z-50"
                  >
                    {userLabel && (
                      <div className="border-b border-[var(--ls-border)] px-3.5 py-2">
                        <p className="text-[11px] font-semibold uppercase tracking-wider text-[var(--ls-muted)]">
                          Signed in as
                        </p>
                        <p className="truncate text-xs font-semibold text-[var(--ls-ink)]">
                          {userLabel}
                        </p>
                      </div>
                    )}

                    {effectiveUserMenuItems.map((item) =>
                      item.href ? (
                        <a
                          key={item.id}
                          href={item.href}
                          role="menuitem"
                          onClick={() => setUserMenuOpen(false)}
                          className="flex items-center gap-2.5 px-3.5 py-2 text-sm text-[var(--ls-ink)] hover:bg-[var(--ls-brand-100)] hover:text-[var(--ls-brand-800)]"
                        >
                          {item.icon ? <span className="shrink-0">{item.icon}</span> : null}
                          <span>{item.label}</span>
                        </a>
                      ) : (
                        <button
                          key={item.id}
                          type="button"
                          role="menuitem"
                          onClick={() => {
                            setUserMenuOpen(false)
                            item.onClick?.()
                          }}
                          className="flex w-full items-center gap-2.5 px-3.5 py-2 text-left text-sm text-[var(--ls-ink)] hover:bg-[var(--ls-brand-100)] hover:text-[var(--ls-brand-800)]"
                        >
                          {item.icon ? <span className="shrink-0">{item.icon}</span> : null}
                          <span>{item.label}</span>
                        </button>
                      ),
                    )}

                    {onSignOut && (
                      <div className={effectiveUserMenuItems.length > 0 ? 'mt-1 border-t border-[var(--ls-border)] pt-1' : ''}>
                        <button
                          type="button"
                          role="menuitem"
                          onClick={() => {
                            setUserMenuOpen(false)
                            onSignOut()
                          }}
                          className="flex w-full items-center gap-2.5 px-3.5 py-2 text-left text-sm font-medium text-[var(--ls-danger)] hover:bg-red-50"
                        >
                          <svg viewBox="0 0 24 24" className="h-4 w-4 shrink-0" fill="none" stroke="currentColor" strokeWidth={1.75} strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                            <path d="M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4" />
                            <polyline points="16 17 21 12 16 7" />
                            <line x1="21" y1="12" x2="9" y2="12" />
                          </svg>
                          <span>{signOutLabel}</span>
                        </button>
                      </div>
                    )}
                  </div>
                )}
              </div>
            )}
          </div>
        </div>
      </header>

      <div className="flex min-h-[calc(100vh-4.1rem)] flex-1 lg:min-h-0">
        {/* Desktop Sidebar (Collapsible 248px <-> 72px, Public Ledger Paper Rail) */}
        <aside
          aria-label={workspaceLabel}
          className={`hidden shrink-0 flex-col justify-between border-r border-[var(--ls-border)] bg-[var(--ls-surface-paper)] py-5 text-[var(--ls-ink)] transition-all duration-200 lg:flex lg:h-full lg:overflow-hidden ${
            sidebarCollapsed ? 'w-[72px] px-2' : 'w-62 px-3'
          }`}
        >
          <div className="flex min-h-0 flex-1 flex-col gap-4">
            <div
              className={`flex shrink-0 items-start border-b border-[var(--ls-border)] pb-2.5 ${
                sidebarCollapsed ? 'justify-center px-1' : 'justify-between gap-2 px-3'
              }`}
            >
              {!sidebarCollapsed && (
                <div className="min-w-0">
                  <p className="truncate text-[11px] font-bold uppercase tracking-widest text-[var(--ls-ink)]">
                    {workspaceLabel}
                  </p>
                  <p className="mt-0.5 truncate text-[11px] text-[var(--ls-muted)]">
                    {'Nanded Municipal Corporation'}
                  </p>
                </div>
              )}
              <button
                type="button"
                onClick={toggleDesktopSidebar}
                aria-label={sidebarCollapsed ? 'Expand sidebar' : 'Collapse sidebar'}
                aria-expanded={!sidebarCollapsed}
                title={sidebarCollapsed ? 'Open sidebar' : 'Close sidebar'}
                className="inline-flex h-7 w-7 shrink-0 items-center justify-center rounded-md border border-[var(--ls-border)] bg-white text-[var(--ls-ink)] shadow-2xs transition-all duration-150 hover:bg-[#14213d] hover:text-white"
              >
                <svg
                  viewBox="0 0 24 24"
                  className={`h-4 w-4 transition-transform duration-200 ${sidebarCollapsed ? 'rotate-180' : ''}`}
                  fill="none"
                  stroke="currentColor"
                  strokeWidth={2}
                  strokeLinecap="round"
                  strokeLinejoin="round"
                  aria-hidden="true"
                >
                  <polyline points="15 18 9 12 15 6" />
                </svg>
              </button>
            </div>
            <div className="min-h-0 flex-1 space-y-4 overflow-y-auto pr-0.5">
              <nav aria-label={navAriaLabel ?? workspaceLabel} className="space-y-1">
                {navItems.map((item) => renderSidebarItem(item, false, sidebarCollapsed))}
              </nav>
              {extraNavItems.length > 0 && (
                <div className="space-y-1 border-t border-[var(--ls-border)] pt-3">
                  {extraNavItems.map((item) => renderSidebarItem(item, false, sidebarCollapsed))}
                </div>
              )}
            </div>
          </div>

          <div className="shrink-0 space-y-1.5 border-t border-[var(--ls-border)] pt-4">
            <a
              href={helpHref}
              title={sidebarCollapsed ? helpLabel : undefined}
              className={`group flex w-full items-center rounded-md border-l-4 border-transparent text-sm font-medium text-[var(--ls-ink)] transition-all duration-150 hover:bg-[#14213d]/10 hover:text-[var(--ls-brand-800)] ${
                sidebarCollapsed ? 'justify-center px-0 py-2.5' : 'gap-2.5 px-3 py-2 hover:translate-x-0.5'
              }`}
            >
              <svg
                viewBox="0 0 24 24"
                className={`shrink-0 transition-transform duration-150 group-hover:scale-110 ${
                  sidebarCollapsed ? 'h-[22px] w-[22px]' : 'h-5 w-5'
                }`}
                fill="none"
                stroke="currentColor"
                strokeWidth={1.75}
                strokeLinecap="round"
                strokeLinejoin="round"
                aria-hidden="true"
              >
                <circle cx="12" cy="12" r="9" />
                <path d="M9.1 9a3 3 0 0 1 5.8 1c0 2-3 3-3 3" />
                <line x1="12" y1="17" x2="12.01" y2="17" />
              </svg>
              <span className={sidebarCollapsed ? 'sr-only' : ''}>{helpLabel}</span>
            </a>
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
            <aside className="relative z-50 flex w-64 max-w-[82vw] flex-col justify-between border-r border-[var(--ls-border)] bg-[var(--ls-surface-paper)] px-3 py-5 text-[var(--ls-ink)] shadow-xl">
              <div className="space-y-4 overflow-y-auto">
                <div className="flex items-center justify-between border-b border-[var(--ls-border)] px-2 pb-3">
                  <LokSunoLogo compact />
                  <button
                    type="button"
                    onClick={() => setMobileMenuOpen(false)}
                    className="rounded-md border border-[var(--ls-border)] bg-white px-2.5 py-1 text-xs font-medium text-[var(--ls-ink)] hover:bg-[var(--ls-brand-50)]"
                  >
                    {'Close'}
                  </button>
                </div>
                <p className="px-3 text-[11px] font-bold uppercase tracking-widest text-[var(--ls-muted)]">
                  {workspaceLabel}
                </p>
                <nav className="space-y-1">
                  {navItems.map((item) => renderSidebarItem(item, true))}
                </nav>
                {extraNavItems.length > 0 && (
                  <div className="space-y-1 border-t border-[var(--ls-border)] pt-3">
                    {extraNavItems.map((item) => renderSidebarItem(item, true))}
                  </div>
                )}
              </div>
              <div className="space-y-2 border-t border-[var(--ls-border)] pt-4">
                {showEmergencyCall && <EmergencyCallButton size="sm" fullWidth />}
                <a
                  href={helpHref}
                  className="flex w-full items-center rounded-md px-3 py-2 text-sm font-medium text-[var(--ls-ink)] hover:bg-[var(--ls-brand-100)]"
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
                    className="flex w-full items-center justify-center rounded-md bg-[var(--ls-brand-800)] px-3 py-2 text-sm font-semibold text-white hover:bg-[var(--ls-brand-700)]"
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
          className="ls-workspace-pattern-bg min-w-0 flex-1 px-4 py-6 pb-24 focus:outline-none sm:px-6 lg:min-h-0 lg:overflow-y-auto lg:px-8 lg:pb-10 print:overflow-visible"
        >
          <div className="mx-auto max-w-[1360px] space-y-6">
            {bannerContent}

            {(breadcrumb || title || headerAction) && (
              <div className="flex flex-wrap items-start justify-between gap-4 rounded-xl border border-[var(--ls-border)] bg-white/95 px-5 py-4 shadow-xs backdrop-blur-sm">
                <div className="min-w-0">
                  {breadcrumb && (
                    <p className="text-[11px] font-bold uppercase tracking-wider text-[var(--ls-brand-800)]">
                      {breadcrumb}
                    </p>
                  )}
                  {title && (
                    <h1 className="ls-serif mt-0.5 text-2xl font-bold tracking-tight text-[var(--ls-ink)] sm:text-[30px]">
                      {title}
                    </h1>
                  )}
                  {subtitle && (
                    <p className="mt-1 text-sm text-[var(--ls-muted)]">{subtitle}</p>
                  )}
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
