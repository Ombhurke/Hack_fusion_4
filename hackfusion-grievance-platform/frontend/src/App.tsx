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
import { OfficerRouteGuard } from './features/officer-portal/OfficerRouteGuard'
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
import { HaldenLandingPage } from './features/public/HaldenLandingPage'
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

    // Officer Portal (strictly guarded before any officer UI mounts)
    if (pathname.startsWith('/officer')) {
      let officerView: React.ReactNode = <OfficerWorkQueuePage />
      if (pathname.startsWith('/officer/map')) {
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
        (window.location.search.includes('code=') ||
          window.location.search.includes('token_hash=') ||
          window.location.hash.includes('access_token=')))
    ) {
      return <CitizenPortal />
    }

    return <HaldenLandingPage />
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
