import { Suspense, lazy, useEffect, useState } from 'react'
import { OfficerRouteGuard } from './features/officer-portal/OfficerRouteGuard'
import { navigateSpa, resumePendingTour, startApprovedTour } from './features/ai-support/tourEngine'

const OfficerAiWorkbenchPage = lazy(() =>
  import('./features/ai-case/OfficerAiWorkbenchPage').then((m) => ({
    default: m.OfficerAiWorkbenchPage,
  })),
)
const AdminDashboardPage = lazy(() =>
  import('./features/admin/AdminDashboardPage').then((m) => ({ default: m.AdminDashboardPage })),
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
const DepartmentPerformanceDashboard = lazy(() =>
  import('./features/officer-portal/DepartmentPerformanceDashboard').then((m) => ({
    default: m.DepartmentPerformanceDashboard,
  })),
)
const DepartmentScorecardsPage = lazy(() =>
  import('./features/officer-portal/DepartmentScorecardsPage').then((m) => ({
    default: m.DepartmentScorecardsPage,
  })),
)
const OfficerCorrectionQueuePage = lazy(() =>
  import('./features/officer-portal/OfficerCorrectionQueuePage').then((m) => ({
    default: m.OfficerCorrectionQueuePage,
  })),
)
const OfficerMapPage = lazy(() =>
  import('./features/officer-portal/OfficerMapPage').then((m) => ({ default: m.OfficerMapPage })),
)
const OfficerPivotReportPage = lazy(() =>
  import('./features/officer-portal/OfficerPivotReportPage').then((m) => ({
    default: m.OfficerPivotReportPage,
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
const OfficerTrendsPage = lazy(() =>
  import('./features/officer-portal/OfficerTrendsPage').then((m) => ({
    default: m.OfficerTrendsPage,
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

const RouteLoadingFallback = () => (
  <div
    role="status"
    aria-live="polite"
    className="min-h-screen flex items-center justify-center bg-[#f5f6f8] text-sm text-[#7b7f8a]"
  >
    Loading...
  </div>
)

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
  if (pathname.startsWith('/forgot-password')) {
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
      if (pathname.startsWith('/officer/ai-workbench')) {
        officerView = <OfficerAiWorkbenchPage />
      } else if (pathname.startsWith('/officer/map')) {
        officerView = <OfficerMapPage />
      } else if (pathname.startsWith('/officer/profile')) {
        officerView = <OfficerProfileSettingsPage mode="profile" />
      } else if (pathname.startsWith('/officer/settings')) {
        officerView = <OfficerProfileSettingsPage mode="settings" />
      } else if (pathname.startsWith('/officer/trends')) {
        officerView = <OfficerTrendsPage />
      } else if (pathname.startsWith('/officer/scorecards')) {
        officerView = <DepartmentScorecardsPage />
      } else if (pathname.startsWith('/officer/pivot')) {
        officerView = <OfficerPivotReportPage />
      } else if (pathname.startsWith('/officer/corrections')) {
        officerView = <OfficerCorrectionQueuePage />
      } else if (pathname.startsWith('/officer/audit')) {
        officerView = <AuditComparisonPanel />
      } else if (pathname.startsWith('/officer/calendar')) {
        officerView = <OfficerWorkloadCalendar />
      } else if (pathname.startsWith('/officer/performance')) {
        officerView = <DepartmentPerformanceDashboard />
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

    return <HaldenLandingPage />
  }

  return (
    <>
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
    </>
  )
}

export default App
