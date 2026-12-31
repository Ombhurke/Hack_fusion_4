import React, { useCallback, useContext, useEffect, useState } from 'react'
import {
  Activity,
  AlarmClock,
  ArrowRight,
  Building2,
  CircleCheck,
  ClipboardCheck,
  ClipboardList,
  Clock3,
  Flag,
  Inbox,
  RefreshCw,
  Timer,
  TriangleAlert,
  UserCheck,
} from 'lucide-react'
import { AccessibilityProvider } from '../../accessibility/AccessibilityContext'
import { DEFAULT_ICON_STROKE } from '../../components/icons/iconSizes'
import { Button, InlineNotice, Select, StatusBadge, type BadgeTone } from '../../components/ui'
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
  }, [selectedDeptId, t])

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
      <div className="min-h-screen bg-[var(--ls-canvas)]">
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

  const kpiCards = m
    ? [
        { key: 'total_assigned', label: t('officerCommandCenter.kpiTotalAssigned'), value: m.total_assigned, icon: UserCheck, tone: 'text-[var(--ls-heading)]' },
        { key: 'newly_received', label: t('officerCommandCenter.kpiNewlyReceived'), value: m.newly_received, icon: Inbox, tone: 'text-[var(--ls-heading)]' },
        { key: 'pending_review', label: t('officerCommandCenter.kpiPendingReview'), value: m.pending_review, icon: Clock3, tone: 'text-[var(--ls-state-warning-fg)]' },
        { key: 'high_priority', label: t('officerCommandCenter.kpiHighPriority'), value: m.high_priority, icon: Flag, tone: 'text-[var(--ls-state-warning-fg)]' },
        { key: 'critical_public_safety', label: t('officerCommandCenter.kpiCriticalSafety'), value: m.critical_public_safety, icon: TriangleAlert, tone: 'text-[var(--ls-state-danger-fg)]' },
        { key: 'in_progress', label: t('officerCommandCenter.kpiInProgress'), value: m.in_progress, icon: Activity, tone: 'text-[var(--ls-state-info-fg)]' },
        { key: 'overdue', label: t('officerCommandCenter.kpiOverdue'), value: m.overdue, icon: AlarmClock, tone: 'text-[var(--ls-state-danger-fg)]' },
        { key: 'resolved', label: t('officerCommandCenter.kpiResolved'), value: m.resolved, icon: CircleCheck, tone: 'text-[var(--ls-state-success-fg)]' },
        { key: 'awaiting_verification', label: t('officerCommandCenter.kpiAwaitingVerification'), value: m.awaiting_verification, icon: ClipboardCheck, tone: 'text-[var(--ls-heading)]' },
        { key: 'total_in_scope', label: t('officerCommandCenter.kpiTotalInScope'), value: m.total_in_scope, icon: ClipboardList, tone: 'text-[var(--ls-heading)]' },
      ]
    : []

  return (
    <WorkspaceShell
      workspaceLabel={t('officerNav.workspaceLabel')}
      title={welcomeMessage}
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
        {/* Top Scope & Refresh Bar */}
        <section className="flex flex-wrap items-center justify-between gap-3 rounded-[var(--ls-radius-card)] border border-[var(--ls-border)] bg-[var(--ls-surface)] px-4 py-3">
          <div className="flex flex-wrap items-center gap-2.5">
            <Building2 size={15} strokeWidth={DEFAULT_ICON_STROKE} aria-hidden="true" className="shrink-0 text-[var(--ls-muted)]" />
            {uniqueDepartments.length > 1 ? (
              <>
                <label htmlFor="cc-dept-filter" className="text-xs font-medium text-[var(--ls-ink-secondary)]">
                  {t('officerCommandCenter.departmentScope')}
                </label>
                <div className="min-w-[200px]">
                  <Select
                    id="cc-dept-filter"
                    value={selectedDeptId}
                    onChange={(e) => setSelectedDeptId(e.target.value)}
                  >
                    <option value="">{t('officerCommandCenter.allAuthorizedDepartments')}</option>
                    {uniqueDepartments.map((d) => (
                      <option key={d.assignment_id} value={d.department_id}>
                        {d.department_name || d.department_code}
                        {d.jurisdiction_name ? ` (${d.jurisdiction_name})` : ''}
                      </option>
                    ))}
                  </Select>
                </div>
              </>
            ) : (
              <>
                <span className="text-xs font-medium text-[var(--ls-muted)]">
                  {t('officerCommandCenter.departmentScope')}
                </span>
                <span className="inline-flex items-center rounded-[var(--ls-radius-badge)] border border-[var(--ls-border)] bg-[var(--ls-surface-subtle)] px-2.5 py-1 text-xs font-medium text-[var(--ls-ink)]">
                  {uniqueDepartments.length === 1
                    ? `${uniqueDepartments[0].department_name || uniqueDepartments[0].department_code}${uniqueDepartments[0].jurisdiction_name
                      ? ` (${uniqueDepartments[0].jurisdiction_name})`
                      : ''
                    }`
                    : t('officerCommandCenter.assignedScope')}
                </span>
              </>
            )}
          </div>

          <Button
            size="sm"
            variant="secondary"
            loading={loading}
            leadingIcon={<RefreshCw size={14} strokeWidth={DEFAULT_ICON_STROKE} />}
            onClick={() => void loadCommandCenter()}
          >
            {t('officerCommandCenter.refreshMetrics')}
          </Button>
        </section>

        {error ? (
          <InlineNotice
            tone="danger"
            description={error}
            actionLabel={t('common.retry')}
            onAction={() => void loadCommandCenter()}
          />
        ) : null}

        {loading && !data ? (
          <OfficerContentSkeleton label={t('officerCommandCenter.loadingMetrics')} />
        ) : m ? (
          <>
            {/* 10 Operational KPIs — calm monochromatic Geist metric cards */}
            <section
              aria-label={t('officerCommandCenter.metricsAriaLabel')}
              className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-5"
            >
              {kpiCards.map((card) => {
                const Icon = card.icon
                return (
                  <div
                    key={card.key}
                    className="rounded-[var(--ls-radius-card)] border border-[var(--ls-border)] bg-[var(--ls-surface)] p-4"
                  >
                    <div className="flex items-start justify-between gap-2">
                      <span className="text-xs font-medium text-[var(--ls-ink-secondary)]">
                        {card.label}
                      </span>
                      <Icon
                        size={15}
                        strokeWidth={DEFAULT_ICON_STROKE}
                        aria-hidden="true"
                        className="shrink-0 text-[var(--ls-muted)]"
                      />
                    </div>
                    <span className={`ls-kpi-value mt-2 block text-2xl leading-8 ${card.tone}`}>
                      {card.value}
                    </span>
                  </div>
                )
              })}
            </section>

            {/* SLA Performance Overview + Priority Distribution */}
            <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
              <section className="space-y-4 rounded-[var(--ls-radius-card)] border border-[var(--ls-border)] bg-[var(--ls-surface)] p-5">
                <div className="flex items-center justify-between gap-2">
                  <h2 className="flex items-center gap-2 text-sm font-medium text-[var(--ls-heading)]">
                    <Timer size={16} strokeWidth={DEFAULT_ICON_STROKE} aria-hidden="true" className="text-[var(--ls-muted)]" />
                    <span>{t('officerCommandCenter.slaOverviewTitle')}</span>
                  </h2>
                  <span className="ls-mono text-xs font-medium text-[var(--ls-ink-secondary)]">
                    {sla?.on_track_pct !== null && sla?.on_track_pct !== undefined
                      ? t('officerCommandCenter.withinSlaPct', { pct: sla.on_track_pct })
                      : t('officerCommandCenter.noTrackedSla')}
                  </span>
                </div>
                <div className="grid grid-cols-2 gap-2.5 text-xs sm:grid-cols-3">
                  <div className="rounded-[var(--ls-radius-button)] border border-[var(--ls-state-success-border)] bg-[var(--ls-state-success-bg)] p-3">
                    <span className="block text-[var(--ls-state-success-fg)]">{t('officerCommandCenter.slaOnTrack')}</span>
                    <span className="ls-mono mt-1 block text-lg font-medium text-[var(--ls-state-success-fg)]">
                      {sla?.on_track ?? 0}
                    </span>
                  </div>
                  <div className="rounded-[var(--ls-radius-button)] border border-[var(--ls-state-warning-border)] bg-[var(--ls-state-warning-bg)] p-3">
                    <span className="block text-[var(--ls-state-warning-fg)]">{t('officerCommandCenter.slaDueSoon')}</span>
                    <span className="ls-mono mt-1 block text-lg font-medium text-[var(--ls-state-warning-fg)]">
                      {sla?.due_soon_24h ?? 0}
                    </span>
                  </div>
                  <div className="rounded-[var(--ls-radius-button)] border border-[var(--ls-state-danger-border)] bg-[var(--ls-state-danger-bg)] p-3">
                    <span className="block text-[var(--ls-state-danger-fg)]">{t('officerCommandCenter.slaOverdue')}</span>
                    <span className="ls-mono mt-1 block text-lg font-medium text-[var(--ls-state-danger-fg)]">
                      {sla?.overdue ?? 0}
                    </span>
                  </div>
                  <div className="rounded-[var(--ls-radius-button)] border border-[var(--ls-state-danger-border)] bg-[var(--ls-state-danger-bg)] p-3">
                    <span className="block text-[var(--ls-state-danger-fg)]">{t('officerCommandCenter.slaCriticalAckOverdue')}</span>
                    <span className="ls-mono mt-1 block text-lg font-medium text-[var(--ls-state-danger-fg)]">
                      {sla?.critical_ack_overdue ?? 0}
                    </span>
                  </div>
                  <div className="rounded-[var(--ls-radius-button)] border border-[var(--ls-border)] bg-[var(--ls-surface-subtle)] p-3">
                    <span className="block text-[var(--ls-ink-secondary)]">{t('officerCommandCenter.slaOpenEscalations')}</span>
                    <span className="ls-mono mt-1 block text-lg font-medium text-[var(--ls-heading)]">
                      {sla?.escalations_open ?? 0}
                    </span>
                  </div>
                  <div className="rounded-[var(--ls-radius-button)] border border-[var(--ls-border)] bg-[var(--ls-surface-subtle)] p-3">
                    <span className="block text-[var(--ls-ink-secondary)]">{t('officerCommandCenter.slaNoSla')}</span>
                    <span className="ls-mono mt-1 block text-lg font-medium text-[var(--ls-heading)]">
                      {sla?.no_sla ?? 0}
                    </span>
                  </div>
                </div>
              </section>

              <section className="space-y-4 rounded-[var(--ls-radius-card)] border border-[var(--ls-border)] bg-[var(--ls-surface)] p-5">
                <h2 className="flex items-center gap-2 text-sm font-medium text-[var(--ls-heading)]">
                  <Flag size={16} strokeWidth={DEFAULT_ICON_STROKE} aria-hidden="true" className="text-[var(--ls-muted)]" />
                  <span>{t('officerCommandCenter.priorityDistributionTitle')}</span>
                </h2>
                <div className="space-y-3 text-xs">
                  {(data?.priority_distribution ?? []).map((item) => {
                    const widthPct = Math.round((item.total_count / maxPriorityCount) * 100)
                    const barColor =
                      item.priority === 'CRITICAL'
                        ? 'bg-[var(--ls-chart-series-6)]'
                        : item.priority === 'HIGH'
                          ? 'bg-[var(--ls-chart-series-4)]'
                          : item.priority === 'MEDIUM'
                            ? 'bg-[var(--ls-chart-series-2)]'
                            : 'bg-[var(--ls-neutral-400)]'
                    return (
                      <div key={item.priority} className="space-y-1.5">
                        <div className="flex items-center justify-between gap-2">
                          <span className="font-medium text-[var(--ls-ink)]">
                            {translatePriorityLevel(tDynamic, item.priority)}
                          </span>
                          <span className="ls-mono text-[11px] text-[var(--ls-muted)]">
                            {t('officerCommandCenter.priorityActiveTotal', {
                              active: item.active_count,
                              total: item.total_count,
                            })}
                          </span>
                        </div>
                        <div className="h-2 w-full overflow-hidden rounded-full bg-[var(--ls-surface-subtle)]">
                          <div className={`h-full rounded-full ${barColor}`} style={{ width: `${widthPct}%` }} />
                        </div>
                      </div>
                    )
                  })}
                </div>
              </section>
            </div>

            {/* Department-wise Workload */}
            <section className="space-y-3 rounded-[var(--ls-radius-card)] border border-[var(--ls-border)] bg-[var(--ls-surface)] p-5">
              <h2 className="flex items-center gap-2 text-sm font-medium text-[var(--ls-heading)]">
                <Building2 size={16} strokeWidth={DEFAULT_ICON_STROKE} aria-hidden="true" className="text-[var(--ls-muted)]" />
                <span>{t('officerCommandCenter.departmentWorkloadTitle')}</span>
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
                      <tr className="border-b border-[var(--ls-divider)] text-[var(--ls-muted)]">
                        <th className="py-2.5 pr-4 font-medium">{t('officerCommandCenter.colDepartment')}</th>
                        <th className="px-2 py-2.5 text-right font-medium">{t('officerCommandCenter.colTotal')}</th>
                        <th className="px-2 py-2.5 text-right font-medium">{t('officerCommandCenter.colActive')}</th>
                        <th className="px-2 py-2.5 text-right font-medium">{t('officerCommandCenter.colOverdue')}</th>
                        <th className="px-2 py-2.5 text-right font-medium">{t('officerCommandCenter.colCriticalHigh')}</th>
                        <th className="px-2 py-2.5 text-right font-medium">{t('officerCommandCenter.colUnassigned')}</th>
                        <th className="py-2.5 pl-2 pr-1 text-right font-medium">{t('officerCommandCenter.colResolved')}</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-[var(--ls-divider)]">
                      {(data?.department_workload ?? []).map((dw) => (
                        <tr key={dw.department_id} className="ls-transition-color hover:bg-[var(--ls-hover)]">
                          <td className="truncate py-2.5 pr-4 font-medium text-[var(--ls-ink)]" title={dw.department_name}>
                            {dw.department_name}
                          </td>
                          <td className="ls-mono px-2 py-2.5 text-right">{dw.total_count}</td>
                          <td className="ls-mono px-2 py-2.5 text-right">{dw.active_count}</td>
                          <td className="ls-mono px-2 py-2.5 text-right text-[var(--ls-state-danger-fg)]">{dw.overdue_count}</td>
                          <td className="ls-mono px-2 py-2.5 text-right">{dw.critical_high_count}</td>
                          <td className="ls-mono px-2 py-2.5 text-right">{dw.unassigned_count}</td>
                          <td className="ls-mono py-2.5 pl-2 pr-1 text-right text-[var(--ls-state-success-fg)]">{dw.resolved_count}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </section>

            {/* Pending Actions & Recent Activity */}
            <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
              <section className="space-y-3 rounded-[var(--ls-radius-card)] border border-[var(--ls-border)] bg-[var(--ls-surface)] p-5">
                <div className="flex items-center justify-between gap-2">
                  <h2 className="flex items-center gap-2 text-sm font-medium text-[var(--ls-heading)]">
                    <TriangleAlert size={16} strokeWidth={DEFAULT_ICON_STROKE} aria-hidden="true" className="text-[var(--ls-muted)]" />
                    <span>Needs Attention</span>
                  </h2>
                  {data && data.pending_actions.length > 0 ? (
                    <span className="rounded-[var(--ls-radius-badge)] border border-[var(--ls-border)] bg-[var(--ls-surface-subtle)] px-2 py-0.5 ls-mono text-[11px] font-medium text-[var(--ls-ink-secondary)]">
                      {data.pending_actions.length}
                    </span>
                  ) : null}
                </div>
                {data && data.pending_actions.length === 0 ? (
                  <p className="rounded-[var(--ls-radius-button)] border border-dashed border-[var(--ls-border-strong)] p-4 text-center text-xs text-[var(--ls-muted)]">
                    {t('officerCommandCenter.pendingActionsEmpty')}
                  </p>
                ) : (
                  <ul className="max-h-[340px] divide-y divide-[var(--ls-divider)] overflow-y-auto rounded-[var(--ls-radius-button)] border border-[var(--ls-border)]">
                    {(data?.pending_actions ?? []).map((pa) => (
                      <li key={pa.action_id} className="flex items-center justify-between gap-3 p-3 text-xs ls-transition-color hover:bg-[var(--ls-hover)]">
                        <div className="min-w-0 flex-1 space-y-1.5">
                          <StatusBadge label={toTitleCase(pa.action_kind)} tone={actionTone(pa.action_kind)} />
                          <p className="truncate text-sm font-medium text-[var(--ls-ink)]">{pa.title}</p>
                        </div>
                        <Button
                          size="sm"
                          variant="secondary"
                          trailingIcon={<ArrowRight size={13} strokeWidth={DEFAULT_ICON_STROKE} />}
                          onClick={() => navigateSpa(`/officer/grievances/${encodeURIComponent(pa.tracking_ref)}`)}
                        >
                          {t('officerCommandCenter.openAction')}
                        </Button>
                      </li>
                    ))}
                  </ul>
                )}
              </section>

              <section className="space-y-3 rounded-[var(--ls-radius-card)] border border-[var(--ls-border)] bg-[var(--ls-surface)] p-5">
                <div className="flex items-center justify-between gap-2">
                  <h2 className="flex items-center gap-2 text-sm font-medium text-[var(--ls-heading)]">
                    <Activity size={16} strokeWidth={DEFAULT_ICON_STROKE} aria-hidden="true" className="text-[var(--ls-muted)]" />
                    <span>Recent Activity</span>
                  </h2>
                  {data && data.recent_activity.length > 0 ? (
                    <span className="rounded-[var(--ls-radius-badge)] border border-[var(--ls-border)] bg-[var(--ls-surface-subtle)] px-2 py-0.5 ls-mono text-[11px] font-medium text-[var(--ls-ink-secondary)]">
                      {data.recent_activity.length}
                    </span>
                  ) : null}
                </div>
                {data && data.recent_activity.length === 0 ? (
                  <p className="rounded-[var(--ls-radius-button)] border border-dashed border-[var(--ls-border-strong)] p-4 text-center text-xs text-[var(--ls-muted)]">
                    {t('officerCommandCenter.recentActivityEmpty')}
                  </p>
                ) : (
                  <ul className="max-h-[340px] divide-y divide-[var(--ls-divider)] overflow-y-auto rounded-[var(--ls-radius-button)] border border-[var(--ls-border)]">
                    {(data?.recent_activity ?? []).map((act) => (
                      <li key={act.event_id}>
                        <button
                          type="button"
                          onClick={() => navigateSpa(`/officer/grievances/${encodeURIComponent(act.tracking_ref)}`)}
                          className="flex w-full items-center justify-between gap-3 p-3 text-left ls-transition-color hover:bg-[var(--ls-hover)]"
                        >
                          <span className="min-w-0 truncate text-sm text-[var(--ls-ink)]">
                            {formatActivitySummary(act.summary, act.event_type)}
                          </span>
                          <span className="shrink-0 whitespace-nowrap ls-mono text-[11px] text-[var(--ls-muted)]">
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

            {/* Contractor Assignment & Multi-Channel Automation Summary */}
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
