import React, { useContext, useEffect, useMemo, useRef, useState } from 'react'
import {
  ChevronRight,
  CircleHelp,
  LogOut,
  Menu,
  PanelLeftClose,
  PanelLeftOpen,
  Search,
  X,
} from 'lucide-react'
import { getOfficerUserMenuItems } from '../features/officer-portal/officerNav'
import { OfficerModeSwitcher } from '../features/officer-portal/OfficerModeSwitcher'
import { useLocale } from '../i18n/localeContextState'
import { getStoredAvatar, subscribeAvatarUpdates } from '../services/avatarStorage'
import { StaffScopeContext } from '../services/staffScopeContext'
import { EmergencyCallButton } from './EmergencyCallButton'
import { DEFAULT_ICON_STROKE } from './icons/iconSizes'
import { LanguageSelector } from './LanguageSelector'
import { LokSunoLogo, LokSunoMark, LokSunoWordmark } from './LokSunoLogo'
import { NavIconActivity } from './NavIcons'
import { ThemeToggle } from './ThemeToggle'
import { Button, IconButton } from './ui/Button'
import { useFocusTrap } from './ui/useFocusTrap'
import { WorkspaceCommandPalette, type CommandPaletteItem } from './WorkspaceCommandPalette'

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

function isMacPlatform(): boolean {
  if (typeof navigator === 'undefined') return false
  return /mac|iphone|ipad|ipod/i.test(navigator.platform || navigator.userAgent)
}

