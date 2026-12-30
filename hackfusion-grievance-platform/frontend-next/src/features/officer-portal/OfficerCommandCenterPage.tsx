'use client'
import React, { useCallback, useContext, useEffect, useState } from 'react'
import { AccessibilityProvider } from '../../accessibility/AccessibilityContext'
import { StatusBadge, type BadgeTone } from '../../components/ui'
import { WorkspaceShell } from '../../components/WorkspaceShell'
import { LocaleProvider } from '../../i18n/LocaleContext'
import { translatePriorityLevel } from '../../i18n/i18n'
import { useLocale } from '../../i18n/localeContextState'
import {
  processAuthCallbackAndRestoreSession,
  signOutAndRedirectToLogin,
  subscribeCitizenAuthState,
  type CitizenAuthSession,
} from '../../services/authService'
import { StaffScopeContext } from '../../services/staffScopeContext'
import { navigateSpa } from '../ai-support/tourEngine'
import { CitizenLoginPage } from '../public/AuthPages'
import {
  fetchOfficerCommandCenter,
  type OfficerCommandCenterResponse,
} from './group2Api'
import { getOfficerNavItems, getOfficerUserMenuItems } from './officerNav'
import { formatOfficerWelcomeMessage } from './officerWelcome'
import { OfficerSchedulingPanel } from './OfficerSchedulingPanel'
import { ContractorAutomationPanel } from '../contractor-portal/ContractorAutomationPanel'
import { getCachedOfficerIsAdmin } from './officerScopeCache'
import { OfficerContentSkeleton, OfficerShellSkeleton } from './OfficerSkeleton'

function actionTone(kind: string): BadgeTone {
  switch (kind) {
    case 'CRITICAL_SAFETY':
    case 'OVERDUE_SLA':
      return 'danger'
    case 'AWAITING_VERIFICATION':
    case 'SLA_DUE_SOON':
    case 'PENDING_REVIEW':
      return 'warning'
    default:
      return 'info'
  }
}

function toTitleCase(raw: string): string {
  return raw
    .replace(/_/g, ' ')
    .toLowerCase()
    .replace(/\b\w/g, (c) => c.toUpperCase())
}

function formatCompactActivityTime(iso: string): string {
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return iso
  try {
    return d.toLocaleString('en-IN', {
      timeZone: 'Asia/Kolkata',
      day: 'numeric',
      month: 'short',
      hour: 'numeric',
      minute: '2-digit',
    })
  } catch {
    return d.toLocaleDateString('en-IN')
  }
}

function formatActivitySummary(summary: string, eventType: string): string {
  const raw = (summary || eventType || '').trim()
  if (/predictive_intelligence_agent/i.test(raw)) {
    return /fail/i.test(raw) ? 'Risk check unavailable' : 'Risk check completed'
  }
  if (/incident_intelligence_agent/i.test(raw)) {
    return /fail/i.test(raw) ? 'Duplicate check unavailable' : 'Duplicate check completed'
  }
  if (/case_memory_agent/i.test(raw)) {
    return /fail/i.test(raw) ? 'History check skipped' : 'History check completed'
  }
  if (/classified_and_evaluated/i.test(raw)) {
    return /fail/i.test(raw) ? 'Classification failed' : 'Case classified'
  }
  if (raw.includes('.') && /^[a-z0-9_.]+(\s*\([A-Z_]+\))?$/i.test(raw)) {
    const cleaned = raw
      .replace(/^[a-z0-9_]+\./i, '')
      .replace(/\s*\(SUCCEEDED\)/i, ' completed')
      .replace(/\s*\(FAILED\)/i, ' failed')
      .replace(/_/g, ' ')
    return cleaned.charAt(0).toUpperCase() + cleaned.slice(1)
  }
  return raw
}

