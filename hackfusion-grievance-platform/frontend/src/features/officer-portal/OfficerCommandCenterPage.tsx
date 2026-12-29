import React, { useCallback, useContext, useEffect, useState } from 'react'
import { AccessibilityProvider } from '../../accessibility/AccessibilityContext'
import { StatusBadge, type BadgeTone } from '../../components/ui'
import { WorkspaceShell } from '../../components/WorkspaceShell'
import { LocaleProvider } from '../../i18n/LocaleContext'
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

export const OfficerCommandCenterContent: React.FC = () => {
  const { formatDateTime } = useLocale()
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
      setError(err instanceof Error ? err.message : 'Unable to load Officer Command Center.')
    } finally {
      setLoading(false)
    }
  }, [selectedDeptId])

  useEffect(() => {
    if (!authSession?.isAuthenticated) return
    void loadCommandCenter()
  }, [authSession?.isAuthenticated, authSession?.userId, loadCommandCenter])

  if (authChecking) {
    return <OfficerShellSkeleton label="Loading Officer Command Center..." activePath="/officer" />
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

  return (
    <WorkspaceShell
      workspaceLabel="OFFICER WORKSPACE"
      breadcrumb="LOKSUNO / OFFICER / COMMAND CENTER"
      title="Officer Command Center"
      subtitle="Live operational overview of assigned grievances, public-safety priorities, SLA health, departmental workload, and pending actions."
      navItems={getOfficerNavItems('/officer', { isAdmin })}
      userMenuItems={getOfficerUserMenuItems()}
      userLabel={authSession.email}
      onSignOut={() => void signOutAndRedirectToLogin('/officer')}
      showEmergencyCall={false}
    >
      <div className="space-y-6">
        {/* Top Control & Quick Navigation Strip */}
        <section className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-[var(--ls-border)] bg-white p-4 shadow-xs">
          <div className="flex flex-wrap items-center gap-2">
            <label htmlFor="cc-dept-filter" className="text-xs font-medium text-[var(--ls-ink)]">
              Department Scope:
            </label>
            <select
              id="cc-dept-filter"
              value={selectedDeptId}
              onChange={(e) => setSelectedDeptId(e.target.value)}
              className="rounded border border-[var(--ls-border)] bg-white px-2.5 py-1.5 text-xs text-[var(--ls-ink)]"
            >
              <option value="">All Authorized Departments</option>
              {(data?.permitted_departments ?? []).map((d) =>
                d.department_id ? (
                  <option key={d.assignment_id} value={d.department_id}>
                    {d.department_name || d.department_code}
                    {d.jurisdiction_name ? ` (${d.jurisdiction_name})` : ''}
                  </option>
                ) : null,
              )}
            </select>
            <button
              type="button"
              onClick={() => void loadCommandCenter()}
              className="rounded border border-[var(--ls-border)] bg-white px-3 py-1.5 text-xs font-medium text-[var(--ls-ink)] hover:bg-[var(--ls-surface-paper)]"
            >
              Refresh Metrics
            </button>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              onClick={() => navigateSpa('/officer/grievances')}
              className="rounded bg-[#24586D] px-3 py-1.5 text-xs font-medium text-white hover:bg-[#1E4B5D]"
            >
              Open Command Queue
            </button>
            <button
              type="button"
              onClick={() => navigateSpa('/officer/calendar')}
              className="rounded border border-[var(--ls-border)] bg-white px-3 py-1.5 text-xs font-medium text-[var(--ls-ink)] hover:bg-[var(--ls-surface-paper)]"
            >
              Field Scheduling &amp; Calendar
            </button>
            <button
              type="button"
              onClick={() => navigateSpa('/officer/work-orders')}
              className="rounded border border-[var(--ls-border)] bg-white px-3 py-1.5 text-xs font-medium text-[var(--ls-ink)] hover:bg-[var(--ls-surface-paper)]"
            >
              Work Orders &amp; Contractors
            </button>
            <button
              type="button"
              onClick={() => navigateSpa('/officer/inbox')}
              className="rounded border border-[var(--ls-border)] bg-white px-3 py-1.5 text-xs font-medium text-[var(--ls-ink)] hover:bg-[var(--ls-surface-paper)]"
            >
              Review Inbox
            </button>
            <button
              type="button"
              onClick={() => navigateSpa('/officer/insights?tab=workload')}
              className="rounded border border-[var(--ls-border)] bg-white px-3 py-1.5 text-xs font-medium text-[var(--ls-ink)] hover:bg-[var(--ls-surface-paper)]"
            >
              Workload &amp; Insights
            </button>
          </div>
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
              Retry
            </button>
          </div>
        ) : null}

        {loading && !data ? (
          <OfficerContentSkeleton label="Loading live dashboard metrics..." />
        ) : m ? (
          <>
            {/* 9 Required Operational KPIs */}
            <section aria-label="Officer Command Metrics" className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-5">
              {[
                { label: 'Total Assigned to You', value: m.total_assigned, accent: 'text-[#14213d]' },
                { label: 'Newly Received', value: m.newly_received, accent: 'text-sky-800' },
                { label: 'Pending Review', value: m.pending_review, accent: 'text-amber-800' },
                { label: 'High Priority Active', value: m.high_priority, accent: 'text-orange-700' },
                { label: 'Critical Public Safety', value: m.critical_public_safety, accent: 'text-red-700' },
                { label: 'In Progress', value: m.in_progress, accent: 'text-[#24586D]' },
                { label: 'Overdue Cases', value: m.overdue, accent: 'text-red-700' },
                { label: 'Resolved / Closed', value: m.resolved, accent: 'text-emerald-700' },
                { label: 'Awaiting Verification', value: m.awaiting_verification, accent: 'text-indigo-700' },
                { label: 'Total In Scope', value: m.total_in_scope, accent: 'text-slate-800' },
              ].map((card) => (
                <div
                  key={card.label}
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
                    SLA Performance Overview
                  </h2>
                  <span className="font-mono text-xs font-semibold text-[#24586D]">
                    {sla?.on_track_pct !== null && sla?.on_track_pct !== undefined
                      ? `${sla.on_track_pct}% Within SLA`
                      : 'No tracked SLA deadlines'}
                  </span>
                </div>
                <div className="grid grid-cols-2 gap-2.5 text-xs sm:grid-cols-3">
                  <div className="rounded border border-emerald-200 bg-emerald-50 p-3">
                    <span className="block text-emerald-900">On Track</span>
                    <span className="font-mono text-lg font-semibold text-emerald-950">
                      {sla?.on_track ?? 0}
                    </span>
                  </div>
                  <div className="rounded border border-amber-200 bg-amber-50 p-3">
                    <span className="block text-amber-900">Due &lt;= 24h</span>
                    <span className="font-mono text-lg font-semibold text-amber-950">
                      {sla?.due_soon_24h ?? 0}
                    </span>
                  </div>
                  <div className="rounded border border-red-200 bg-red-50 p-3">
                    <span className="block text-red-900">Overdue</span>
                    <span className="font-mono text-lg font-semibold text-red-950">
                      {sla?.overdue ?? 0}
                    </span>
                  </div>
                  <div className="rounded border border-rose-200 bg-rose-50 p-3">
                    <span className="block text-rose-900">Critical Ack Overdue</span>
                    <span className="font-mono text-lg font-semibold text-rose-950">
                      {sla?.critical_ack_overdue ?? 0}
                    </span>
                  </div>
                  <div className="rounded border border-slate-200 bg-slate-50 p-3">
                    <span className="block text-slate-700">Open Escalations</span>
                    <span className="font-mono text-lg font-semibold text-slate-900">
                      {sla?.escalations_open ?? 0}
                    </span>
                  </div>
                  <div className="rounded border border-slate-200 bg-slate-50 p-3">
                    <span className="block text-slate-700">No SLA Set</span>
                    <span className="font-mono text-lg font-semibold text-slate-900">
                      {sla?.no_sla ?? 0}
                    </span>
                  </div>
                </div>
              </section>

              <section className="rounded-lg border border-[var(--ls-border)] bg-white p-5 shadow-xs space-y-3">
                <h2 className="text-sm font-semibold text-[var(--ls-ink)]">
                  Priority Distribution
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
                          <span className="font-medium text-[var(--ls-ink)]">{item.priority}</span>
                          <span className="font-mono text-[11px] text-[var(--ls-muted)]">
                            {item.active_count} active / {item.total_count} total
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
                Department-Wise Workload
              </h2>
              {data && data.department_workload.length === 0 ? (
                <p className="text-xs text-[var(--ls-muted)]">No department grievance records in current scope.</p>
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
                        <th className="py-2.5 pr-4 font-medium">Department</th>
                        <th className="py-2.5 px-2 text-right font-medium">Total</th>
                        <th className="py-2.5 px-2 text-right font-medium">Active</th>
                        <th className="py-2.5 px-2 text-right font-medium">Overdue</th>
                        <th className="py-2.5 px-2 text-right font-medium">Critical / High</th>
                        <th className="py-2.5 px-2 text-right font-medium">Unassigned</th>
                        <th className="py-2.5 pl-2 pr-1 text-right font-medium">Resolved</th>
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

            {/* Pending Actions & Recent Activity (capped to ~4-5 visible items with scroll) */}
            <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
              <section className="rounded-lg border border-[var(--ls-border)] bg-white p-5 shadow-xs space-y-3">
                <div className="flex items-center justify-between">
                  <h2 className="text-sm font-semibold text-[var(--ls-ink)]">
                    Pending Actions Requiring Officer Attention
                  </h2>
                  {data && data.pending_actions.length > 0 ? (
                    <span className="rounded-full bg-[var(--ls-surface-subtle)] px-2 py-0.5 font-mono text-[10px] font-semibold text-[var(--ls-muted)]">
                      {data.pending_actions.length}
                    </span>
                  ) : null}
                </div>
                {data && data.pending_actions.length === 0 ? (
                  <p className="rounded border border-dashed border-slate-200 p-4 text-center text-xs text-slate-500">
                    All open cases are progressing within SLA — no urgent action blockers right now.
                  </p>
                ) : (
                  <ul className="max-h-[340px] divide-y divide-slate-100 overflow-y-auto rounded border border-slate-200">
                    {(data?.pending_actions ?? []).map((pa) => (
                      <li key={pa.action_id} className="flex items-center justify-between gap-2 p-3 text-xs">
                        <div className="min-w-0 flex-1">
                          <div className="flex flex-wrap items-center gap-1.5">
                            <span translate="no" className="notranslate font-mono font-semibold text-[#24586D]">
                              {pa.tracking_ref}
                            </span>
                            <StatusBadge label={pa.action_kind.replace(/_/g, ' ')} tone={actionTone(pa.action_kind)} />
                          </div>
                          <p className="mt-0.5 truncate font-medium text-slate-900">{pa.title}</p>
                          <p className="text-[11px] text-slate-500">{pa.action_label}</p>
                        </div>
                        <button
                          type="button"
                          onClick={() => navigateSpa(`/officer/grievances/${encodeURIComponent(pa.tracking_ref)}`)}
                          className="shrink-0 rounded border border-slate-300 bg-white px-2.5 py-1 text-[11px] font-medium text-slate-800 hover:bg-slate-50"
                        >
                          Open
                        </button>
                      </li>
                    ))}
                  </ul>
                )}
              </section>

              <section className="rounded-lg border border-[var(--ls-border)] bg-white p-5 shadow-xs space-y-3">
                <div className="flex items-center justify-between">
                  <h2 className="text-sm font-semibold text-[var(--ls-ink)]">
                    Recent Grievance Activity
                  </h2>
                  {data && data.recent_activity.length > 0 ? (
                    <span className="rounded-full bg-[var(--ls-surface-subtle)] px-2 py-0.5 font-mono text-[10px] font-semibold text-[var(--ls-muted)]">
                      {data.recent_activity.length}
                    </span>
                  ) : null}
                </div>
                {data && data.recent_activity.length === 0 ? (
                  <p className="rounded border border-dashed border-slate-200 p-4 text-center text-xs text-slate-500">
                    No recent activity recorded yet.
                  </p>
                ) : (
                  <ul className="max-h-[340px] divide-y divide-slate-100 overflow-y-auto rounded border border-slate-200">
                    {(data?.recent_activity ?? []).map((act) => (
                      <li key={act.event_id} className="p-3 text-xs">
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <button
                            type="button"
                            onClick={() => navigateSpa(`/officer/grievances/${encodeURIComponent(act.tracking_ref)}`)}
                            className="font-mono font-semibold text-[#24586D] hover:underline"
                          >
                            {act.tracking_ref}
                          </button>
                          <span className="font-mono text-[10px] text-slate-500">
                            {formatDateTime(act.occurred_at)}
                          </span>
                        </div>
                        <p className="mt-0.5 text-slate-800">{act.summary}</p>
                        <p className="text-[11px] text-slate-500">
                          {act.event_type} · {act.actor_kind}
                        </p>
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
