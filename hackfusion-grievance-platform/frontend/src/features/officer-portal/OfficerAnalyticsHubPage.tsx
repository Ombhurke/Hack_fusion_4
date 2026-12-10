import React, { useEffect, useState } from 'react'
import { AccessibilityProvider } from '../../accessibility/AccessibilityContext'
import { TemporalGeoViewPanel } from '../../components/TemporalGeoViewPanel'
import { WorkspaceShell } from '../../components/WorkspaceShell'
import { LocaleProvider } from '../../i18n/LocaleContext'
import { useLocale } from '../../i18n/localeContextState'
import {
  processAuthCallbackAndRestoreSession,
  signOutAndRedirectToLogin,
  subscribeCitizenAuthState,
  type CitizenAuthSession,
} from '../../services/authService'
import { CitizenLoginPage } from '../public/AuthPages'
import { DepartmentPerformanceSection } from './DepartmentPerformanceDashboard'
import { DepartmentScorecardsSection } from './DepartmentScorecardsPage'
import { OfficerPivotSection } from './OfficerPivotReportPage'
import { OfficerShellSkeleton } from './OfficerSkeleton'
import { OfficerTrendsSection } from './OfficerTrendsPage'
import { getOfficerNavItems } from './officerNav'

export type AnalyticsTab = 'performance' | 'scorecards' | 'trends' | 'pivot' | 'map'

const ANALYTICS_TABS: Array<[AnalyticsTab, string]> = [
  ['performance', 'Performance'],
  ['scorecards', 'Scorecards'],
  ['trends', 'Trends'],
  ['pivot', 'Pivot & Drilldown'],
  ['map', 'Map Operations'],
]

export interface OfficerAnalyticsHubPageProps {
  initialTab?: AnalyticsTab
}

export const OfficerAnalyticsHubContent: React.FC<OfficerAnalyticsHubPageProps> = ({
  initialTab = 'performance',
}) => {
  const { t } = useLocale()
  const [authSession, setAuthSession] = useState<CitizenAuthSession | null>(null)
  const [authChecking, setAuthChecking] = useState<boolean>(true)
  const [activeTab, setActiveTab] = useState<AnalyticsTab>(() => {
    if (typeof window === 'undefined') return initialTab
    const tab = new URLSearchParams(window.location.search).get('tab')
    if (
      tab === 'performance' ||
      tab === 'scorecards' ||
      tab === 'trends' ||
      tab === 'pivot' ||
      tab === 'map'
    ) {
      return tab
    }
    return initialTab
  })

  useEffect(() => {
    let active = true
    void processAuthCallbackAndRestoreSession().then((res) => {
      if (!active) return
      setAuthSession(res.session)
      setAuthChecking(false)
    })

    const unsubscribe = subscribeCitizenAuthState((nextSession) => {
      if (!active) return
      setAuthSession(nextSession)
    })

    return () => {
      active = false
      unsubscribe()
    }
  }, [])

  if (authChecking) {
    return (
      <OfficerShellSkeleton
        label={t('officerPerformance.loading')}
        activePath="/officer/analytics"
      />
    )
  }

  if (!authSession?.isAuthenticated) {
    return (
      <div className="min-h-screen bg-[var(--ls-surface-paper)]">
        <div className="mx-auto max-w-md px-4 pt-6 text-center text-xs text-[var(--ls-muted)]">
          {t('officerQueue.authNotice')}
        </div>
        <CitizenLoginPage initialMode="officer" />
      </div>
    )
  }

  return (
    <WorkspaceShell
      workspaceLabel="OFFICER WORKSPACE"
      breadcrumb="LOKSUNO / OFFICER / ANALYTICS & REPORTS"
      title="Analytics & Geo Reports"
      subtitle="Department resolution performance, SLA scorecards, historical intake trends, cross-tab pivot drilldowns, and geographic cluster distribution."
      navItems={getOfficerNavItems('/officer/analytics')}
      userLabel={authSession.email}
      onSignOut={() => void signOutAndRedirectToLogin()}
      helpHref="/help"
    >
      <div className="space-y-5">
        <div
          className="flex flex-wrap gap-2 border-b border-[var(--ls-border)] pb-3"
          role="tablist"
          aria-label="Analytics and reporting views"
        >
          {ANALYTICS_TABS.map(([key, label]) => (
            <button
              key={key}
              type="button"
              role="tab"
              aria-selected={activeTab === key}
              onClick={() => setActiveTab(key)}
              className={`rounded-md px-3 py-1.5 text-xs font-medium transition-colors ${
                activeTab === key
                  ? 'bg-[#14213d] text-white'
                  : 'border border-[var(--ls-border)] bg-white text-[var(--ls-ink)] hover:bg-[var(--ls-surface-paper)]'
              }`}
            >
              {label}
            </button>
          ))}
        </div>

        {activeTab === 'performance' && (
          <DepartmentPerformanceSection
            authReady={authSession.isAuthenticated}
            userId={authSession.userId}
          />
        )}
        {activeTab === 'scorecards' && (
          <DepartmentScorecardsSection
            authReady={authSession.isAuthenticated}
            userId={authSession.userId}
          />
        )}
        {activeTab === 'trends' && (
          <OfficerTrendsSection
            authReady={authSession.isAuthenticated}
            userId={authSession.userId}
          />
        )}
        {activeTab === 'pivot' && (
          <OfficerPivotSection
            authReady={authSession.isAuthenticated}
            userId={authSession.userId}
          />
        )}
        {activeTab === 'map' && (
          <div className="rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface)] p-4">
            <TemporalGeoViewPanel />
          </div>
        )}
      </div>
    </WorkspaceShell>
  )
}

export const OfficerAnalyticsHubPage: React.FC<OfficerAnalyticsHubPageProps> = ({
  initialTab,
}) => (
  <AccessibilityProvider>
    <LocaleProvider>
      <OfficerAnalyticsHubContent initialTab={initialTab} />
    </LocaleProvider>
  </AccessibilityProvider>
)

export default OfficerAnalyticsHubPage