export const OfficerCommandCenterContent: React.FC = () => {
  const { t, tDynamic } = useLocale()
  const staffScope = useContext(StaffScopeContext)
  const isAdmin = Boolean(staffScope?.isAdmin) || getCachedOfficerIsAdmin()

  const [authSession, setAuthSession] = useState<CitizenAuthSession | null>(null)
  const [authChecking, setAuthChecking] = useState(true)
  const [selectedDeptId, setSelectedDeptId] = useState<string>('')
  const [data, setData] = useState<OfficerCommandCenterResponse | null>(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    let active = true
    void processAuthCallbackAndRestoreSession().then((res) => {
      if (!active) return
      setAuthSession(res.session)
      setAuthChecking(false)
    })
    const unsub = subscribeCitizenAuthState((nextSession) => {
      if (!active) return
      setAuthSession(nextSession)
      if (!nextSession) {
        setData(null)
        setError(null)
      }
    })
    return () => {
      active = false
      unsub()
    }
  }, [])

  const loadCommandCenter = useCallback(async () => {
    setLoading(true)
    setError(null)
    try {
      const res = await fetchOfficerCommandCenter(selectedDeptId || undefined)
      setData(res)
    } catch (err) {
      setError(err instanceof Error ? err.message : t('officerCommandCenter.loadError'))
    } finally {
      setLoading(false)
    }
  }, [selectedDeptId])

  useEffect(() => {
    if (!authSession?.isAuthenticated) return
    void loadCommandCenter()
  }, [authSession?.isAuthenticated, authSession?.userId, loadCommandCenter])

  if (authChecking) {
    return (
      <OfficerShellSkeleton
        label={t('officerCommandCenter.loadingShell')}
        activePath="/officer"
      />
    )
  }

  if (!authSession?.isAuthenticated) {
    return (
      <div className="min-h-screen bg-[var(--ls-surface-paper)]">
        <CitizenLoginPage initialMode="officer" />
      </div>
    )
  }

  const m = data?.metrics
  const sla = data?.sla_overview
  const maxPriorityCount = Math.max(
    1,
    ...(data?.priority_distribution.map((p) => p.total_count) ?? [1]),
  )

  const uniqueDepartments = Array.from(
    new Map(
      (data?.permitted_departments ?? [])
        .filter((d): d is typeof d & { department_id: string } => Boolean(d.department_id))
        .map((d) => [d.department_id, d]),
    ).values(),
  )
  const welcomeMessage = formatOfficerWelcomeMessage({
    userId: authSession.userId,
    actorDisplayName: data?.actor_display_name ?? null,
    suggestedDisplayName: authSession.suggestedDisplayName ?? null,
    email: authSession.email,
    lastSignInAt: authSession.lastSignInAt ?? null,
    t: tDynamic,
  })

  return (
    <WorkspaceShell
      workspaceLabel={t('officerNav.workspaceLabel')}
      navItems={getOfficerNavItems('/officer', { isAdmin, t: tDynamic })}
      userMenuItems={getOfficerUserMenuItems(tDynamic)}
      userLabel={authSession.email}
      onSignOut={() => void signOutAndRedirectToLogin('/officer')}
      signOutLabel={t('officerNav.signOut')}
      helpLabel={t('officerNav.helpAndSupport')}
      menuToggleLabel={t('officerNav.toggleMenu')}
      showEmergencyCall={false}
    >
      <div className="space-y-6">
        <header className="border-b border-[var(--ls-divider)] pb-3">
          <h1 className="text-xl font-semibold tracking-tight text-[var(--ls-ink)] sm:text-2xl">
            {welcomeMessage}
          </h1>
        </header>

        {/* Top Scope & Refresh Bar */}
        <section className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-[var(--ls-border)] bg-white px-4 py-3 shadow-xs">
          <div className="flex flex-wrap items-center gap-2">
            {uniqueDepartments.length > 1 ? (
              <>
                <label htmlFor="cc-dept-filter" className="text-xs font-medium text-[var(--ls-ink)]">
                  {t('officerCommandCenter.departmentScope')}
                </label>
                <select
                  id="cc-dept-filter"
                  value={selectedDeptId}
                  onChange={(e) => setSelectedDeptId(e.target.value)}
                  className="rounded-[var(--ls-radius-control)] border border-[var(--ls-border-strong)] bg-white px-2.5 py-1.5 text-xs text-[var(--ls-ink)]"
                >
                  <option value="">{t('officerCommandCenter.allAuthorizedDepartments')}</option>
                  {uniqueDepartments.map((d) => (
                    <option key={d.assignment_id} value={d.department_id}>
                      {d.department_name || d.department_code}
                      {d.jurisdiction_name ? ` (${d.jurisdiction_name})` : ''}
                    </option>
                  ))}
                </select>
              </>
            ) : (
              <>
                <span className="text-xs font-medium text-[var(--ls-muted)]">
                  {t('officerCommandCenter.departmentScope')}
                </span>
                <span className="inline-flex items-center rounded-md border border-[var(--ls-border)] bg-[var(--ls-surface-paper)] px-2.5 py-1 text-xs font-medium text-[var(--ls-ink)]">
                  {uniqueDepartments.length === 1
                    ? `${uniqueDepartments[0].department_name || uniqueDepartments[0].department_code}${
                        uniqueDepartments[0].jurisdiction_name
                          ? ` (${uniqueDepartments[0].jurisdiction_name})`
                          : ''
                      }`
                    : t('officerCommandCenter.assignedScope')}
                </span>
              </>
            )}
          </div>

          <button
            type="button"
            onClick={() => void loadCommandCenter()}
            className="rounded-[var(--ls-radius-control)] border border-[var(--ls-border)] bg-white px-3 py-1.5 text-xs font-medium text-[var(--ls-ink)] hover:bg-[var(--ls-surface-paper)]"
          >
            {t('officerCommandCenter.refreshMetrics')}
          </button>
        </section>

        {error ? (
          <div
            role="alert"
            className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-red-200 bg-red-50 p-4 text-xs text-red-900"
          >
            <span>{error}</span>
            <button
              type="button"
              onClick={() => void loadCommandCenter()}
              className="rounded border border-red-300 bg-white px-3 py-1.5 font-medium"
            >
              {t('common.retry')}
            </button>
          </div>
        ) : null}

        {loading && !data ? (
          <OfficerContentSkeleton label={t('officerCommandCenter.loadingMetrics')} />
        ) : m ? (
          <>
            {/* 9 Required Operational KPIs */}
            <section
              aria-label={t('officerCommandCenter.metricsAriaLabel')}
              className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-5"
            >
              {[
                { key: 'total_assigned', label: t('officerCommandCenter.kpiTotalAssigned'), value: m.total_assigned, accent: 'text-[#14213d]' },
                { key: 'newly_received', label: t('officerCommandCenter.kpiNewlyReceived'), value: m.newly_received, accent: 'text-sky-800' },
                { key: 'pending_review', label: t('officerCommandCenter.kpiPendingReview'), value: m.pending_review, accent: 'text-amber-800' },
                { key: 'high_priority', label: t('officerCommandCenter.kpiHighPriority'), value: m.high_priority, accent: 'text-orange-700' },
                { key: 'critical_public_safety', label: t('officerCommandCenter.kpiCriticalSafety'), value: m.critical_public_safety, accent: 'text-red-700' },
                { key: 'in_progress', label: t('officerCommandCenter.kpiInProgress'), value: m.in_progress, accent: 'text-[#24586D]' },
                { key: 'overdue', label: t('officerCommandCenter.kpiOverdue'), value: m.overdue, accent: 'text-red-700' },
                { key: 'resolved', label: t('officerCommandCenter.kpiResolved'), value: m.resolved, accent: 'text-emerald-700' },
                { key: 'awaiting_verification', label: t('officerCommandCenter.kpiAwaitingVerification'), value: m.awaiting_verification, accent: 'text-indigo-700' },
                { key: 'total_in_scope', label: t('officerCommandCenter.kpiTotalInScope'), value: m.total_in_scope, accent: 'text-slate-800' },
              ].map((card) => (
                <div
                  key={card.key}
                  className="rounded-lg border border-[var(--ls-border)] bg-white p-4 shadow-xs"
                >
                  <span className="block text-[11px] font-medium text-[var(--ls-muted)]">
                    {card.label}
                  </span>
                  <span className={`mt-1 block font-mono text-2xl font-semibold tabular-nums ${card.accent}`}>
                    {card.value}
                  </span>
                </div>
              ))}
            </section>

            {/* SLA Performance Overview + Priority Distribution */}
            <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
              <section className="rounded-lg border border-[var(--ls-border)] bg-white p-5 shadow-xs space-y-3">
                <div className="flex items-center justify-between">
                  <h2 className="text-sm font-semibold text-[var(--ls-ink)]">
                    {t('officerCommandCenter.slaOverviewTitle')}
                  </h2>
                  <span className="font-mono text-xs font-semibold text-[#24586D]">
                    {sla?.on_track_pct !== null && sla?.on_track_pct !== undefined
                      ? t('officerCommandCenter.withinSlaPct', { pct: sla.on_track_pct })
                      : t('officerCommandCenter.noTrackedSla')}
                  </span>
                </div>
                <div className="grid grid-cols-2 gap-2.5 text-xs sm:grid-cols-3">
                  <div className="rounded border border-emerald-200 bg-emerald-50 p-3">
                    <span className="block text-emerald-900">{t('officerCommandCenter.slaOnTrack')}</span>
                    <span className="font-mono text-lg font-semibold text-emerald-950">
                      {sla?.on_track ?? 0}
                    </span>
                  </div>
                  <div className="rounded border border-amber-200 bg-amber-50 p-3">
                    <span className="block text-amber-900">{t('officerCommandCenter.slaDueSoon')}</span>
                    <span className="font-mono text-lg font-semibold text-amber-950">
                      {sla?.due_soon_24h ?? 0}
                    </span>
                  </div>
                  <div className="rounded border border-red-200 bg-red-50 p-3">
                    <span className="block text-red-900">{t('officerCommandCenter.slaOverdue')}</span>
                    <span className="font-mono text-lg font-semibold text-red-950">
                      {sla?.overdue ?? 0}
                    </span>
                  </div>
                  <div className="rounded border border-rose-200 bg-rose-50 p-3">
                    <span className="block text-rose-900">{t('officerCommandCenter.slaCriticalAckOverdue')}</span>
                    <span className="font-mono text-lg font-semibold text-rose-950">
                      {sla?.critical_ack_overdue ?? 0}
                    </span>
                  </div>
                  <div className="rounded border border-slate-200 bg-slate-50 p-3">
                    <span className="block text-slate-700">{t('officerCommandCenter.slaOpenEscalations')}</span>
                    <span className="font-mono text-lg font-semibold text-slate-900">
                      {sla?.escalations_open ?? 0}
                    </span>
                  </div>
                  <div className="rounded border border-slate-200 bg-slate-50 p-3">
                    <span className="block text-slate-700">{t('officerCommandCenter.slaNoSla')}</span>
                    <span className="font-mono text-lg font-semibold text-slate-900">
                      {sla?.no_sla ?? 0}
                    </span>
                  </div>
                </div>
              </section>

              <section className="rounded-lg border border-[var(--ls-border)] bg-white p-5 shadow-xs space-y-3">
                <h2 className="text-sm font-semibold text-[var(--ls-ink)]">
                  {t('officerCommandCenter.priorityDistributionTitle')}
                </h2>
                <div className="space-y-2.5 text-xs">
                  {(data?.priority_distribution ?? []).map((item) => {
                    const widthPct = Math.round((item.total_count / maxPriorityCount) * 100)
                    const barColor =
                      item.priority === 'CRITICAL'
                        ? 'bg-red-600'
                        : item.priority === 'HIGH'
                          ? 'bg-amber-500'
                          : item.priority === 'MEDIUM'
                            ? 'bg-[#24586D]'
                            : 'bg-slate-400'
                    return (
                      <div key={item.priority} className="space-y-1">
                        <div className="flex justify-between">
                          <span className="font-medium text-[var(--ls-ink)]">
                            {translatePriorityLevel(tDynamic, item.priority)}
                          </span>
                          <span className="font-mono text-[11px] text-[var(--ls-muted)]">
                            {t('officerCommandCenter.priorityActiveTotal', {
                              active: item.active_count,
                              total: item.total_count,
                            })}
                          </span>
                        </div>
                        <div className="h-2.5 w-full overflow-hidden rounded-full bg-slate-100">
                          <div className={`h-full rounded-full ${barColor}`} style={{ width: `${widthPct}%` }} />
                        </div>
                      </div>
                    )
                  })}
                </div>
              </section>
            </div>

            {/* Department-wise Workload */}
            <section className="rounded-lg border border-[var(--ls-border)] bg-white p-5 shadow-xs space-y-3">
              <h2 className="text-sm font-semibold text-[var(--ls-ink)]">
                {t('officerCommandCenter.departmentWorkloadTitle')}
              </h2>
              {data && data.department_workload.length === 0 ? (
                <p className="text-xs text-[var(--ls-muted)]">
                  {t('officerCommandCenter.departmentWorkloadEmpty')}
                </p>
              ) : (
                <div className="overflow-x-auto">
                  <table className="w-full min-w-[620px] table-fixed border-collapse text-left text-xs">
                    <colgroup>
                      <col className="w-[34%]" />
                      <col className="w-[10%]" />
                      <col className="w-[10%]" />
                      <col className="w-[10%]" />
                      <col className="w-[14%]" />
                      <col className="w-[12%]" />
                      <col className="w-[10%]" />
                    </colgroup>
                    <thead>
                      <tr className="border-b border-[var(--ls-border)] text-[var(--ls-muted)]">
                        <th className="py-2.5 pr-4 font-medium">{t('officerCommandCenter.colDepartment')}</th>
                        <th className="py-2.5 px-2 text-right font-medium">{t('officerCommandCenter.colTotal')}</th>
                        <th className="py-2.5 px-2 text-right font-medium">{t('officerCommandCenter.colActive')}</th>
                        <th className="py-2.5 px-2 text-right font-medium">{t('officerCommandCenter.colOverdue')}</th>
                        <th className="py-2.5 px-2 text-right font-medium">{t('officerCommandCenter.colCriticalHigh')}</th>
                        <th className="py-2.5 px-2 text-right font-medium">{t('officerCommandCenter.colUnassigned')}</th>
                        <th className="py-2.5 pl-2 pr-1 text-right font-medium">{t('officerCommandCenter.colResolved')}</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-[var(--ls-border)]">
                      {(data?.department_workload ?? []).map((dw) => (
                        <tr key={dw.department_id} className="hover:bg-[var(--ls-surface-subtle)]/50">
                          <td className="truncate py-2.5 pr-4 font-medium text-[var(--ls-ink)]" title={dw.department_name}>
                            {dw.department_name}
                          </td>
                          <td className="py-2.5 px-2 text-right font-mono tabular-nums">{dw.total_count}</td>
                          <td className="py-2.5 px-2 text-right font-mono tabular-nums">{dw.active_count}</td>
                          <td className="py-2.5 px-2 text-right font-mono tabular-nums text-red-700">{dw.overdue_count}</td>
                          <td className="py-2.5 px-2 text-right font-mono tabular-nums">{dw.critical_high_count}</td>
                          <td className="py-2.5 px-2 text-right font-mono tabular-nums">{dw.unassigned_count}</td>
                          <td className="py-2.5 pl-2 pr-1 text-right font-mono tabular-nums text-emerald-700">{dw.resolved_count}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </section>

            {/* Pending Actions & Recent Activity */}
            <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
              <section className="rounded-lg border border-[var(--ls-border)] bg-white p-5 shadow-xs space-y-3">
                <div className="flex items-center justify-between">
                  <h2 className="text-sm font-semibold text-[var(--ls-ink)]">
                    Needs Attention
                  </h2>
                  {data && data.pending_actions.length > 0 ? (
                    <span className="rounded-full bg-[var(--ls-surface-subtle)] px-2 py-0.5 font-mono text-[10px] font-semibold text-[var(--ls-muted)]">
                      {data.pending_actions.length}
                    </span>
                  ) : null}
                </div>
                {data && data.pending_actions.length === 0 ? (
                  <p className="rounded border border-dashed border-slate-200 p-4 text-center text-xs text-slate-500">
                    {t('officerCommandCenter.pendingActionsEmpty')}
                  </p>
                ) : (
                  <ul className="max-h-[340px] divide-y divide-slate-100 overflow-y-auto rounded border border-slate-200">
                    {(data?.pending_actions ?? []).map((pa) => (
                      <li key={pa.action_id} className="flex items-center justify-between gap-3 p-3 text-xs">
                        <div className="min-w-0 flex-1 space-y-1">
                          <StatusBadge label={toTitleCase(pa.action_kind)} tone={actionTone(pa.action_kind)} />
                          <p className="truncate text-sm font-medium text-slate-900">{pa.title}</p>
                        </div>
                        <button
                          type="button"
                          onClick={() => navigateSpa(`/officer/grievances/${encodeURIComponent(pa.tracking_ref)}`)}
                          className="shrink-0 rounded border border-slate-300 bg-white px-2.5 py-1 text-[11px] font-medium text-slate-800 hover:bg-slate-50"
                        >
                          {t('officerCommandCenter.openAction')}
                        </button>
                      </li>
                    ))}
                  </ul>
                )}
              </section>

              <section className="rounded-lg border border-[var(--ls-border)] bg-white p-5 shadow-xs space-y-3">
                <div className="flex items-center justify-between">
                  <h2 className="text-sm font-semibold text-[var(--ls-ink)]">
                    Recent Activity
                  </h2>
                  {data && data.recent_activity.length > 0 ? (
                    <span className="rounded-full bg-[var(--ls-surface-subtle)] px-2 py-0.5 font-mono text-[10px] font-semibold text-[var(--ls-muted)]">
                      {data.recent_activity.length}
                    </span>
                  ) : null}
                </div>
                {data && data.recent_activity.length === 0 ? (
                  <p className="rounded border border-dashed border-slate-200 p-4 text-center text-xs text-slate-500">
                    {t('officerCommandCenter.recentActivityEmpty')}
                  </p>
                ) : (
                  <ul className="max-h-[340px] divide-y divide-slate-100 overflow-y-auto rounded border border-slate-200">
                    {(data?.recent_activity ?? []).map((act) => (
                      <li key={act.event_id} className="p-3 text-xs">
                        <button
                          type="button"
                          onClick={() => navigateSpa(`/officer/grievances/${encodeURIComponent(act.tracking_ref)}`)}
                          className="flex w-full items-center justify-between gap-3 text-left hover:opacity-80"
                        >
                          <span className="min-w-0 truncate text-sm text-slate-800">
                            {formatActivitySummary(act.summary, act.event_type)}
                          </span>
                          <span className="shrink-0 whitespace-nowrap text-[11px] text-slate-500 tabular-nums">
                            {formatCompactActivityTime(act.occurred_at)}
                          </span>
                        </button>
                      </li>
                    ))}
                  </ul>
                )}
              </section>
            </div>

            {/* Embedded Scheduling Summary */}
            <OfficerSchedulingPanel
              departmentId={selectedDeptId || undefined}
              onScheduleChanged={() => void loadCommandCenter()}
            />

            {/* Group 3: Contractor Assignment & Multi-Channel Automation Summary */}
            <ContractorAutomationPanel
              departmentId={selectedDeptId || undefined}
              allowCreate={false}
              onMutated={() => void loadCommandCenter()}
            />
          </>
        ) : null}
      </div>
    </WorkspaceShell>
  )
}

export const OfficerCommandCenterPage: React.FC = () => (
  <AccessibilityProvider>
    <LocaleProvider>
      <OfficerCommandCenterContent />
    </LocaleProvider>
  </AccessibilityProvider>
)
