import { Component, type ErrorInfo, type ReactNode, Suspense, lazy, useEffect, useState } from 'react'
import { AccessibilityProvider } from './accessibility/AccessibilityContext'
import { OfficerRouteGuard } from './features/officer-portal/OfficerRouteGuard'
import { getOfficerNavItems } from './features/officer-portal/officerNav'
import { navigateSpa, resumePendingTour, startApprovedTour } from './features/ai-support/tourEngine'
import { ThemeProvider } from './theme/ThemeContext'

const OfficerEscalationsReviewPage = lazy(() =>
  import('./features/officer-portal/OfficerEscalationsReviewPage').then((m) => ({
    default: m.OfficerEscalationsReviewPage,
  })),
)
const AdminOperationsPage = lazy(() =>
  import('./features/admin/AdminOperationsPage').then((m) => ({ default: m.AdminOperationsPage })),
)
const AdminDashboardPage = lazy(() =>
  import('./features/admin/AdminDashboardPage').then((m) => ({ default: m.AdminDashboardPage })),
)
const AdminAiEmployeesPage = lazy(() =>
  import('./features/department-ai/AdminAiEmployeesPage').then((m) => ({
    default: m.AdminAiEmployeesPage,
  })),
)
const OfficerAiCapabilitiesPage = lazy(() =>
  import('./features/department-ai/OfficerAiCapabilitiesPage').then((m) => ({
    default: m.OfficerAiCapabilitiesPage,
  })),
)
const SupervisorOrchestrationPage = lazy(() =>
  import('./features/department-ai/SupervisorOrchestrationPage').then((m) => ({
    default: m.SupervisorOrchestrationPage,
  })),
)
const AdminLoginPage = lazy(() =>
  import('./features/admin/AdminLoginPage').then((m) => ({ default: m.AdminLoginPage })),
)
const CitizenSupportCompanion = lazy(() =>
  import('./features/ai-support/CitizenSupportCompanion').then((m) => ({
    default: m.CitizenSupportCompanion,
  })),
)
const CitizenAssistantPage = lazy(() =>
  import('./features/citizen-portal/CitizenAssistantPage').then((m) => ({
    default: m.CitizenAssistantPage,
  })),
)
const CitizenMapPage = lazy(() =>
  import('./features/citizen-portal/CitizenMapPage').then((m) => ({ default: m.CitizenMapPage })),
)
const CitizenPortal = lazy(() =>
  import('./features/citizen-portal/CitizenPortal').then((m) => ({ default: m.CitizenPortal })),
)
const CitizenSettingsPage = lazy(() =>
  import('./features/citizen-portal/CitizenSettingsPage').then((m) => ({
    default: m.CitizenSettingsPage,
  })),
)
const AuditComparisonPanel = lazy(() =>
  import('./features/officer-portal/AuditComparisonPanel').then((m) => ({
    default: m.AuditComparisonPanel,
  })),
)
const OfficerAnalyticsHubPage = lazy(() =>
  import('./features/officer-portal/OfficerAnalyticsHubPage').then((m) => ({
    default: m.OfficerAnalyticsHubPage,
  })),
)
const OfficerPriorityQueuePage = lazy(() =>
  import('./features/officer-portal/OfficerPriorityQueuePage').then((m) => ({
    default: m.OfficerPriorityQueuePage,
  })),
)
const OfficerProfileSettingsPage = lazy(() =>
  import('./features/officer-portal/OfficerProfileSettingsPage').then((m) => ({
    default: m.OfficerProfileSettingsPage,
  })),
)
const OfficerWorkQueuePage = lazy(() =>
  import('./features/officer-portal/OfficerWorkQueuePage').then((m) => ({
    default: m.OfficerWorkQueuePage,
  })),
)
const OfficerWorkloadCalendar = lazy(() =>
  import('./features/officer-portal/OfficerWorkloadCalendar').then((m) => ({
    default: m.OfficerWorkloadCalendar,
  })),
)
const OfficerWorkloadDashboard = lazy(() =>
  import('./features/officer-portal/OfficerWorkloadDashboard').then((m) => ({
    default: m.OfficerWorkloadDashboard,
  })),
)
const CitizenLoginPage = lazy(() =>
  import('./features/public/AuthPages').then((m) => ({ default: m.CitizenLoginPage })),
)
const CitizenRegisterPage = lazy(() =>
  import('./features/public/AuthPages').then((m) => ({ default: m.CitizenRegisterPage })),
)
const EmailConfirmPage = lazy(() =>
  import('./features/public/AuthPages').then((m) => ({ default: m.EmailConfirmPage })),
)
const ForgotPasswordPage = lazy(() =>
  import('./features/public/AuthPages').then((m) => ({ default: m.ForgotPasswordPage })),
)
const AccessibilityStatementPage = lazy(() =>
  import('./features/public/PolicyAndSupportPages').then((m) => ({
    default: m.AccessibilityStatementPage,
  })),
)
const HelpAndSupportPage = lazy(() =>
  import('./features/public/PolicyAndSupportPages').then((m) => ({
    default: m.HelpAndSupportPage,
  })),
)
const PrivacyPolicyPage = lazy(() =>
  import('./features/public/PolicyAndSupportPages').then((m) => ({
    default: m.PrivacyPolicyPage,
  })),
)
const TermsOfUsePage = lazy(() =>
  import('./features/public/PolicyAndSupportPages').then((m) => ({ default: m.TermsOfUsePage })),
)
const PublicTrackPage = lazy(() =>
  import('./features/public/PublicTrackPage').then((m) => ({ default: m.PublicTrackPage })),
)
const HaldenLandingPage = lazy(() =>
  import('./features/public/HaldenLandingPage').then((m) => ({ default: m.HaldenLandingPage })),
)
const ServicesDirectoryPage = lazy(() =>
  import('./features/public/ServicesDirectoryPage').then((m) => ({
    default: m.ServicesDirectoryPage,
  })),
)

