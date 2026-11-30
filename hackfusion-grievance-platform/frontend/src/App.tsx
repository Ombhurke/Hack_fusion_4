import { AdminDashboardPage } from './features/admin/AdminDashboardPage'
import { AdminLoginPage } from './features/admin/AdminLoginPage'
import { CitizenPortal } from './features/citizen-portal/CitizenPortal'
import { AuditComparisonPanel } from './features/officer-portal/AuditComparisonPanel'
import { DepartmentPerformanceDashboard } from './features/officer-portal/DepartmentPerformanceDashboard'
import { DepartmentScorecardsPage } from './features/officer-portal/DepartmentScorecardsPage'
import { OfficerCorrectionQueuePage } from './features/officer-portal/OfficerCorrectionQueuePage'
import { OfficerPivotReportPage } from './features/officer-portal/OfficerPivotReportPage'
import { OfficerPriorityQueuePage } from './features/officer-portal/OfficerPriorityQueuePage'
import { OfficerTrendsPage } from './features/officer-portal/OfficerTrendsPage'
import { OfficerWorkQueuePage } from './features/officer-portal/OfficerWorkQueuePage'
import { OfficerWorkloadCalendar } from './features/officer-portal/OfficerWorkloadCalendar'
import { OfficerWorkloadDashboard } from './features/officer-portal/OfficerWorkloadDashboard'

export function App() {
  const pathname = typeof window !== 'undefined' ? window.location.pathname : '/'
  if (pathname.startsWith('/admin/login')) {
    return <AdminLoginPage />
  }
  if (pathname.startsWith('/admin')) {
    return <AdminDashboardPage />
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
  if (pathname.startsWith('/officer/priority')) {
    return <OfficerPriorityQueuePage />
  }
  if (pathname.startsWith('/officer')) {
    return <OfficerWorkQueuePage />
  }
  return <CitizenPortal />
}

export default App
