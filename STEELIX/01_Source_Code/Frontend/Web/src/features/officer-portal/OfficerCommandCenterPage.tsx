import React, { useCallback, useContext, useEffect, useState } from 'react'
import { AccessibilityProvider } from '../../accessibility/AccessibilityContext'
import type { BadgeTone } from '../../components/ui'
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
import { CountUp, FigureRow, GrowBar, SliceRing } from './officerVisuals'
import { PANEL, VISUAL_COLORS } from './officerVisualTokens'

const ACTION_COLORS: Record<BadgeTone, string> = {
  danger: VISUAL_COLORS.late,
  warning: VISUAL_COLORS.soon,
  info: VISUAL_COLORS.brand,
  success: VISUAL_COLORS.good,
  neutral: VISUAL_COLORS.none,
}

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
    .replace(/\bSla\b/g, 'SLA')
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
  // GRIEVANCE_SUBMITTED (SUCCEEDED) -> Grievance submitted
  if (/^[A-Z][A-Z0-9_]+(\s*\([A-Z_]+\))?$/.test(raw)) {
    const words = raw.replace(/\s*\(SUCCEEDED\)/, '').replace(/_/g, ' ').toLowerCase()
    return words.charAt(0).toUpperCase() + words.slice(1)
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
      <div className="space-y-5">
        <header className="grid gap-x-6 gap-y-3 sm:grid-cols-[minmax(0,1fr)_auto] sm:items-center">
          <div className="min-w-0 space-y-1.5">
            <h1 className="ls-serif break-words text-2xl font-semibold leading-tight tracking-tight text-[var(--ls-ink)] sm:text-[28px]">
              {welcomeMessage}
            </h1>
            <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-sm leading-snug">
              {uniqueDepartments.length > 1 ? (
                <>
                  <label htmlFor="cc-dept-filter" className="text-[var(--ls-muted)]">
                    {t('officerCommandCenter.departmentScope')}
                  </label>
                  <select
                    id="cc-dept-filter"
                    value={selectedDeptId}
                    onChange={(e) => setSelectedDeptId(e.target.value)}
                    className="h-9 min-w-0 max-w-full rounded-lg border border-[var(--ls-divider)] bg-[var(--ls-surface)] px-2.5 text-sm text-[var(--ls-ink)]"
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
                  <span className="text-[var(--ls-muted)]">{t('officerCommandCenter.departmentScope')}</span>
                  <span className="min-w-0 break-words font-medium text-[var(--ls-ink)]">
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
          </div>
          <button
            type="button"
            onClick={() => void loadCommandCenter()}
            className="h-9 justify-self-start rounded-lg border border-[var(--ls-divider)] bg-[var(--ls-surface)] px-3 text-sm font-medium text-[var(--ls-ink)] transition-colors hover:bg-[var(--ls-hover)] sm:justify-self-end"
          >
            {t('officerCommandCenter.refreshMetrics')}
          </button>
        </header>

        {error ? (
          <div
            role="alert"
            className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-[var(--ls-state-danger-border)] bg-[var(--ls-state-danger-bg)] px-4 py-3 text-sm text-[var(--ls-state-danger-fg)]"
          >
            <span>{error}</span>
            <button
              type="button"
              onClick={() => void loadCommandCenter()}
              className="rounded-lg border border-[var(--ls-state-danger-border)] bg-[var(--ls-surface)] px-3 py-1.5 font-medium"
            >
              {t('common.retry')}
            </button>
          </div>
        ) : null}

        {loading && !data ? (
          <OfficerContentSkeleton label={t('officerCommandCenter.loadingMetrics')} />
        ) : m ? (
          <>
            {/* Caseload, deadlines and priority in one panel */}
            <div className={`grid divide-y divide-[var(--ls-divider)] lg:grid-cols-[1.25fr_1.1fr_1fr] lg:divide-x lg:divide-y-0 ${PANEL}`}>
              <section aria-label={t('officerCommandCenter.metricsAriaLabel')} className="space-y-5 p-5 sm:p-7">
                <div className="flex items-end justify-between gap-4">
                  <p className="flex flex-col-reverse">
                    <span className="mt-2 text-sm text-[var(--ls-muted)]">{t('officerCommandCenter.kpiTotalInScope')}</span>
                    <span className="ls-serif text-[64px] font-semibold leading-[0.9] tracking-tight lining-nums tabular-nums text-[var(--ls-ink)]"><CountUp value={m.total_in_scope} /></span>
                  </p>
                  <p className="flex flex-col-reverse text-right">
                    <span className="mt-2 text-sm text-[var(--ls-muted)]">{t('officerCommandCenter.kpiTotalAssigned')}</span>
                    <span className="ls-serif text-[34px] font-semibold leading-none lining-nums tabular-nums text-[var(--ls-brand)]"><CountUp value={m.total_assigned} /></span>
                  </p>
                </div>
                <dl className="space-y-3">
                  {[
                    { key: 'newly_received', label: t('officerCommandCenter.kpiNewlyReceived'), value: m.newly_received },
                    { key: 'pending_review', label: t('officerCommandCenter.kpiPendingReview'), value: m.pending_review },
                    { key: 'in_progress', label: t('officerCommandCenter.kpiInProgress'), value: m.in_progress },
                    { key: 'awaiting_verification', label: t('officerCommandCenter.kpiAwaitingVerification'), value: m.awaiting_verification },
                    { key: 'resolved', label: t('officerCommandCenter.kpiResolved'), value: m.resolved },
                  ].map((row, order) => (
                    <div key={row.key} title={`${row.label}: ${row.value} / ${m.total_in_scope}`} className="grid grid-cols-[minmax(0,9.5rem)_1fr_2rem] items-center gap-3 text-sm">
                      <dt className="text-[var(--ls-ink-secondary)]">{row.label}</dt>
                      <GrowBar value={row.value} max={Math.max(1, m.total_in_scope)} order={order} color={row.key === 'resolved' ? VISUAL_COLORS.good : VISUAL_COLORS.brand} />
                      <dd className={`text-right font-semibold tabular-nums ${row.value ? 'text-[var(--ls-ink)]' : 'text-[var(--ls-muted)]'}`}>{row.value}</dd>
                    </div>
                  ))}
                </dl>
                <FigureRow
                  className="border-t border-[var(--ls-divider)] pt-5"
                  figures={[
                    { label: t('officerCommandCenter.kpiHighPriority'), value: m.high_priority, alert: 'soon' },
                    { label: t('officerCommandCenter.kpiCriticalSafety'), value: m.critical_public_safety, alert: 'late' },
                    { label: t('officerCommandCenter.kpiOverdue'), value: m.overdue, alert: 'late' },
                  ]}
                />
              </section>

              <section className="flex flex-col gap-6 p-5 sm:p-7">
                <h2 className="text-base font-semibold text-[var(--ls-ink)]">{t('officerCommandCenter.slaOverviewTitle')}</h2>
                <SliceRing
                  caption={
                    sla?.on_track_pct !== null && sla?.on_track_pct !== undefined
                      ? t('officerCommandCenter.withinSlaPct', { pct: sla.on_track_pct })
                      : t('officerCommandCenter.noTrackedSla')
                  }
                  slices={[
                    { key: 'on_track', label: t('officerCommandCenter.slaOnTrack'), value: sla?.on_track ?? 0, color: VISUAL_COLORS.good },
                    { key: 'due_soon', label: t('officerCommandCenter.slaDueSoon'), value: sla?.due_soon_24h ?? 0, color: VISUAL_COLORS.soon },
                    { key: 'overdue', label: t('officerCommandCenter.slaOverdue'), value: sla?.overdue ?? 0, color: VISUAL_COLORS.late },
                    { key: 'no_sla', label: t('officerCommandCenter.slaNoSla'), value: sla?.no_sla ?? 0, color: VISUAL_COLORS.none },
                  ]}
                />
                <FigureRow
                  className="mt-auto border-t border-[var(--ls-divider)] pt-5"
                  figures={[
                    { label: t('officerCommandCenter.slaOpenEscalations'), value: sla?.escalations_open ?? 0, alert: 'soon' },
                    { label: t('officerCommandCenter.slaCriticalAckOverdue'), value: sla?.critical_ack_overdue ?? 0, alert: 'late' },
                  ]}
                />
              </section>

              <section className="flex flex-col gap-6 p-5 sm:p-7">
                <h2 className="text-base font-semibold text-[var(--ls-ink)]">{t('officerCommandCenter.priorityDistributionTitle')}</h2>
                <ul className="flex flex-1 flex-col justify-between gap-5">
                  {(data?.priority_distribution ?? [])
                    .filter((item) => item.total_count > 0 || ['CRITICAL', 'HIGH', 'MEDIUM', 'LOW'].includes(item.priority))
                    .map((item, order) => (
                      <li key={item.priority} className="space-y-2.5 text-sm">
                        <div className="flex items-baseline justify-between gap-3">
                          <span className={item.total_count ? 'font-medium text-[var(--ls-ink)]' : 'text-[var(--ls-muted)]'}>
                            {translatePriorityLevel(tDynamic, item.priority)}
                          </span>
                          <span className="text-xs tabular-nums text-[var(--ls-muted)]">
                            {t('officerCommandCenter.priorityActiveTotal', {
                              active: item.active_count,
                              total: item.total_count,
                            })}
                          </span>
                        </div>
                        <GrowBar
                          value={item.total_count}
                          max={maxPriorityCount}
                          order={order}
                          className="h-3"
                          color={
                            item.priority === 'CRITICAL'
                              ? VISUAL_COLORS.late
                              : item.priority === 'HIGH'
                                ? VISUAL_COLORS.soon
                                : item.priority === 'MEDIUM'
                                  ? VISUAL_COLORS.brand
                                  : VISUAL_COLORS.none
                          }
                        />
                      </li>
                    ))}
                </ul>
              </section>
            </div>

            {/* What to do next, then what just happened */}
            <div className="grid grid-cols-1 gap-5 lg:grid-cols-[minmax(0,1.25fr)_minmax(0,1fr)]">
              <section className={`${PANEL} min-w-0 p-5 sm:p-6`}>
                <h2 className="flex items-center gap-2 text-base font-semibold text-[var(--ls-ink)]">
                  Needs Attention
                  {data && data.pending_actions.length > 0 ? (
                    <span className="text-sm font-medium tabular-nums text-[var(--ls-muted)]">{data.pending_actions.length}</span>
                  ) : null}
                </h2>
                {data && data.pending_actions.length === 0 ? (
                  <p className="mt-3 text-sm text-[var(--ls-muted)]">{t('officerCommandCenter.pendingActionsEmpty')}</p>
                ) : (
                  <ul className="-mx-2 mt-2 max-h-[372px] overflow-y-auto">
                    {(data?.pending_actions ?? []).map((pa) => (
                      <li key={pa.action_id} className="flex items-center gap-3 rounded-lg px-2 py-2.5 hover:bg-[var(--ls-hover)]">
                        <span
                          aria-hidden="true"
                          className="h-8 w-1 shrink-0 rounded-full"
                          style={{ background: ACTION_COLORS[actionTone(pa.action_kind)] }}
                        />
                        <div className="min-w-0 flex-1">
                          <p className="truncate text-sm font-medium text-[var(--ls-ink)]">{pa.title}</p>
                          <p className="text-xs text-[var(--ls-muted)]">{toTitleCase(pa.action_kind)}</p>
                        </div>
                        <button
                          type="button"
                          onClick={() => navigateSpa(`/officer/grievances/${encodeURIComponent(pa.tracking_ref)}`)}
                          className="shrink-0 rounded-lg px-3 py-1.5 text-sm font-semibold text-[var(--ls-brand)] transition-colors hover:bg-[var(--ls-selected)]"
                        >
                          {t('officerCommandCenter.openAction')}
                        </button>
                      </li>
                    ))}
                  </ul>
                )}
              </section>

              <section className={`${PANEL} min-w-0 p-5 sm:p-6`}>
                <h2 className="flex items-center gap-2 text-base font-semibold text-[var(--ls-ink)]">
                  Recent Activity
                  {data && data.recent_activity.length > 0 ? (
                    <span className="text-sm font-medium tabular-nums text-[var(--ls-muted)]">{data.recent_activity.length}</span>
                  ) : null}
                </h2>
                {data && data.recent_activity.length === 0 ? (
                  <p className="mt-3 text-sm text-[var(--ls-muted)]">{t('officerCommandCenter.recentActivityEmpty')}</p>
                ) : (
                  <ul className="-mx-2 mt-2 max-h-[372px] overflow-y-auto">
                    {(data?.recent_activity ?? []).map((act) => (
                      <li key={act.event_id} className="relative before:absolute before:bottom-0 before:left-[11px] before:top-0 before:w-px before:bg-[var(--ls-divider)]">
                        <button
                          type="button"
                          onClick={() => navigateSpa(`/officer/grievances/${encodeURIComponent(act.tracking_ref)}`)}
                          className="relative flex w-full items-center gap-3 rounded-lg px-2 py-2 text-left hover:bg-[var(--ls-hover)]"
                        >
                          <span aria-hidden="true" className="h-2 w-2 shrink-0 rounded-full bg-[var(--ls-border-strong)] ring-4 ring-[var(--ls-surface)]" />
                          <span className="min-w-0 flex-1 truncate text-sm text-[var(--ls-ink)]">
                            {formatActivitySummary(act.summary, act.event_type)}
                          </span>
                          <span className="shrink-0 whitespace-nowrap text-xs tabular-nums text-[var(--ls-muted)]">
                            {formatCompactActivityTime(act.occurred_at)}
                          </span>
                        </button>
                      </li>
                    ))}
                  </ul>
                )}
              </section>
            </div>

            {/* Department-wise workload */}
            <section className={`${PANEL} p-5 sm:p-6`}>
              <h2 className="text-base font-semibold text-[var(--ls-ink)]">{t('officerCommandCenter.departmentWorkloadTitle')}</h2>
              {data && data.department_workload.length === 0 ? (
                <p className="mt-3 text-sm text-[var(--ls-muted)]">{t('officerCommandCenter.departmentWorkloadEmpty')}</p>
              ) : (
                <div className="mt-2 overflow-x-auto">
                  <table className="w-full min-w-[620px] text-left text-sm">
                    <thead>
                      <tr className="text-xs text-[var(--ls-muted)]">
                        <th scope="col" className="py-2 pr-4 font-medium">{t('officerCommandCenter.colDepartment')}</th>
                        {[
                          t('officerCommandCenter.colTotal'),
                          t('officerCommandCenter.colActive'),
                          t('officerCommandCenter.colUnassigned'),
                          t('officerCommandCenter.colCriticalHigh'),
                          t('officerCommandCenter.colOverdue'),
                          t('officerCommandCenter.colResolved'),
                        ].map((heading) => (
                          <th key={heading} scope="col" className="w-[11%] px-2 py-2 text-right font-medium">{heading}</th>
                        ))}
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-[var(--ls-divider)] border-t border-[var(--ls-divider)]">
                      {(data?.department_workload ?? []).map((dw) => (
                        <tr key={dw.department_id}>
                          <td className="truncate py-3 pr-4 font-medium text-[var(--ls-ink)]" title={dw.department_name}>
                            {dw.department_name}
                          </td>
                          {[
                            { key: 'total', value: dw.total_count, tone: '' },
                            { key: 'active', value: dw.active_count, tone: '' },
                            { key: 'unassigned', value: dw.unassigned_count, tone: 'text-[var(--ls-state-warning-fg)]' },
                            { key: 'critical', value: dw.critical_high_count, tone: '' },
                            { key: 'overdue', value: dw.overdue_count, tone: 'text-[var(--ls-state-danger-fg)]' },
                            { key: 'resolved', value: dw.resolved_count, tone: 'text-[var(--ls-state-success-fg)]' },
                          ].map((cell) => (
                            <td
                              key={cell.key}
                              className={`px-2 py-3 text-right font-medium tabular-nums ${cell.value ? cell.tone || 'text-[var(--ls-ink)]' : 'text-[var(--ls-muted)]'}`}
                            >
                              {cell.value}
                            </td>
                          ))}
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </section>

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
