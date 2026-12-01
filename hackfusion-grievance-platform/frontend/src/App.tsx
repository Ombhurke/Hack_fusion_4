import { lazy, Suspense, type ComponentType } from 'react'
import { CitizenPortal } from './features/citizen-portal/CitizenPortal'

function lazyNamed<P extends object>(
  loader: () => Promise<Record<string, unknown>>,
  exportName: string,
) {
  return lazy(() =>
    loader().then((mod) => ({
      default: mod[exportName] as ComponentType<P>,
    })),
  )
}

const AdminDashboardPage = lazyNamed(
  () => import('./features/admin/AdminDashboardPage'),
  'AdminDashboardPage',
)
const AdminLoginPage = lazyNamed(
  () => import('./features/admin/AdminLoginPage'),
  'AdminLoginPage',
)
const CitizenAssistantPage = lazyNamed<{ initialVoiceMode?: boolean }>(
  () => import('./features/citizen-portal/CitizenAssistantPage'),
  'CitizenAssistantPage',
)
const CitizenMapPage = lazyNamed(
  () => import('./features/citizen-portal/CitizenMapPage'),
  'CitizenMapPage',
)
const CitizenSettingsPage = lazyNamed(
  () => import('./features/citizen-portal/CitizenSettingsPage'),
  'CitizenSettingsPage',
)
const AuditComparisonPanel = lazyNamed(
  () => import('./features/officer-portal/AuditComparisonPanel'),
  'AuditComparisonPanel',
)
const DepartmentPerformanceDashboard = lazyNamed(
  () => import('./features/officer-portal/DepartmentPerformanceDashboard'),
  'DepartmentPerformanceDashboard',
)
const DepartmentScorecardsPage = lazyNamed(
  () => import('./features/officer-portal/DepartmentScorecardsPage'),
  'DepartmentScorecardsPage',
)
const OfficerCorrectionQueuePage = lazyNamed(
  () => import('./features/officer-portal/OfficerCorrectionQueuePage'),
  'OfficerCorrectionQueuePage',
)
const OfficerMapPage = lazyNamed(
  () => import('./features/officer-portal/OfficerMapPage'),
  'OfficerMapPage',
)
const OfficerPivotReportPage = lazyNamed(
  () => import('./features/officer-portal/OfficerPivotReportPage'),
  'OfficerPivotReportPage',
)
const OfficerPriorityQueuePage = lazyNamed(
  () => import('./features/officer-portal/OfficerPriorityQueuePage'),
  'OfficerPriorityQueuePage',
)
const OfficerProfileSettingsPage = lazyNamed<{ mode: 'profile' | 'settings' }>(
  () => import('./features/officer-portal/OfficerProfileSettingsPage'),
  'OfficerProfileSettingsPage',
)
const OfficerTrendsPage = lazyNamed(
  () => import('./features/officer-portal/OfficerTrendsPage'),
  'OfficerTrendsPage',
)
const OfficerWorkQueuePage = lazyNamed(
  () => import('./features/officer-portal/OfficerWorkQueuePage'),
  'OfficerWorkQueuePage',
)
const OfficerWorkloadCalendar = lazyNamed(
  () => import('./features/officer-portal/OfficerWorkloadCalendar'),
  'OfficerWorkloadCalendar',
)
const OfficerWorkloadDashboard = lazyNamed(
  () => import('./features/officer-portal/OfficerWorkloadDashboard'),
  'OfficerWorkloadDashboard',
)
const CitizenLoginPage = lazyNamed(
  () => import('./features/public/AuthPages'),
  'CitizenLoginPage',
)
const CitizenRegisterPage = lazyNamed(
  () => import('./features/public/AuthPages'),
  'CitizenRegisterPage',
)
const EmailConfirmPage = lazyNamed(
  () => import('./features/public/AuthPages'),
  'EmailConfirmPage',
)
const ForgotPasswordPage = lazyNamed(
  () => import('./features/public/AuthPages'),
  'ForgotPasswordPage',
)
const AccessibilityStatementPage = lazyNamed(
  () => import('./features/public/PolicyAndSupportPages'),
  'AccessibilityStatementPage',
)
const HelpAndSupportPage = lazyNamed(
  () => import('./features/public/PolicyAndSupportPages'),
  'HelpAndSupportPage',
)
const PrivacyPolicyPage = lazyNamed(
  () => import('./features/public/PolicyAndSupportPages'),
  'PrivacyPolicyPage',
)
const TermsOfUsePage = lazyNamed(
  () => import('./features/public/PolicyAndSupportPages'),
  'TermsOfUsePage',
)
const PublicTrackPage = lazyNamed(
  () => import('./features/public/PublicTrackPage'),
  'PublicTrackPage',
)
const ServicesDirectoryPage = lazyNamed<{ slug?: string }>(
  () => import('./features/public/ServicesDirectoryPage'),
  'ServicesDirectoryPage',
)

const RouteFallback = () => (
  <div className="flex min-h-screen items-center justify-center bg-slate-50 text-sm text-slate-500">
    Loading...
  </div>
)

function renderLazyRoute(pathname: string) {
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

  // Officer Portal
  if (pathname.startsWith('/officer/map')) {
    return <OfficerMapPage />
  }
  if (pathname.startsWith('/officer/profile')) {
    return <OfficerProfileSettingsPage mode="profile" />
  }
  if (pathname.startsWith('/officer/settings')) {
    return <OfficerProfileSettingsPage mode="settings" />
  }
  if (pathname.startsWith('/officer/trends')) {
    return <OfficerTrendsPage />
  }
  if (pathname.startsWith('/officer/scorecards')) {
    return <DepartmentScorecardsPage />
  }
  if (pathname.startsWith('/officer/pivot')) {
    return <OfficerPivotReportPage />
  }
  if (pathname.startsWith('/officer/corrections')) {
    return <OfficerCorrectionQueuePage />
  }
  if (pathname.startsWith('/officer/audit')) {
    return <AuditComparisonPanel />
  }
  if (pathname.startsWith('/officer/calendar')) {
    return <OfficerWorkloadCalendar />
  }
  if (pathname.startsWith('/officer/performance')) {
    return <DepartmentPerformanceDashboard />
  }
  if (pathname.startsWith('/officer/workload')) {
    return <OfficerWorkloadDashboard />
  }
  if (pathname.startsWith('/officer/priority') || pathname.startsWith('/officer/sla')) {
    return <OfficerPriorityQueuePage />
  }
  if (pathname.startsWith('/officer')) {
    return <OfficerWorkQueuePage />
  }

  return null
}

export function App() {
  const pathname = typeof window !== 'undefined' ? window.location.pathname : '/'
  const lazyElement = renderLazyRoute(pathname)

  if (lazyElement) {
    return <Suspense fallback={<RouteFallback />}>{lazyElement}</Suspense>
  }

  return <CitizenPortal />
}

export default App
