'use client'
import React, { useContext, useEffect, useRef, useState, useSyncExternalStore } from 'react'
import { navigateSpa } from '../features/ai-support/tourEngine'
import { getOfficerUserMenuItems } from '../features/officer-portal/officerNav'
import { OfficerModeSwitcher } from '../features/officer-portal/OfficerModeSwitcher'
import { useLocale } from '../i18n/localeContextState'
import { getStoredAvatar, subscribeAvatarUpdates } from '../services/avatarStorage'
import { StaffScopeContext } from '../services/staffScopeContext'
import { EmergencyCallButton } from './EmergencyCallButton'
import { LanguageSelector } from './LanguageSelector'
import { LokSunoLogo, LokSunoMark, LokSunoWordmark } from './LokSunoLogo'
import { NavIconActivity } from './NavIcons'
import { useFocusTrap } from './ui/useFocusTrap'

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
  fluid?: boolean
  lockedViewport?: boolean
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
  menuToggleLabel,
  userLabel,
  showEmergencyCall = false,
  showLanguageAndA11y = true,
  onSignOut,
  signOutLabel,
  helpHref = '/help',
  helpLabel,
  mainRef,
  bannerContent,
  fluid = true,
  lockedViewport = false,
  children,
}) => {
  const { t, tDynamic } = useLocale()
  const resolvedMenuToggleLabel =
    menuToggleLabel ?? tDynamic('officerNav.toggleMenu', undefined, 'Toggle navigation menu')
  const resolvedSignOutLabel =
    signOutLabel ?? tDynamic('officerNav.signOut', undefined, 'Sign out')
  const resolvedHelpLabel =
    helpLabel ?? tDynamic('officerNav.helpAndSupport', undefined, 'Help & Support')
  const staffScope = useContext(StaffScopeContext)
  const hydrated = useSyncExternalStore(
    () => () => {},
    () => true,
    () => false,
  )
  const isStaff = hydrated && /^\/(officer|admin)(\/|$)/.test(window.location.pathname)
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false)
  const [sidebarPinnedOverride, setSidebarPinnedOverride] = useState<boolean | null>(null)
  const storedSidebarPinned = hydrated
    ? (() => {
        try {
          return window.localStorage.getItem('loksuno_sidebar_collapsed') !== 'true'
        } catch {
          return true
        }
      })()
    : true
  const sidebarPinned = sidebarPinnedOverride ?? storedSidebarPinned
  const setSidebarPinned = (next: boolean | ((prev: boolean) => boolean)) => {
    setSidebarPinnedOverride((prev) => {
      const current = prev ?? storedSidebarPinned
      return typeof next === 'function' ? next(current) : next
    })
  }
  const [sidebarHovered, setSidebarHovered] = useState(false)
  const [sidebarKeyboardFocus, setSidebarKeyboardFocus] = useState(false)
  const sidebarCollapsed = isStaff ? !sidebarHovered && !sidebarKeyboardFocus : !sidebarPinned
  const avatarScopeKey = staffScope?.actorUserId || userLabel || null
  const [userMenuOpen, setUserMenuOpen] = useState(false)
  const [avatarUrl, setAvatarUrl] = useState<string | null>(() => getStoredAvatar(avatarScopeKey))
  const userMenuRef = useRef<HTMLDivElement | null>(null)
  const mobileUserMenuRef = useRef<HTMLDivElement | null>(null)
  const mobileDrawerRef = useRef<HTMLElement | null>(null)
  const mobileCloseBtnRef = useRef<HTMLButtonElement | null>(null)

  useFocusTrap({
    open: mobileMenuOpen,
    containerRef: mobileDrawerRef,
    onEscape: () => setMobileMenuOpen(false),
    initialFocusRef: mobileCloseBtnRef,
    returnFocusOnClose: true,
  })

  useEffect(() => {
    let active = true
    void Promise.resolve().then(() => {
      if (active) setAvatarUrl(getStoredAvatar(avatarScopeKey))
    })
    const unsub = subscribeAvatarUpdates(setAvatarUrl, avatarScopeKey)
    return () => {
      active = false
      unsub()
    }
  }, [avatarScopeKey])

  const toggleDesktopSidebar = () => {
    setSidebarPinned((pinned) => {
      const next = !pinned
      if (typeof window !== 'undefined') {
        try {
          window.localStorage.setItem('loksuno_sidebar_collapsed', String(!next))
        } catch {
          // ignore storage errors
        }
      }
      return next
    })
  }
  const isOfficerWorkspace =
    workspaceLabel.toUpperCase().includes('OFFICER') ||
    workspaceLabel.toUpperCase().includes('AGENTIC')
  const effectiveNavItems: WorkspaceNavItem[] = (() => {
    if (!isOfficerWorkspace || !staffScope?.isAdmin) return navItems
    const next = [...navItems]
    const currentPath = typeof window !== 'undefined' ? window.location.pathname : ''
    if (!next.some((item) => item.id === 'agent_ops')) {
      next.push({
        id: 'agent_ops',
        label: tDynamic('officerNav.agentOps', undefined, 'Agent Ops'),
        href: '/officer/ai/operations',
        active: currentPath.startsWith('/officer/ai/operations'),
        icon: React.createElement(NavIconActivity),
      })
    }
    return next
  })()

  const effectiveUserMenuItems =
    userMenuItems.length > 0
      ? userMenuItems
      : workspaceLabel.toUpperCase().includes('OFFICER')
        ? getOfficerUserMenuItems(tDynamic)
        : []

  useEffect(() => {
    if (!userMenuOpen) return
    const handleOutsideClick = (e: MouseEvent) => {
      const target = e.target as Node
      const insideDesktop = userMenuRef.current?.contains(target) ?? false
      const insideMobile = mobileUserMenuRef.current?.contains(target) ?? false
      if (!insideDesktop && !insideMobile) {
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
    const baseCls = `group relative flex min-h-[44px] w-full items-center rounded-[var(--ls-radius-control)] text-left text-sm transition-colors duration-[var(--ls-duration-hover)] ease-[var(--ls-ease-standard)] ${
      collapsed
        ? 'justify-center px-0 py-2 border-l-[3px]'
        : 'justify-between gap-2.5 px-3 py-2 border-l-[3px]'
    } ${
      item.active
        ? 'border-[var(--ls-brand)] bg-[var(--ls-selected)] font-semibold text-[var(--ls-ink)]'
        : 'border-transparent font-medium text-[var(--ls-ink-secondary)] hover:bg-[var(--ls-hover)] hover:text-[var(--ls-ink)]'
    }`
    const content = (
      <>
        <span className={`flex min-w-0 items-center ${collapsed ? 'justify-center' : 'gap-2.5'}`}>
          {item.icon ? (
            <span
              className={`flex shrink-0 items-center justify-center ${
                item.active ? 'text-[var(--ls-brand)]' : 'text-[var(--ls-muted)] group-hover:text-[var(--ls-ink)]'
              } ${collapsed ? '[&>svg]:h-5 [&>svg]:w-5' : '[&>svg]:h-[18px] [&>svg]:w-[18px]'}`}
            >
              {item.icon}
            </span>
          ) : collapsed && isStaff ? (
            <span aria-hidden="true" className="grid h-5 w-5 place-items-center font-semibold">
              {item.label.trim().slice(0, 1)}
            </span>
          ) : null}
          <span className={collapsed ? 'sr-only' : isStaff ? 'truncate motion-safe:transition-transform motion-safe:duration-150 motion-safe:group-hover:translate-x-1' : 'truncate'}>{item.label}</span>
        </span>
        {!collapsed && item.badge !== undefined && (
          <span
            className={`ml-2 rounded-[var(--ls-radius-full)] border px-2 py-0.5 text-xs ls-tabular ${
              item.active
                ? 'border-[var(--ls-state-info-border)] bg-[var(--ls-surface)] text-[var(--ls-brand)]'
                : 'border-[var(--ls-divider)] bg-[var(--ls-surface)] text-[var(--ls-muted)]'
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
              (item.href.startsWith('/officer') ||
                item.href.startsWith('/admin') ||
                item.href.startsWith('/portal')) &&
              !e.metaKey &&
              !e.ctrlKey &&
              !e.shiftKey &&
              !e.altKey &&
              e.button === 0
            ) {
              e.preventDefault()
              navigateSpa(item.href)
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

  const renderUtilityControls = (menuRef: React.RefObject<HTMLDivElement | null>) => (
    <div className="flex min-w-0 flex-wrap items-center justify-end gap-2 sm:gap-2.5">
      {isOfficerWorkspace && <OfficerModeSwitcher compact />}
      {showEmergencyCall && (
        <div className="hidden sm:block">
          <EmergencyCallButton size="sm" variant="outline" />
        </div>
      )}
      {showLanguageAndA11y && <LanguageSelector compact />}
      {(userLabel || effectiveUserMenuItems.length > 0 || onSignOut) && (
        <div ref={menuRef} className="relative">
          <button
            type="button"
            onClick={() => setUserMenuOpen((prev) => !prev)}
            aria-haspopup="menu"
            aria-expanded={userMenuOpen}
            aria-label={t('common.userMenuAria')}
            title={userLabel || t('common.userLabel')}
            className="inline-flex h-8 w-8 shrink-0 items-center justify-center overflow-hidden rounded-full bg-[var(--ls-brand)] text-[11px] font-semibold text-[var(--ls-on-brand)] ring-1 ring-[var(--ls-divider)] transition-transform hover:scale-105 hover:bg-[var(--ls-brand-hover)]"
          >
            {avatarUrl ? (
              <img src={avatarUrl} alt="" className="h-full w-full object-cover" />
            ) : (
              getInitials(userLabel)
            )}
          </button>

          {userMenuOpen && (
            <div
              role="menu"
              aria-label={t('common.userOptionsAria')}
              style={{ boxShadow: 'var(--ls-shadow-popover)' }}
              className="absolute right-0 z-50 mt-2 w-56 rounded-[var(--ls-radius-panel)] border border-[var(--ls-divider)] bg-[var(--ls-surface)] py-1.5 text-[var(--ls-ink)]"
            >
              {userLabel && (
                <div className="border-b border-[var(--ls-divider)] px-3.5 py-2">
                  <p className="text-[11px] font-medium text-[var(--ls-muted)]">
                    {tDynamic('officerNav.signedInAs', undefined, 'Signed in as')}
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
                    onClick={(e) => {
                      setUserMenuOpen(false)
                      if (
                        item.href &&
                        (item.href.startsWith('/officer') ||
                          item.href.startsWith('/admin') ||
                          item.href.startsWith('/portal')) &&
                        !e.metaKey &&
                        !e.ctrlKey &&
                        !e.shiftKey &&
                        !e.altKey &&
                        e.button === 0
                      ) {
                        e.preventDefault()
                        navigateSpa(item.href)
                      }
                    }}
                    className="flex items-center gap-2.5 px-3.5 py-2 text-sm text-[var(--ls-ink)] hover:bg-[var(--ls-hover)]"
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
                    className="flex w-full items-center gap-2.5 px-3.5 py-2 text-left text-sm text-[var(--ls-ink)] hover:bg-[var(--ls-hover)]"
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
                    <span>{resolvedSignOutLabel}</span>
                  </button>
                </div>
              )}
            </div>
          )}
        </div>
      )}
    </div>
  )

  return (
    <div className="flex min-h-screen min-w-0 max-w-full flex-col overflow-x-hidden bg-[var(--ls-canvas)] text-[var(--ls-ink)] lg:h-screen lg:supports-[height:100dvh]:h-dvh lg:overflow-hidden print:h-auto print:overflow-visible">
      {/* Mobile / Tablet Masthead only (desktop top navbar removed; brand & options live inside sidebar + title row) */}
      <header className="sticky top-0 z-30 shrink-0 border-b border-[var(--ls-divider)] bg-[var(--ls-surface)] lg:hidden">
        <div className="flex min-h-14 flex-wrap items-center justify-between gap-2 px-3 py-2 sm:flex-nowrap sm:gap-3 sm:px-6">
          <div className="flex items-center gap-3">
            <button
              type="button"
              onClick={() => setMobileMenuOpen((prev) => !prev)}
              aria-expanded={mobileMenuOpen}
              aria-label={resolvedMenuToggleLabel}
              className="inline-flex h-10 w-10 items-center justify-center rounded-[var(--ls-radius-control)] border border-[var(--ls-divider)] bg-[var(--ls-surface)] text-[var(--ls-ink)] transition-colors duration-[var(--ls-duration-hover)] hover:bg-[var(--ls-hover)]"
            >
              <svg viewBox="0 0 24 24" className="h-5 w-5" fill="none" stroke="currentColor" strokeWidth={2}>
                <path strokeLinecap="round" strokeLinejoin="round" d="M4 6h16M4 12h16M4 18h16" />
              </svg>
            </button>
            <a href="/" className="focus:outline-none">
              <LokSunoLogo />
            </a>
          </div>
          {renderUtilityControls(mobileUserMenuRef)}
        </div>
      </header>

      <div className="flex min-h-[calc(100vh-3.6rem)] min-w-0 max-w-full flex-1 overflow-x-hidden lg:min-h-screen lg:supports-[height:100dvh]:min-h-0">
        {/* Staff navigation uses the Aceternity hover rail. */}
        <aside
          aria-label={workspaceLabel}
          onPointerEnter={isStaff ? (event) => {
            if (event.pointerType !== 'touch') setSidebarHovered(true)
          } : undefined}
          onPointerLeave={isStaff ? () => setSidebarHovered(false) : undefined}
          onFocusCapture={isStaff ? (event) => {
            if (event.target.matches(':focus-visible')) setSidebarKeyboardFocus(true)
          } : undefined}
          onBlurCapture={isStaff ? (event) => {
            if (!event.currentTarget.contains(event.relatedTarget)) setSidebarKeyboardFocus(false)
          } : undefined}
          className={`hidden shrink-0 flex-col justify-between border-r border-[var(--ls-divider)] bg-[var(--ls-surface-subtle)] py-4 text-[var(--ls-ink)] transition-[width] duration-[var(--ls-duration-sidebar)] ease-[var(--ls-ease-standard)] lg:flex lg:h-full lg:overflow-hidden ${
            sidebarCollapsed ? 'w-[60px] px-1.5' : isStaff ? 'w-[300px] px-4' : 'w-60 px-3'
          } ${isStaff ? 'motion-reduce:transition-none' : ''}`}
        >
          <div className="flex min-h-0 flex-1 flex-col gap-3">
            <div
              className={`flex shrink-0 border-b border-[var(--ls-divider)] pb-3 ${
                sidebarCollapsed
                  ? 'flex-col items-center gap-2 px-1'
                  : 'items-center justify-between gap-2 px-2'
              }`}
            >
              <a
                href="/"
                title={`LokSuno — ${tDynamic('brand.redressalSubtitle', undefined, 'Citizen Grievance Redressal')} (${workspaceLabel})`}
                aria-label={`LokSuno — ${tDynamic('brand.redressalSubtitle', undefined, 'Citizen Grievance Redressal')}`}
                className="inline-flex min-w-0 items-center gap-2.5 focus:outline-none"
              >
                <LokSunoMark size={isStaff && !sidebarCollapsed ? 'md' : 'sm'} />
                {!sidebarCollapsed && <LokSunoWordmark size={isStaff ? 'md' : 'sm'} />}
              </a>
              {!isStaff && (
                <button
                  type="button"
                  onClick={toggleDesktopSidebar}
                  aria-label={
                    !sidebarPinned
                      ? tDynamic('officerNav.expandSidebar', undefined, 'Expand sidebar')
                      : tDynamic('officerNav.collapseSidebar', undefined, 'Collapse sidebar')
                  }
                  aria-expanded={!sidebarCollapsed}
                  title={
                    !sidebarPinned
                      ? tDynamic('officerNav.openSidebar', undefined, 'Open sidebar')
                      : tDynamic('officerNav.closeSidebar', undefined, 'Close sidebar')
                  }
                  className="inline-flex h-9 w-9 shrink-0 items-center justify-center rounded-[var(--ls-radius-control)] border border-[var(--ls-divider)] bg-[var(--ls-surface)] text-[var(--ls-ink-secondary)] transition-colors duration-[var(--ls-duration-hover)] hover:bg-[var(--ls-hover)] hover:text-[var(--ls-ink)]"
                >
                  <svg
                    viewBox="0 0 24 24"
                    className={`h-4 w-4 transition-transform duration-200 motion-reduce:transition-none ${!sidebarPinned ? 'rotate-180' : ''}`}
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
              )}
            </div>
            <div className="min-h-0 flex-1 space-y-4 overflow-y-auto pr-0.5">
              <nav aria-label={navAriaLabel ?? workspaceLabel} className="space-y-1">
                {effectiveNavItems.map((item) => renderSidebarItem(item, false, sidebarCollapsed))}
              </nav>
              {extraNavItems.length > 0 && (
                <div className="space-y-1 border-t border-[var(--ls-border)] pt-3">
                  {extraNavItems.map((item) => renderSidebarItem(item, false, sidebarCollapsed))}
                </div>
              )}
            </div>
          </div>

          <div className="shrink-0 space-y-1 border-t border-[var(--ls-divider)] pt-3">
            <a
              href={helpHref}
              title={sidebarCollapsed ? resolvedHelpLabel : undefined}
              className={`group flex w-full items-center rounded-[var(--ls-radius-control)] border-l-[3px] border-transparent text-sm font-medium text-[var(--ls-ink-secondary)] transition-colors duration-[var(--ls-duration-hover)] hover:bg-[var(--ls-hover)] hover:text-[var(--ls-ink)] ${
                sidebarCollapsed ? 'justify-center px-0 py-2' : 'gap-2.5 px-3 py-2'
              }`}
            >
              <svg
                viewBox="0 0 24 24"
                className={`shrink-0 text-[var(--ls-muted)] group-hover:text-[var(--ls-ink)] ${
                  sidebarCollapsed ? 'h-5 w-5' : 'h-[18px] w-[18px]'
                }`}
                fill="none"
                stroke="currentColor"
                strokeWidth={1.5}
                strokeLinecap="round"
                strokeLinejoin="round"
                aria-hidden="true"
              >
                <circle cx="12" cy="12" r="9" />
                <path d="M9.1 9a3 3 0 0 1 5.8 1c0 2-3 3-3 3" />
                <line x1="12" y1="17" x2="12.01" y2="17" />
              </svg>
              <span className={sidebarCollapsed ? 'sr-only' : ''}>{resolvedHelpLabel}</span>
            </a>
          </div>
        </aside>

        {/* Tablet / Mobile Slide-over Drawer */}
        {mobileMenuOpen && (
          <div className="fixed inset-0 z-40 flex lg:hidden" role="dialog" aria-modal="true" aria-label={workspaceLabel}>
            <div
              className="fixed inset-0 bg-black/45"
              onClick={() => setMobileMenuOpen(false)}
              aria-hidden="true"
            />
            <aside
              ref={mobileDrawerRef}
              className={`relative z-50 flex flex-col justify-between border-r border-[var(--ls-divider)] bg-[var(--ls-surface-subtle)] text-[var(--ls-ink)] shadow-xl ${
                isStaff
                  ? 'w-full p-6 sm:p-10 motion-safe:animate-[ls-sidebar-enter_300ms_ease-in-out]'
                  : 'w-64 max-w-[82vw] px-3 py-5'
              }`}
            >
              <div className="space-y-4 overflow-y-auto">
                <div className="flex items-center justify-between border-b border-[var(--ls-divider)] px-2 pb-3">
                  <LokSunoLogo compact />
                  <button
                    ref={mobileCloseBtnRef}
                    type="button"
                    onClick={() => setMobileMenuOpen(false)}
                    className="rounded-[var(--ls-radius-control)] border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-2.5 py-1 text-xs font-medium text-[var(--ls-ink)] hover:bg-[var(--ls-hover)]"
                  >
                    {t('common.close')}
                  </button>
                </div>
                <p className="px-3 text-xs font-semibold text-[var(--ls-muted)]">
                  {workspaceLabel}
                </p>
                <nav className="space-y-1">
                  {effectiveNavItems.map((item) => renderSidebarItem(item, true))}
                </nav>
                {extraNavItems.length > 0 && (
                  <div className="space-y-1 border-t border-[var(--ls-divider)] pt-3">
                    {extraNavItems.map((item) => renderSidebarItem(item, true))}
                  </div>
                )}
              </div>
              <div className="space-y-2 border-t border-[var(--ls-divider)] pt-4">
                {showEmergencyCall && <EmergencyCallButton size="sm" fullWidth />}
                <a
                  href={helpHref}
                  className="flex w-full items-center rounded-[var(--ls-radius-control)] px-3 py-2 text-sm font-medium text-[var(--ls-ink)] hover:bg-[var(--ls-hover)]"
                >
                  {resolvedHelpLabel}
                </a>
                {onSignOut && (
                  <button
                    type="button"
                    onClick={() => {
                      setMobileMenuOpen(false)
                      onSignOut()
                    }}
                    className="flex w-full items-center justify-center rounded-[var(--ls-radius-control)] bg-[var(--ls-brand)] px-3 py-2 text-sm font-medium text-[var(--ls-on-brand)] hover:bg-[var(--ls-brand-hover)]"
                  >
                    {resolvedSignOutLabel}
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
          className={`ls-workspace-pattern-bg min-w-0 max-w-full flex-1 overflow-x-hidden px-4 py-4 pb-20 focus:outline-none sm:px-6 lg:min-h-0 lg:px-6 print:overflow-visible ${
            lockedViewport
              ? 'lg:flex lg:flex-col lg:overflow-hidden lg:pb-4'
              : 'pb-24 lg:overflow-y-auto lg:pb-10'
          }`}
        >
          <div
            className={`${fluid ? 'w-full' : 'mx-auto max-w-[1360px]'} min-w-0 ${
              lockedViewport ? 'flex min-h-0 flex-1 flex-col gap-3' : 'space-y-5'
            }`}
          >
            {bannerContent}

            {(breadcrumb || title || headerAction) ? (
              <div className="flex shrink-0 flex-wrap items-start justify-between gap-3 border-b border-[var(--ls-divider)] pb-3 lg:flex-nowrap">
                <div className="min-w-0 flex-1">
                  {breadcrumb && (
                    <p className="text-sm font-medium text-[var(--ls-brand)]">
                      {breadcrumb}
                    </p>
                  )}
                  {title && (
                    <h1 className="ls-serif mt-0.5 text-[28px] font-bold leading-tight tracking-tight text-[var(--ls-ink)] sm:text-[32px]">
                      {title}
                    </h1>
                  )}
                  {subtitle && (
                    <p className="mt-0.5 line-clamp-1 text-sm text-[var(--ls-muted)]">{subtitle}</p>
                  )}
                </div>
                <div className="flex shrink-0 flex-wrap items-center justify-end gap-2.5 lg:flex-nowrap lg:pt-1">
                  {headerAction && <div className="shrink-0">{headerAction}</div>}
                  <div className="hidden shrink-0 lg:flex lg:items-center">{renderUtilityControls(userMenuRef)}</div>
                </div>
              </div>
            ) : (
              <div className="hidden shrink-0 items-center justify-end lg:flex">
                {renderUtilityControls(userMenuRef)}
              </div>
            )}

            {lockedViewport ? (
              <div className="flex min-h-0 flex-1 flex-col">{children}</div>
            ) : (
              children
            )}
          </div>
        </main>
      </div>
    </div>
  )
}
