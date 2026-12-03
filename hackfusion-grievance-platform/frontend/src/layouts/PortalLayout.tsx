import React, { useEffect, useRef } from 'react'
import { WorkspaceShell, type WorkspaceNavItem } from '../components/WorkspaceShell'
import { getCitizenPortalIcon } from '../features/citizen-portal/citizenNav'
import { useLocale } from '../i18n/localeContextState'
import type { PortalRoute } from '../types/citizen'

interface PortalLayoutProps {
  activeRoute: PortalRoute
  showNavigation: boolean
  onNavigate: (route: PortalRoute) => void
  onSignOut: () => void
  routeAnnouncement?: string
  routeChangeCount?: number
  userLabel?: string | null
  children: React.ReactNode
}

export const PortalLayout: React.FC<PortalLayoutProps> = ({
  activeRoute,
  showNavigation,
  onNavigate,
  onSignOut,
  routeAnnouncement = '',
  routeChangeCount = 0,
  userLabel,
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

  const navItems: WorkspaceNavItem[] = showNavigation
    ? [
        {
          id: 'dashboard',
          label: t('nav.dashboard'),
          active: activeRoute === 'dashboard',
          onClick: () => onNavigate('dashboard'),
          icon: getCitizenPortalIcon('dashboard'),
        },
        {
          id: 'new_grievance',
          label: t('nav.newGrievance'),
          active: activeRoute === 'new_grievance',
          onClick: () => onNavigate('new_grievance'),
          icon: getCitizenPortalIcon('new_grievance'),
        },
        {
          id: 'my_grievances',
          label: t('nav.myGrievances'),
          active: activeRoute === 'my_grievances' || activeRoute === 'grievance_detail',
          onClick: () => onNavigate('my_grievances'),
          icon: getCitizenPortalIcon('my_grievances'),
        },
      ]
    : []

  const extraNavItems: WorkspaceNavItem[] = showNavigation
    ? [
        {
          id: 'assistant',
          label: 'AI Assistant',
          active: activeRoute === 'assistant',
          onClick: () => onNavigate('assistant'),
          icon: getCitizenPortalIcon('assistant'),
        },
        {
          id: 'citizen_map',
          label: 'Map View',
          active: activeRoute === 'citizen_map',
          onClick: () => onNavigate('citizen_map'),
          icon: getCitizenPortalIcon('citizen_map'),
        },
      ]
    : []

  const userMenuItems: WorkspaceNavItem[] = showNavigation
    ? [
        {
          id: 'profile',
          label: t('nav.profile'),
          active: activeRoute === 'profile',
          onClick: () => onNavigate('profile'),
          icon: getCitizenPortalIcon('profile'),
        },
        {
          id: 'settings',
          label: 'Settings',
          href: '/citizen/settings',
          icon: getCitizenPortalIcon('settings'),
        },
      ]
    : []

  const bannerContent = (
    <>
      <a
        href="#main-content"
        className="sr-only focus:not-sr-only focus:fixed focus:left-4 focus:top-4 focus:z-50 focus:rounded focus:bg-[var(--ls-brand-800)] focus:px-3 focus:py-2 focus:text-xs focus:font-medium focus:text-white"
      >
        {t('nav.skipToContent')}
      </a>

      <p role="status" aria-live="polite" className="sr-only">
        {routeAnnouncement}
      </p>

      {preferenceError ? (
        <div
          role="alert"
          className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-red-300 bg-[#FDECEC] px-4 py-2.5 text-xs text-red-900"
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
          className="rounded-md border border-[var(--ls-border)] bg-[var(--ls-surface)] px-3.5 py-2 text-xs text-[var(--ls-muted)]"
        >
          {googleTranslateUnavailable
            ? t('languageSelector.googleTranslateUnavailable')
            : t('languageSelector.googleTranslateActive')}
        </p>
      ) : null}
    </>
  )

  return (
    <WorkspaceShell
      workspaceLabel="CITIZEN WORKSPACE"
      navAriaLabel={showNavigation ? t('nav.ariaLabel') : undefined}
      navItems={navItems}
      extraNavItems={extraNavItems}
      userMenuItems={userMenuItems}
      userLabel={userLabel}
      showEmergencyCall={true}
      onSignOut={onSignOut}
      signOutLabel={t('nav.signOut')}
      helpHref="/help"
      mainRef={mainRef}
      bannerContent={bannerContent}
    >
      {children}
    </WorkspaceShell>
  )
}
