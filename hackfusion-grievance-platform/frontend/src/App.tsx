import { useEffect } from 'react'
import { AdminDashboardPage } from './features/admin/AdminDashboardPage'
import { AdminLoginPage } from './features/admin/AdminLoginPage'
import { CitizenSupportCompanion } from './features/ai-support/CitizenSupportCompanion'
import { resumePendingTour, startApprovedTour } from './features/ai-support/tourEngine'
import { CitizenAssistantPage } from './features/citizen-portal/CitizenAssistantPage'
import { CitizenMapPage } from './features/citizen-portal/CitizenMapPage'
import { CitizenPortal } from './features/citizen-portal/CitizenPortal'
import { CitizenSettingsPage } from './features/citizen-portal/CitizenSettingsPage'
import { AuditComparisonPanel } from './features/officer-portal/AuditComparisonPanel'
import { DepartmentPerformanceDashboard } from './features/officer-portal/DepartmentPerformanceDashboard'
import { DepartmentScorecardsPage } from './features/officer-portal/DepartmentScorecardsPage'
import { OfficerCorrectionQueuePage } from './features/officer-portal/OfficerCorrectionQueuePage'
import { OfficerMapPage } from './features/officer-portal/OfficerMapPage'
import { OfficerPivotReportPage } from './features/officer-portal/OfficerPivotReportPage'
import { OfficerPriorityQueuePage } from './features/officer-portal/OfficerPriorityQueuePage'
import { OfficerProfileSettingsPage } from './features/officer-portal/OfficerProfileSettingsPage'
import { OfficerTrendsPage } from './features/officer-portal/OfficerTrendsPage'
import { OfficerWorkQueuePage } from './features/officer-portal/OfficerWorkQueuePage'
import { OfficerWorkloadCalendar } from './features/officer-portal/OfficerWorkloadCalendar'
import { OfficerWorkloadDashboard } from './features/officer-portal/OfficerWorkloadDashboard'
import {
  CitizenLoginPage,
  CitizenRegisterPage,
  EmailConfirmPage,
  ForgotPasswordPage,
} from './features/public/AuthPages'
import {
  AccessibilityStatementPage,
  HelpAndSupportPage,
  PrivacyPolicyPage,
  TermsOfUsePage,
} from './features/public/PolicyAndSupportPages'
import { PublicTrackPage } from './features/public/PublicTrackPage'
import { ServicesDirectoryPage } from './features/public/ServicesDirectoryPage'

export function App() {
  const pathname = typeof window !== 'undefined' ? window.location.pathname : '/'
  const showCitizenCompanion =
    !pathname.startsWith('/admin') && !pathname.startsWith('/officer')

  useEffect(() => {
    if (showCitizenCompanion) {
      void resumePendingTour(true)
    }
  }, [showCitizenCompanion])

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

    return <CitizenPortal />
  }

  return (
    <>
      {renderPage()}
      {showCitizenCompanion && (
        <CitizenSupportCompanion
          onStartTour={(tourId, lang) => {
            void startApprovedTour(tourId, lang, { isAuthenticated: true })
          }}
        />
      )}
    </>
  )
}

export default App