const RouteLoadingFallback = () => {
  const path = typeof window !== 'undefined' ? window.location.pathname : '/'
  const isOfficer =
    path.startsWith('/officer') && path !== '/officer/profile' && path !== '/officer/settings'
  const isAssistant = path.startsWith('/assistant')
  const isMap = path.startsWith('/citizen/map')
  const officerNavItems = isOfficer ? getOfficerNavItems(path) : []
  return (
    <div
      role="status"
      aria-live="polite"
      aria-label="Loading page"
      className="min-h-screen bg-[var(--ls-canvas)] text-[var(--ls-ink)]"
    >
      <header className="relative z-30 border-b border-[var(--ls-divider)] bg-[var(--ls-surface)]">
        <div className="flex min-h-14 items-center justify-between px-4 py-2 sm:px-6">
          <span className="ls-serif text-xl font-semibold text-[var(--ls-brand)]">LokSuno</span>
        </div>
      </header>
      <div className="flex min-h-[calc(100vh-3.6rem)]">
        <aside className="hidden w-60 shrink-0 border-r border-[var(--ls-divider)] bg-[var(--ls-surface-subtle)] px-3 py-4 lg:block">
          <div className="space-y-4">
            <div className="border-b border-[var(--ls-divider)] px-2 pb-2.5">
              <p className="text-xs font-semibold text-[var(--ls-ink)]">
                {isOfficer ? 'OFFICER WORKSPACE' : 'CITIZEN WORKSPACE'}
              </p>
              <p className="mt-0.5 text-[11px] text-[var(--ls-muted)]">
                Nanded Municipal Corporation
              </p>
            </div>
            {isOfficer ? (
              <nav className="space-y-1 text-sm font-medium">
                {officerNavItems.map((item) => (
                  <div
                    key={item.id}
                    className={`rounded-[var(--ls-radius-control)] border-l-[3px] px-3 py-2 ${
                      item.active
                        ? 'border-[var(--ls-brand)] bg-[var(--ls-selected)] font-semibold text-[var(--ls-ink)]'
                        : 'border-transparent text-[var(--ls-ink-secondary)]'
                    }`}
                  >
                    {item.label}
                  </div>
                ))}
              </nav>
            ) : (
              <>
                <nav className="space-y-1 text-sm font-medium">
                  <div className="rounded-[var(--ls-radius-control)] px-3 py-2 text-[var(--ls-ink-secondary)]">Dashboard</div>
                  <div className="rounded-[var(--ls-radius-control)] px-3 py-2 text-[var(--ls-ink-secondary)]">New Grievance</div>
                  <div className="rounded-[var(--ls-radius-control)] px-3 py-2 text-[var(--ls-ink-secondary)]">My Grievances</div>
                </nav>
                <div className="space-y-1 border-t border-[var(--ls-divider)] pt-3 text-sm font-medium">
                  <div
                    className={`rounded-[var(--ls-radius-control)] border-l-[3px] px-3 py-2 ${
                      isAssistant
                        ? 'border-[var(--ls-brand)] bg-[var(--ls-selected)] font-semibold text-[var(--ls-ink)]'
                        : 'border-transparent text-[var(--ls-ink-secondary)]'
                    }`}
                  >
                    AI Assistant
                  </div>
                  <div
                    className={`rounded-[var(--ls-radius-control)] border-l-[3px] px-3 py-2 ${
                      isMap
                        ? 'border-[var(--ls-brand)] bg-[var(--ls-selected)] font-semibold text-[var(--ls-ink)]'
                        : 'border-transparent text-[var(--ls-ink-secondary)]'
                    }`}
                  >
                    Map View
                  </div>
                </div>
              </>
            )}
          </div>
        </aside>
        <main className="ls-workspace-pattern-bg min-w-0 flex-1 px-4 py-5 sm:px-6 lg:px-8">
          <div className="motion-safe:animate-pulse mx-auto max-w-[1360px] space-y-6">
            <div className="h-24 space-y-3 rounded-[var(--ls-radius-panel)] border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-6">
              <div className="h-3 w-28 rounded bg-[var(--ls-hover)]" />
              <div className="h-6 w-56 rounded bg-[var(--ls-hover)]" />
            </div>
            <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
              {[0, 1, 2, 3].map((i) => (
                <div
                  key={i}
                  className="h-28 space-y-3 rounded-[var(--ls-radius-panel)] border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-5"
                >
                  <div className="h-3 w-24 rounded bg-[var(--ls-hover)]" />
                  <div className="h-7 w-16 rounded bg-[var(--ls-selected)]" />
                </div>
              ))}
            </div>
            <div className="h-64 space-y-4 rounded-[var(--ls-radius-panel)] border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-6">
              <div className="h-5 w-48 rounded bg-[var(--ls-hover)]" />
              <div className="h-4 w-full rounded bg-[var(--ls-hover)]" />
              <div className="h-4 w-5/6 rounded bg-[var(--ls-hover)]" />
            </div>
          </div>
        </main>
      </div>
      <span className="sr-only">Loading...</span>
    </div>
  )
}