function renderBreadcrumb(raw: string): React.ReactNode {
  const parts = raw.split(/\s*(?:\/|›|>)\s*/).filter(Boolean)
  if (parts.length <= 1) {
    return (
      <p className="text-[13px] font-medium text-[var(--ls-muted)]">
        {raw}
      </p>
    )
  }
  return (
    <nav aria-label="Breadcrumb" className="flex flex-wrap items-center gap-1 text-[13px]">
      {parts.map((part, idx) => {
        const isLast = idx === parts.length - 1
        return (
          <React.Fragment key={`${part}-${idx}`}>
            {idx > 0 && (
              <ChevronRight
                size={13}
                strokeWidth={DEFAULT_ICON_STROKE}
                aria-hidden="true"
                className="shrink-0 text-[var(--ls-muted)]"
              />
            )}
            <span
              aria-current={isLast ? 'page' : undefined}
              className={
                isLast
                  ? 'font-medium text-[var(--ls-ink)]'
                  : 'text-[var(--ls-muted)]'
              }
            >
              {part}
            </span>
          </React.Fragment>
        )
      })}
    </nav>
  )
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
  const isStaff =
    typeof window !== 'undefined' && /^\/(officer|admin)(\/|$)/.test(window.location.pathname)
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false)
  const [commandOpen, setCommandOpen] = useState(false)
  const [sidebarPinned, setSidebarPinned] = useState(() => {
    if (typeof window === 'undefined') return true
    try {
      return window.localStorage.getItem('loksuno_sidebar_collapsed') !== 'true'
    } catch {
      return true
    }
  })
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
  const shortcutLabel = useMemo(() => (isMacPlatform() ? '⌘K' : 'Ctrl K'), [])

  useFocusTrap({
    open: mobileMenuOpen,
    containerRef: mobileDrawerRef,
    onEscape: () => setMobileMenuOpen(false),
    initialFocusRef: mobileCloseBtnRef,
    returnFocusOnClose: true,
  })

  // Global Ctrl+K / Cmd+K navigation command palette
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k' && !e.shiftKey && !e.altKey) {
        e.preventDefault()
        setCommandOpen((prev) => !prev)
      }
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [])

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

  const effectiveNavItems: WorkspaceNavItem[] = useMemo(() => {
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
  }, [isOfficerWorkspace, navItems, staffScope?.isAdmin, tDynamic])

  const effectiveUserMenuItems = useMemo(
    () =>
      userMenuItems.length > 0
        ? userMenuItems
        : workspaceLabel.toUpperCase().includes('OFFICER')
          ? getOfficerUserMenuItems(tDynamic)
          : [],
    [tDynamic, userMenuItems, workspaceLabel],
  )

  const commandItems: CommandPaletteItem[] = useMemo(() => {
    const out: CommandPaletteItem[] = []
    for (const item of effectiveNavItems) {
      out.push({ ...item, group: workspaceLabel })
    }
    for (const item of extraNavItems) {
      out.push({ ...item, group: 'Tools' })
    }
    for (const item of effectiveUserMenuItems) {
      out.push({ ...item, group: 'Account' })
    }
    return out
  }, [effectiveNavItems, effectiveUserMenuItems, extraNavItems, workspaceLabel])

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

  const navigateInternal = (href: string, e: React.MouseEvent<HTMLAnchorElement>) => {
    if (
      (href.startsWith('/officer') || href.startsWith('/admin') || href.startsWith('/portal')) &&
      !e.metaKey &&
      !e.ctrlKey &&
      !e.shiftKey &&
      !e.altKey &&
      e.button === 0
    ) {
      e.preventDefault()
      const currentFull = `${window.location.pathname}${window.location.search}`
      if (currentFull !== href) {
        window.history.pushState({}, '', href)
        window.dispatchEvent(new PopStateEvent('popstate'))
      }
    }
  }

  const renderSidebarItem = (item: WorkspaceNavItem, closeDrawer = false, collapsed = false) => {
    const baseCls = `group relative flex min-h-9 w-full items-center rounded-[var(--ls-radius-button)] text-left text-sm ls-transition-color ${
      collapsed ? 'justify-center px-0 py-2' : 'justify-between gap-2.5 px-2.5 py-2'
    } ${
      item.active
        ? 'bg-[var(--ls-selected)] font-medium text-[var(--ls-heading)]'
        : 'font-normal text-[var(--ls-ink-secondary)] hover:bg-[var(--ls-hover)] hover:text-[var(--ls-ink)]'
    }`

    const content = (
      <>
        <span className={`flex min-w-0 items-center ${collapsed ? 'justify-center' : 'gap-2.5'}`}>
          {item.icon ? (
            <span
              className={`flex shrink-0 items-center justify-center ${
                item.active
                  ? 'text-[var(--ls-heading)]'
                  : 'text-[var(--ls-muted)] group-hover:text-[var(--ls-ink)]'
              } ${collapsed ? '[&>svg]:h-[19px] [&>svg]:w-[19px]' : '[&>svg]:h-[18px] [&>svg]:w-[18px]'}`}
            >
              {item.icon}
            </span>
          ) : collapsed && isStaff ? (
            <span aria-hidden="true" className="grid h-5 w-5 place-items-center text-xs font-semibold">
              {item.label.trim().slice(0, 1)}
            </span>
          ) : null}
          <span className={collapsed ? 'sr-only' : 'truncate'}>{item.label}</span>
        </span>
        {!collapsed && item.badge !== undefined && (
          <span
            className={`ml-2 rounded-[var(--ls-radius-badge)] border px-1.5 py-0.5 text-[11px] font-medium ls-tabular ${
              item.active
                ? 'border-[var(--ls-border-strong)] bg-[var(--ls-surface)] text-[var(--ls-ink)]'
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
            if (item.href) navigateInternal(item.href, e)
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

  const renderUtilityControls = (menuRef: React.RefObject<HTMLDivElement | null>, includeSearch = false) => (
    <div className="flex min-w-0 flex-wrap items-center justify-end gap-2">
      {includeSearch && (
        <button
          type="button"
          onClick={() => setCommandOpen(true)}
          aria-label="Search navigation"
          className="hidden h-8 min-w-[180px] items-center justify-between gap-2 rounded-[var(--ls-radius-button)] border border-[var(--ls-border)] bg-[var(--ls-surface)] px-2.5 text-xs text-[var(--ls-muted)] ls-transition-color hover:border-[var(--ls-border-strong)] hover:text-[var(--ls-ink)] xl:inline-flex"
        >
          <span className="inline-flex items-center gap-1.5">
            <Search size={13} strokeWidth={DEFAULT_ICON_STROKE} aria-hidden="true" className="shrink-0" />
            <span>Search…</span>
          </span>
          <kbd className="rounded border border-[var(--ls-divider)] bg-[var(--ls-surface-subtle)] px-1.5 py-0.5 font-mono text-[10px] text-[var(--ls-muted)]">
            {shortcutLabel}
          </kbd>
        </button>
      )}
      {isOfficerWorkspace && <OfficerModeSwitcher compact />}
      {showEmergencyCall && (
        <div className="hidden sm:block">
          <EmergencyCallButton size="sm" variant="outline" />
        </div>
      )}
      {showLanguageAndA11y && <LanguageSelector compact />}
      <ThemeToggle />
      {(userLabel || effectiveUserMenuItems.length > 0 || onSignOut) && (
        <div ref={menuRef} className="relative">
          <button
            type="button"
            onClick={() => setUserMenuOpen((prev) => !prev)}
            aria-haspopup="menu"
            aria-expanded={userMenuOpen}
            aria-label={t('common.userMenuAria')}
            title={userLabel || t('common.userLabel')}
            className="inline-flex h-8 w-8 shrink-0 items-center justify-center overflow-hidden rounded-full border border-[var(--ls-border)] bg-[var(--ls-surface-subtle)] text-[11px] font-semibold text-[var(--ls-heading)] ls-transition-color hover:border-[var(--ls-border-strong)] hover:bg-[var(--ls-hover)]"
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
              className="ls-overlay-enter absolute right-0 z-50 mt-2 w-60 rounded-[var(--ls-radius-dropdown)] border border-[var(--ls-border)] bg-[var(--ls-surface-elevated)] p-1 text-[var(--ls-ink)]"
            >
              {userLabel && (
                <div className="mb-1 border-b border-[var(--ls-divider)] px-2.5 py-2">
                  <p className="text-[11px] text-[var(--ls-muted)]">
                    {tDynamic('officerNav.signedInAs', undefined, 'Signed in as')}
                  </p>
                  <p className="truncate text-xs font-medium text-[var(--ls-heading)]">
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
                      if (item.href) navigateInternal(item.href, e)
                    }}
                    className="flex items-center gap-2.5 rounded-[var(--ls-radius-xs)] px-2.5 py-2 text-sm text-[var(--ls-ink)] ls-transition-color hover:bg-[var(--ls-hover)]"
                  >
                    {item.icon ? <span className="shrink-0 text-[var(--ls-muted)]">{item.icon}</span> : null}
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
                    className="flex w-full items-center gap-2.5 rounded-[var(--ls-radius-xs)] px-2.5 py-2 text-left text-sm text-[var(--ls-ink)] ls-transition-color hover:bg-[var(--ls-hover)]"
                  >
                    {item.icon ? <span className="shrink-0 text-[var(--ls-muted)]">{item.icon}</span> : null}
                    <span>{item.label}</span>
                  </button>
                ),
              )}

              <ThemeToggle variant="menu-item" onToggle={() => setUserMenuOpen(false)} />

              {onSignOut && (
                <div className="mt-1 border-t border-[var(--ls-divider)] pt-1">
                  <button
                    type="button"
                    role="menuitem"
                    onClick={() => {
                      setUserMenuOpen(false)
                      onSignOut()
                    }}
                    className="flex w-full items-center gap-2.5 rounded-[var(--ls-radius-xs)] px-2.5 py-2 text-left text-sm font-medium text-[var(--ls-state-danger-fg)] ls-transition-color hover:bg-[var(--ls-state-danger-bg)]"
                  >
                    <LogOut size={16} strokeWidth={DEFAULT_ICON_STROKE} aria-hidden="true" className="shrink-0" />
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
      {/* Mobile / Tablet Masthead (single <header> landmark for accessibility) */}
      <header className="sticky top-0 z-30 shrink-0 border-b border-[var(--ls-divider)] bg-[var(--ls-surface)] lg:hidden">
        <div className="flex min-h-14 items-center justify-between gap-2 px-3 py-2 sm:gap-3 sm:px-6">
          <div className="flex items-center gap-2.5">
            <IconButton
              label={resolvedMenuToggleLabel}
              variant="outline"
              size="md"
              aria-expanded={mobileMenuOpen}
              onClick={() => setMobileMenuOpen((prev) => !prev)}
              icon={<Menu size={18} strokeWidth={DEFAULT_ICON_STROKE} />}
            />
            <a href="/" className="focus-visible:outline focus-visible:outline-2 focus-visible:outline-[var(--ls-focus-ring)] rounded">
              <LokSunoLogo compact />
            </a>
          </div>
          {renderUtilityControls(mobileUserMenuRef, false)}
        </div>
      </header>

      <div className="flex min-h-[calc(100vh-3.5rem)] min-w-0 max-w-full flex-1 overflow-x-hidden lg:min-h-0">
        {/* Desktop Sidebar (Geist monochrome surface + staff hover rail preserving w-[60px]/w-[300px]) */}
        <aside
          aria-label={workspaceLabel}
          onPointerEnter={
            isStaff
              ? (event) => {
                  if (event.pointerType !== 'touch') setSidebarHovered(true)
                }
              : undefined
          }
          onPointerLeave={isStaff ? () => setSidebarHovered(false) : undefined}
          onFocusCapture={
            isStaff
              ? (event) => {
                  if (event.target.matches(':focus-visible')) setSidebarKeyboardFocus(true)
                }
              : undefined
          }
          onBlurCapture={
            isStaff
              ? (event) => {
                  if (!event.currentTarget.contains(event.relatedTarget)) {
                    setSidebarKeyboardFocus(false)
                  }
                }
              : undefined
          }
          className={`hidden shrink-0 flex-col justify-between border-r border-[var(--ls-divider)] bg-[var(--ls-surface)] py-3 text-[var(--ls-ink)] transition-[width] duration-[var(--ls-duration-sidebar)] ease-[var(--ls-ease-standard)] lg:flex lg:h-full lg:overflow-hidden ${
            sidebarCollapsed ? 'w-[60px] px-1.5' : isStaff ? 'w-[300px] px-3' : 'w-[248px] px-3'
          } ${isStaff ? 'motion-reduce:transition-none' : ''}`}
        >
          <div className="flex min-h-0 flex-1 flex-col gap-3">
            <div
              className={`flex shrink-0 border-b border-[var(--ls-divider)] pb-3 ${
                sidebarCollapsed
                  ? 'flex-col items-center gap-2 px-1'
                  : 'items-center justify-between gap-2 px-1.5'
              }`}
            >
              <a
                href="/"
                title={`LokSuno — ${tDynamic('brand.redressalSubtitle', undefined, 'Citizen Grievance Redressal')} (${workspaceLabel})`}
                aria-label={`LokSuno — ${tDynamic('brand.redressalSubtitle', undefined, 'Citizen Grievance Redressal')}`}
                className="inline-flex min-w-0 items-center gap-2.5 rounded focus-visible:outline focus-visible:outline-2 focus-visible:outline-[var(--ls-focus-ring)]"
              >
                <LokSunoMark size="sm" />
                {!sidebarCollapsed && <LokSunoWordmark size="sm" />}
              </a>
              {!isStaff && (
                <IconButton
                  size="sm"
                  variant="ghost"
                  onClick={toggleDesktopSidebar}
                  aria-expanded={!sidebarCollapsed}
                  label={
                    !sidebarPinned
                      ? tDynamic('officerNav.expandSidebar', undefined, 'Expand sidebar')
                      : tDynamic('officerNav.collapseSidebar', undefined, 'Collapse sidebar')
                  }
                  icon={
                    sidebarPinned ? (
                      <PanelLeftClose size={16} strokeWidth={DEFAULT_ICON_STROKE} />
                    ) : (
                      <PanelLeftOpen size={16} strokeWidth={DEFAULT_ICON_STROKE} />
                    )
                  }
                />
              )}
            </div>

            <div className="min-h-0 flex-1 space-y-4 overflow-y-auto pr-0.5">
              {!sidebarCollapsed && (
                <p className="px-2.5 text-[11px] font-medium text-[var(--ls-muted)] truncate">
                  {workspaceLabel}
                </p>
              )}
              <nav aria-label={navAriaLabel ?? workspaceLabel} className="space-y-0.5">
                {effectiveNavItems.map((item) => renderSidebarItem(item, false, sidebarCollapsed))}
              </nav>
              {extraNavItems.length > 0 && (
                <div className="space-y-0.5 border-t border-[var(--ls-divider)] pt-3">
                  {extraNavItems.map((item) => renderSidebarItem(item, false, sidebarCollapsed))}
                </div>
              )}
            </div>
          </div>

          <div className="shrink-0 space-y-0.5 border-t border-[var(--ls-divider)] pt-3">
            <a
              href={helpHref}
              title={sidebarCollapsed ? resolvedHelpLabel : undefined}
              className={`group flex min-h-9 w-full items-center rounded-[var(--ls-radius-button)] text-sm font-normal text-[var(--ls-ink-secondary)] ls-transition-color hover:bg-[var(--ls-hover)] hover:text-[var(--ls-ink)] ${
                sidebarCollapsed ? 'justify-center px-0 py-2' : 'gap-2.5 px-2.5 py-2'
              }`}
            >
              <CircleHelp
                size={sidebarCollapsed ? 19 : 18}
                strokeWidth={DEFAULT_ICON_STROKE}
                aria-hidden="true"
                className="shrink-0 text-[var(--ls-muted)] group-hover:text-[var(--ls-ink)]"
              />
              <span className={sidebarCollapsed ? 'sr-only' : ''}>{resolvedHelpLabel}</span>
            </a>
          </div>
        </aside>

        {/* Tablet / Mobile Slide-over Drawer */}
        {mobileMenuOpen && (
          <div className="fixed inset-0 z-40 flex lg:hidden" role="dialog" aria-modal="true" aria-label={workspaceLabel}>
            <div
              className="fixed inset-0 bg-black/50"
              onClick={() => setMobileMenuOpen(false)}
              aria-hidden="true"
            />
            <aside
              ref={mobileDrawerRef}
              style={{ boxShadow: 'var(--ls-shadow-dialog)' }}
              className="relative z-50 flex w-[min(300px,88vw)] flex-col justify-between border-r border-[var(--ls-border)] bg-[var(--ls-surface-elevated)] text-[var(--ls-ink)]"
            >
              <div className="flex min-h-0 flex-1 flex-col overflow-y-auto overscroll-contain p-3.5">
                <div className="flex items-center justify-between border-b border-[var(--ls-divider)] px-1 pb-3">
                  <LokSunoLogo compact />
                  <IconButton
                    ref={mobileCloseBtnRef}
                    label={t('common.close')}
                    size="sm"
                    variant="ghost"
                    onClick={() => setMobileMenuOpen(false)}
                    icon={<X size={16} strokeWidth={DEFAULT_ICON_STROKE} />}
                  />
                </div>
                <p className="mt-3 px-2.5 text-[11px] font-medium text-[var(--ls-muted)]">
                  {workspaceLabel}
                </p>
                <nav className="mt-1.5 space-y-0.5">
                  {effectiveNavItems.map((item) => renderSidebarItem(item, true))}
                </nav>
                {extraNavItems.length > 0 && (
                  <div className="mt-3 space-y-0.5 border-t border-[var(--ls-divider)] pt-3">
                    {extraNavItems.map((item) => renderSidebarItem(item, true))}
                  </div>
                )}
              </div>
              <div className="space-y-2 border-t border-[var(--ls-divider)] p-3.5">
                {showEmergencyCall && <EmergencyCallButton size="sm" fullWidth />}
                <a
                  href={helpHref}
                  className="flex min-h-9 w-full items-center gap-2.5 rounded-[var(--ls-radius-button)] px-2.5 py-2 text-sm text-[var(--ls-ink-secondary)] ls-transition-color hover:bg-[var(--ls-hover)] hover:text-[var(--ls-ink)]"
                >
                  <CircleHelp size={18} strokeWidth={DEFAULT_ICON_STROKE} aria-hidden="true" className="shrink-0" />
                  <span>{resolvedHelpLabel}</span>
                </a>
                {onSignOut && (
                  <Button
                    variant="secondary"
                    fullWidth
                    leadingIcon={<LogOut size={15} strokeWidth={DEFAULT_ICON_STROKE} />}
                    onClick={() => {
                      setMobileMenuOpen(false)
                      onSignOut()
                    }}
                  >
                    {resolvedSignOutLabel}
                  </Button>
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
          className={`ls-workspace-pattern-bg min-w-0 max-w-full flex-1 overflow-x-hidden px-4 py-5 pb-20 focus:outline-none sm:px-6 lg:min-h-0 lg:px-8 print:overflow-visible ${
            lockedViewport
              ? 'lg:flex lg:flex-col lg:overflow-hidden lg:pb-4'
              : 'pb-24 lg:overflow-y-auto lg:pb-10'
          }`}
        >
          <div
            className={`${fluid ? 'w-full' : 'mx-auto max-w-[1360px]'} min-w-0 ${
              lockedViewport ? 'flex min-h-0 flex-1 flex-col gap-4' : 'space-y-6'
            }`}
          >
            {bannerContent}

            {(breadcrumb || title || headerAction) ? (
              <div className="flex shrink-0 flex-wrap items-start justify-between gap-3 border-b border-[var(--ls-divider)] pb-4 lg:flex-nowrap">
                <div className="min-w-0 flex-1">
                  {breadcrumb && renderBreadcrumb(breadcrumb)}
                  {title && (
                    <h1 className="ls-page-title mt-0.5">
                      {title}
                    </h1>
                  )}
                  {subtitle && (
                    <p className="mt-1 line-clamp-2 text-sm text-[var(--ls-ink-secondary)]">{subtitle}</p>
                  )}
                </div>
                <div className="flex shrink-0 flex-wrap items-center justify-end gap-2 lg:flex-nowrap lg:pt-0.5">
                  {headerAction && <div className="shrink-0">{headerAction}</div>}
                  <div className="hidden shrink-0 lg:flex lg:items-center">
                    {renderUtilityControls(userMenuRef, true)}
                  </div>
                </div>
              </div>
            ) : (
              <div className="hidden shrink-0 items-center justify-end border-b border-[var(--ls-divider)] pb-3 lg:flex">
                {renderUtilityControls(userMenuRef, true)}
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

      <WorkspaceCommandPalette
        open={commandOpen}
        onClose={() => setCommandOpen(false)}
        items={commandItems}
      />
    </div>
  )
}