export function App() {
  const [locationUrl, setLocationUrl] = useState(() =>
    typeof window !== 'undefined' ? `${window.location.pathname}${window.location.search}` : '/',
  )

  useEffect(() => {
    if (typeof window === 'undefined') return
    const syncLocation = () => {
      setLocationUrl(`${window.location.pathname}${window.location.search}`)
    }
    const handleInternalLinkClick = (ev: MouseEvent) => {
      if (
        ev.defaultPrevented ||
        ev.button !== 0 ||
        ev.metaKey ||
        ev.ctrlKey ||
        ev.shiftKey ||
        ev.altKey
      ) {
        return
      }
      const target = ev.target as HTMLElement | null
      const anchor = target?.closest('a[href]') as HTMLAnchorElement | null
      if (!anchor) return
      if (anchor.target && anchor.target !== '_self') return
      if (anchor.hasAttribute('download')) return
      const hrefAttr = anchor.getAttribute('href')
      if (!hrefAttr || hrefAttr.startsWith('#') || hrefAttr.startsWith('mailto:') || hrefAttr.startsWith('tel:')) {
        return
      }
      try {
        const parsed = new URL(anchor.href, window.location.origin)
        if (parsed.origin !== window.location.origin) return
        if (parsed.pathname.startsWith('/api/')) return
        ev.preventDefault()
        navigateSpa(`${parsed.pathname}${parsed.search}${parsed.hash}`)
      } catch {
        // Allow browser default for malformed URLs
      }
    }
    window.addEventListener('popstate', syncLocation)
    document.addEventListener('click', handleInternalLinkClick)
    return () => {
      window.removeEventListener('popstate', syncLocation)
      document.removeEventListener('click', handleInternalLinkClick)
    }
  }, [])

  const pathname =
    typeof window !== 'undefined' ? window.location.pathname : locationUrl.split('?')[0] || '/'
  const showCitizenCompanion =
    !pathname.startsWith('/admin') && !pathname.startsWith('/officer')

  useEffect(() => {
    if (showCitizenCompanion) {
      void resumePendingTour(true)
    }
  }, [showCitizenCompanion, locationUrl])

  const renderPage = () => {
    // Admin Portal
  if (pathname.startsWith('/admin/login')) {
    return <AdminLoginPage />
  }
  if (pathname.startsWith('/admin/ai-employees')) {
    return <AdminAiEmployeesPage />
  }
  if (pathname.startsWith('/admin/operations')) {
    return <AdminOperationsPage />
  }
  if (pathname.startsWith('/admin')) {
    return <AdminDashboardPage />
  }

  // Public & Auth Routes
  if (pathname.startsWith('/services/')) {
    const slug = pathname.slice('/services/'.length).split('/')[0]
    return <ServicesDirectoryPage slug={slug} />
  }
  if (pathname === '/services') {
    return <ServicesDirectoryPage />
  }
  if (pathname.startsWith('/track')) {
    return <PublicTrackPage />
  }
  if (pathname.startsWith('/login')) {
    return <CitizenLoginPage />
  }
  if (pathname.startsWith('/register')) {
    return <CitizenRegisterPage />
  }
  if (pathname.startsWith('/auth/confirm')) {
    return <EmailConfirmPage />
  }
  if (pathname.startsWith('/forgot-password') || pathname.startsWith('/reset-password')) {
    return <ForgotPasswordPage />
  }
  if (
    (pathname.endsWith('/auth/callback') || pathname === '/' || pathname === '') &&
    typeof window !== 'undefined' &&
    (window.location.search.includes('recovery=1') ||
      window.location.search.includes('type=recovery') ||
      window.location.hash.includes('type=recovery') ||
      window.location.search.includes('type=invite') ||
      window.location.hash.includes('type=invite'))
  ) {
    return <ForgotPasswordPage />
  }

  // Policies & Support
  if (pathname.startsWith('/help')) {
    return <HelpAndSupportPage />
  }
  if (pathname.startsWith('/policies/privacy')) {
    return <PrivacyPolicyPage />
  }
  if (pathname.startsWith('/policies/terms')) {
    return <TermsOfUsePage />
  }
  if (pathname.startsWith('/accessibility')) {
    return <AccessibilityStatementPage />
  }

  // Citizen Standalone Pages (Assistant, Map, Settings/Privacy)
  if (pathname.startsWith('/assistant/voice')) {
    return <CitizenAssistantPage initialVoiceMode={true} />
  }
  if (pathname.startsWith('/assistant')) {
    return <CitizenAssistantPage />
  }
  if (pathname.startsWith('/citizen/map')) {
    return <CitizenMapPage />
  }
  if (pathname.startsWith('/citizen/settings') || pathname.startsWith('/citizen/privacy')) {
    return <CitizenSettingsPage />
  }

    // Officer Portal (strictly guarded before any officer UI mounts)
    if (pathname.startsWith('/officer')) {
      let officerView: React.ReactNode = <OfficerWorkQueuePage />
      if (pathname.startsWith('/officer/ai-capabilities')) {
        officerView = <OfficerAiCapabilitiesPage />
      } else if (pathname.startsWith('/officer/ai-supervisor')) {
        officerView = <SupervisorOrchestrationPage />
      } else if (pathname.startsWith('/officer/escalations')) {
        officerView = <OfficerEscalationsReviewPage />
      } else if (pathname.startsWith('/officer/analytics')) {
        officerView = <OfficerAnalyticsHubPage key="analytics" />
      } else if (pathname.startsWith('/officer/map')) {
        officerView = <OfficerAnalyticsHubPage key="map" initialTab="map" />
      } else if (pathname.startsWith('/officer/profile')) {
        officerView = <OfficerProfileSettingsPage mode="profile" />
      } else if (pathname.startsWith('/officer/settings')) {
        officerView = <OfficerProfileSettingsPage mode="settings" />
      } else if (pathname.startsWith('/officer/trends')) {
        officerView = <OfficerAnalyticsHubPage key="trends" initialTab="trends" />
      } else if (pathname.startsWith('/officer/scorecards')) {
        officerView = <OfficerAnalyticsHubPage key="scorecards" initialTab="scorecards" />
      } else if (pathname.startsWith('/officer/pivot')) {
        officerView = <OfficerAnalyticsHubPage key="pivot" initialTab="pivot" />
      } else if (pathname.startsWith('/officer/corrections')) {
        officerView = <OfficerEscalationsReviewPage key="corrections" initialTab="corrections" />
      } else if (pathname.startsWith('/officer/audit')) {
        officerView = <AuditComparisonPanel />
      } else if (pathname.startsWith('/officer/calendar')) {
        officerView = <OfficerWorkloadCalendar />
      } else if (pathname.startsWith('/officer/performance')) {
        officerView = <OfficerAnalyticsHubPage key="performance" initialTab="performance" />
      } else if (pathname.startsWith('/officer/workload')) {
        officerView = <OfficerWorkloadDashboard />
      } else if (pathname.startsWith('/officer/priority') || pathname.startsWith('/officer/sla')) {
        officerView = <OfficerPriorityQueuePage />
      }
      return <OfficerRouteGuard>{officerView}</OfficerRouteGuard>
    }

    if (
      pathname.startsWith('/portal') ||
      pathname.endsWith('/auth/callback') ||
      (typeof window !== 'undefined' &&
        (window.location.search.includes('view=') ||
          window.location.search.includes('code=') ||
          window.location.search.includes('token_hash=') ||
          window.location.hash.includes('access_token=')))
    ) {
      return <CitizenPortal />
    }

    if (pathname === '/' || pathname === '' || pathname === '/home') {
      return <HaldenLandingPage />
    }

    return <NotFoundPage pathname={pathname} />
  }

  const isStaffSurface = pathname.startsWith('/admin') || pathname.startsWith('/officer')
  const portalSurface = isStaffSurface ? 'staff' : 'citizen'

  return (
    <AccessibilityProvider>
      <ThemeProvider defaultSurface={portalSurface}>
        <AppErrorBoundary>
          <Suspense fallback={<RouteLoadingFallback />}>{renderPage()}</Suspense>
          {showCitizenCompanion && (
            <Suspense fallback={null}>
              <CitizenSupportCompanion
                onNavigateRoute={navigateSpa}
                onStartTour={(tourId, lang) => {
                  void startApprovedTour(tourId, lang, {
                    isAuthenticated: true,
                    onNavigate: navigateSpa,
                  })
                }}
              />
            </Suspense>
          )}
        </AppErrorBoundary>
      </ThemeProvider>
    </AccessibilityProvider>
  )
}

interface BoundaryState {
  hasError: boolean
  errorMessage: string
}

class AppErrorBoundary extends Component<{ children: ReactNode }, BoundaryState> {
  state: BoundaryState = { hasError: false, errorMessage: '' }

  static getDerivedStateFromError(error: Error): BoundaryState {
    return {
      hasError: true,
      errorMessage: error.message || 'An unexpected rendering error occurred.',
    }
  }

  componentDidCatch(error: Error, info: ErrorInfo): void {
    if (import.meta.env.DEV) {
      console.error('LokSuno UI error boundary caught error:', error, info)
    }
  }

  render() {
    if (this.state.hasError) {
      return (
        <main className="flex min-h-screen items-center justify-center bg-[var(--ls-canvas)] px-4 py-12 text-[var(--ls-ink)]">
          <div
            role="alert"
            className="w-full max-w-md space-y-4 rounded-[var(--ls-radius-dialog)] border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-6"
          >
            <h1 className="text-xl font-semibold text-[var(--ls-ink)]">
              Unable to load this screen
            </h1>
            <p className="text-sm text-[var(--ls-muted)]">
              {this.state.errorMessage}
            </p>
            <div className="flex flex-wrap gap-3 pt-1">
              <button
                type="button"
                onClick={() => window.location.reload()}
                className="rounded-[var(--ls-radius-control)] bg-[var(--ls-brand)] px-4 py-2 text-sm font-medium text-[var(--ls-on-brand)] hover:bg-[var(--ls-brand-hover)]"
              >
                Reload page
              </button>
              <a
                href="/"
                className="rounded-[var(--ls-radius-control)] border border-[var(--ls-border-strong)] px-4 py-2 text-sm font-medium text-[var(--ls-ink)] hover:bg-[var(--ls-hover)]"
              >
                Return Home
              </a>
            </div>
          </div>
        </main>
      )
    }
    return this.props.children
  }
}

function NotFoundPage({ pathname }: { pathname: string }) {
  return (
    <main className="flex min-h-screen items-center justify-center bg-[var(--ls-canvas)] px-4 py-12 text-[var(--ls-ink)]">
      <div className="w-full max-w-md space-y-4 rounded-[var(--ls-radius-dialog)] border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-6 text-center">
        <p className="text-xs font-medium text-[var(--ls-brand)]">
          404 · Route Not Found
        </p>
        <h1 className="text-xl font-semibold text-[var(--ls-ink)]">Page not found</h1>
        <p className="text-sm text-[var(--ls-muted)]">
          The requested path <code className="rounded bg-[var(--ls-surface-subtle)] px-1.5 py-0.5 text-xs">{pathname}</code> does not exist in LokSuno.
        </p>
        <div className="flex justify-center gap-3 pt-2">
          <a
            href="/"
            className="rounded-[var(--ls-radius-control)] bg-[var(--ls-brand)] px-4 py-2 text-sm font-medium text-[var(--ls-on-brand)] hover:bg-[var(--ls-brand-hover)]"
          >
            Home
          </a>
          <a
            href="/portal"
            className="rounded-[var(--ls-radius-control)] border border-[var(--ls-border-strong)] px-4 py-2 text-sm font-medium text-[var(--ls-ink)] hover:bg-[var(--ls-hover)]"
          >
            Citizen Portal
          </a>
        </div>
      </div>
    </main>
  )
}

export default App
