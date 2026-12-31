import React, { useCallback, useEffect, useState } from 'react'
import {
  Activity,
  Ban,
  Bot,
  CircleAlert,
  Clock3,
  Gauge,
  LayoutDashboard,
  Mail,
  Network,
  Plug,
  RefreshCw,
  ShieldCheck,
  Terminal,
  TriangleAlert,
} from 'lucide-react'
import { WorkspaceShell } from '../../components/WorkspaceShell'
import { useLocale } from '../../i18n/localeContextState'
import {
  Button,
  ContextualSelector,
  InlineNotice,
  StatusBadge,
} from '../../components/ui'
import { navigateSpa } from '../ai-support/tourEngine'
import { fetchAdminOperations } from '../department-ai/api'
import { OperationsControlPanel } from '../department-ai/components/OperationsControlPanel'
import type { OperationsDashboardResponse } from '../department-ai/types'
import { NotificationOutboxMonitor } from '../notifications/NotificationOutboxMonitor'
import { fetchOutboxList } from '../notifications/api'
import type { OutboxListResponse } from '../notifications/types'
import { Open311AdapterSandbox } from '../open311'
import { AdminAuthStateView } from './AdminAuthGate'
import { ManagerOnboardingPanel } from './ManagerOnboardingPanel'
import { PolicyMonitorPanel } from './PolicyMonitorPanel'
import { getAdminNavItems } from './adminNav'
import { normalizeOperationsView, type AdminOperationsViewKey } from './adminViewUtils'
import { useAdminSessionGate } from './useAdminSessionGate'

export type { AdminOperationsViewKey }

export interface AdminOperationsPageProps {
  initialTab?: string | null
  activeNavPath?: string
}

export const AdminOperationsPage: React.FC<AdminOperationsPageProps> = ({
  initialTab = 'overview',
  activeNavPath = '/admin/operations',
}) => {
  const { t, tDynamic } = useLocale()
  const auth = useAdminSessionGate()
  const [prevInitialTab, setPrevInitialTab] = useState(initialTab)
  const [activeView, setActiveView] = useState<AdminOperationsViewKey>(() =>
    normalizeOperationsView(initialTab),
  )

  if (prevInitialTab !== initialTab) {
    setPrevInitialTab(initialTab)
    setActiveView(normalizeOperationsView(initialTab))
  }

  const [opsData, setOpsData] = useState<OperationsDashboardResponse | null>(null)
  const [opsLoading, setOpsLoading] = useState(false)
  const [opsError, setOpsError] = useState<string | null>(null)

  const [outbox, setOutbox] = useState<OutboxListResponse | null>(null)
  const [outboxLoading, setOutboxLoading] = useState(false)
  const [outboxError, setOutboxError] = useState<string | null>(null)

  const loadOverviewData = useCallback(async () => {
    if (auth.status !== 'authorized') return
    setOpsLoading(true)
    setOpsError(null)
    try {
      const res = await fetchAdminOperations()
      setOpsData(res)
    } catch (err) {
      setOpsError(
        err instanceof Error ? err.message : 'Unable to load runtime operations telemetry.',
      )
    } finally {
      setOpsLoading(false)
    }
  }, [auth.status])

  const loadOutboxData = useCallback(async () => {
    if (auth.status !== 'authorized') return
    setOutboxLoading(true)
    setOutboxError(null)
    try {
      const res = await fetchOutboxList()
      setOutbox(res)
    } catch (err) {
      setOutboxError(err instanceof Error ? err.message : 'Unable to load notification outbox.')
    } finally {
      setOutboxLoading(false)
    }
  }, [auth.status])

  useEffect(() => {
    if (auth.status !== 'authorized') return
    const timer = window.setTimeout(() => {
      if (activeView === 'overview') {
        void loadOverviewData()
        void loadOutboxData()
      } else if (activeView === 'delivery') {
        void loadOutboxData()
      }
    }, 0)
    return () => {
      window.clearTimeout(timer)
    }
  }, [activeView, auth.status, loadOutboxData, loadOverviewData])

  if (auth.status !== 'authorized') {
    return <AdminAuthStateView auth={auth} />
  }

  const configuredProviders = opsData?.providers?.filter((p) => p.configured) ?? []
  const employeesList = opsData?.employees ?? []
  const publishedEmployeesCount = employeesList.filter(
    (e) => e.active_published_revision_id && e.status === 'active',
  ).length
  const unconfiguredEmployeesCount = employeesList.filter(
    (e) => e.status === 'unconfigured' || !e.employee_id,
  ).length
  const failedOrDlqJobs = opsData?.failed_or_dead_letter_jobs ?? []
  const actionableJobs = failedOrDlqJobs.filter((j) => !j.is_obsolete)
  const obsoleteJobs = failedOrDlqJobs.filter((j) => Boolean(j.is_obsolete))
  const activeOrBlockedRuns = opsData?.active_or_blocked_runs ?? []
  const recoveredRunsCount = opsData?.recovered_failed_runs_count ?? 0
  const cancelledObsoleteCount = opsData?.cancelled_or_obsolete_jobs_count ?? 0
  const failedOutboxItems = outbox?.items?.filter((i) => i.status === 'FAILED') ?? []

  return (
    <WorkspaceShell
      workspaceLabel={t('adminNav.workspaceLabel')}
      navAriaLabel={t('adminNav.navAriaLabel')}
      navItems={getAdminNavItems(activeNavPath, tDynamic)}
      title={t('adminOperations.title')}
      subtitle={t('adminOperations.subtitle')}
      headerAction={
        <Button
          variant="secondary"
          size="sm"
          leadingIcon={<RefreshCw className="h-3.5 w-3.5" strokeWidth={1.75} />}
          onClick={() => {
            if (activeView === 'delivery') {
              void loadOutboxData()
            } else if (activeView === 'overview') {
              void loadOverviewData()
              void loadOutboxData()
            } else {
              void loadOverviewData()
            }
          }}
        >
          {t('adminOperations.refresh')}
        </Button>
      }
      userLabel={auth.email}
      onSignOut={() => void auth.signOutToLogin()}
      showEmergencyCall={false}
    >
      <div className="space-y-4">
        <ContextualSelector
          label={t('adminOperations.viewsLabel')}
          mode="segmented"
          value={activeView}
          onChange={(next) => {
            const view = next as AdminOperationsViewKey
            setActiveView(view)
            navigateSpa(`/admin/operations?view=${view}`)
          }}
          options={[
            { value: 'overview', label: t('adminOperations.tabOverview'), icon: <LayoutDashboard className="h-3.5 w-3.5" strokeWidth={1.75} aria-hidden="true" /> },
            { value: 'manager', label: 'Manager Agent', icon: <Network className="h-3.5 w-3.5" strokeWidth={1.75} aria-hidden="true" /> },
            { value: 'executions', label: t('adminOperations.tabExecutions'), icon: <Activity className="h-3.5 w-3.5" strokeWidth={1.75} aria-hidden="true" /> },
            { value: 'delivery', label: t('adminOperations.tabDelivery'), icon: <Mail className="h-3.5 w-3.5" strokeWidth={1.75} aria-hidden="true" /> },
            { value: 'integrations', label: t('adminOperations.tabIntegrations'), icon: <Plug className="h-3.5 w-3.5" strokeWidth={1.75} aria-hidden="true" /> },
            { value: 'policy_monitor', label: t('adminOperations.tabPolicyMonitor'), icon: <ShieldCheck className="h-3.5 w-3.5" strokeWidth={1.75} aria-hidden="true" /> },
          ]}
        />

        {activeView === 'manager' && <ManagerOnboardingPanel />}

        {activeView === 'overview' && (
          <div className="space-y-5">
            {opsError && (
              <InlineNotice
                tone="danger"
                description={
                  opsData
                    ? t('adminOperations.telemetryRefreshFailed', { error: opsError })
                    : t('adminOperations.telemetryUnavailable', { error: opsError })
                }
              />
            )}
            {outboxError && (
              <InlineNotice
                tone="danger"
                description={
                  outbox
                    ? t('adminOperations.outboxRefreshFailed', { error: outboxError })
                    : t('adminOperations.outboxUnavailable', { error: outboxError })
                }
              />
            )}

            {/* Hairline metric bar — never fabricates 0 when loading or unavailable (AQA-11) */}
            <div className="grid grid-cols-2 divide-x divide-y divide-[var(--ls-divider)] rounded-[var(--ls-radius-panel)] border border-[var(--ls-divider)] bg-[var(--ls-surface)] sm:grid-cols-4 sm:divide-y-0">
              <div className="px-4 py-3.5">
                <div className="flex items-center gap-1.5 text-xs font-medium text-[var(--ls-muted)]">
                  <Activity className="h-3.5 w-3.5 shrink-0" strokeWidth={1.75} aria-hidden="true" />
                  {t('adminOperations.kpiActiveBlockedRuns')}
                </div>
                <div className="ls-kpi-value mt-1.5 text-2xl text-[var(--ls-ink)]">
                  {opsData ? activeOrBlockedRuns.length : opsError ? t('adminOperations.unavailable') : '…'}
                </div>
              </div>
              <div className="px-4 py-3.5">
                <div className="flex items-center gap-1.5 text-xs font-medium text-[var(--ls-muted)]">
                  <Clock3 className="h-3.5 w-3.5 shrink-0" strokeWidth={1.75} aria-hidden="true" />
                  {t('adminOperations.kpiWaitingApproval')}
                </div>
                <div className="ls-kpi-value mt-1.5 text-2xl text-[var(--ls-ink)]">
                  {opsData ? opsData.pending_approvals_count : opsError ? t('adminOperations.unavailable') : '…'}
                </div>
              </div>
              <div className="px-4 py-3.5">
                <div className="flex items-center gap-1.5 text-xs font-medium text-[var(--ls-muted)]">
                  <CircleAlert className="h-3.5 w-3.5 shrink-0 text-[var(--ls-state-warning-icon)]" strokeWidth={1.75} aria-hidden="true" />
                  {t('adminOperations.kpiFailedJobs')}
                </div>
                <div className="ls-kpi-value mt-1.5 text-2xl text-[var(--ls-ink)]">
                  {opsData ? opsData.queue_health.failed_jobs : opsError ? t('adminOperations.unavailable') : '…'}
                </div>
              </div>
              <div className="px-4 py-3.5">
                <div className="flex items-center gap-1.5 text-xs font-medium text-[var(--ls-muted)]">
                  <Ban className="h-3.5 w-3.5 shrink-0 text-[var(--ls-state-danger-icon)]" strokeWidth={1.75} aria-hidden="true" />
                  {t('adminOperations.kpiDeadLetterJobs')}
                </div>
                <div className="ls-kpi-value mt-1.5 text-2xl text-[var(--ls-ink)]">
                  {opsData
                    ? opsData.queue_health.dead_letter_jobs
                    : opsError
                      ? t('adminOperations.unavailable')
                      : '…'}
                </div>
              </div>
            </div>

            <div className="grid grid-cols-1 gap-5 lg:grid-cols-12">
              {/* Needs intervention list */}
              <section className="space-y-3 rounded-[var(--ls-radius-panel)] border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-4 lg:col-span-7">
                <div className="flex items-center justify-between border-b border-[var(--ls-divider)] pb-2.5">
                  <h2 className="inline-flex items-center gap-1.5 text-sm font-semibold text-[var(--ls-ink)]">
                    <TriangleAlert className="h-4 w-4 shrink-0 text-[var(--ls-state-warning-icon)]" strokeWidth={1.75} aria-hidden="true" />
                    {t('adminOperations.needsIntervention')}
                  </h2>
                  <Button
                    variant="ghost"
                    size="sm"
                    onClick={() => {
                      setActiveView('executions')
                      navigateSpa('/admin/operations?view=executions')
                    }}
                  >
                    {t('adminOperations.manageJobs')}
                  </Button>
                </div>

                {(opsLoading && !opsData) || (outboxLoading && !outbox) ? (
                  <p className="py-4 text-xs text-[var(--ls-muted)]">
                    {t('adminOperations.loadingOverview')}
                  </p>
                ) : (!opsData && opsError) || (!outbox && outboxError) ? (
                  <p className="py-4 text-xs text-[var(--ls-state-danger-fg)]">
                    {t('adminOperations.interventionIncomplete', {
                      missing:
                        !opsData && opsError && !outbox && outboxError
                          ? t('adminOperations.missingBoth')
                          : !opsData && opsError
                            ? t('adminOperations.missingTelemetry')
                            : t('adminOperations.missingOutbox'),
                    })}
                  </p>
                ) : !opsData || !outbox ? (
                  <p className="py-4 text-xs text-[var(--ls-muted)]">
                    {t('adminOperations.waitingTelemetry')}
                  </p>
                ) : actionableJobs.length === 0 &&
                  activeOrBlockedRuns.length === 0 &&
                  failedOutboxItems.length === 0 ? (
                  <p className="py-4 text-xs text-[var(--ls-muted)]">
                    {t('adminOperations.noIntervention')}
                    {recoveredRunsCount > 0 || cancelledObsoleteCount > 0 ? (
                      <>
                        {' '}
                        {t('adminOperations.recoveredSummary', {
                          recovered: recoveredRunsCount,
                          cancelled: cancelledObsoleteCount,
                        })}
                      </>
                    ) : null}
                  </p>
                ) : (
                  <div className="divide-y divide-[var(--ls-divider)] text-xs">
                    {actionableJobs.slice(0, 5).map((job) => (
                      <div
                        key={job.id}
                        className="flex flex-wrap items-start justify-between gap-2 py-2.5"
                      >
                        <div className="min-w-0 flex-1 space-y-0.5">
                          <div className="font-medium text-[var(--ls-ink)]">
                            {job.job_type} · {job.department_name || t('adminOperations.platformLabel')}
                            {job.tracking_ref ? ` · ${job.tracking_ref}` : ''}
                          </div>
                          <div className="text-[11px] text-[var(--ls-muted)]">
                            {job.plain_cause || job.last_error_code || t('adminOperations.jobRequiresInspection')}
                          </div>
                          {job.consequence ? (
                            <div className="text-[11px] text-[var(--ls-ink-secondary)]">
                              {t('adminOperations.impactPrefix', { text: job.consequence })}
                            </div>
                          ) : null}
                          {job.recommended_action ? (
                            <div className="text-[11px] text-[var(--ls-muted)]">
                              {t('adminOperations.nextPrefix', { text: job.recommended_action })}
                            </div>
                          ) : null}
                        </div>
                        <StatusBadge
                          label={job.status}
                          tone={job.status === 'DEAD_LETTER' ? 'danger' : 'warning'}
                        />
                      </div>
                    ))}
                    {activeOrBlockedRuns.slice(0, 3).map((run) => (
                      <div
                        key={run.run_id}
                        className="flex flex-wrap items-center justify-between gap-2 py-2.5"
                      >
                        <div>
                          <div className="font-medium text-[var(--ls-ink)]">
                            {run.department_name || run.department_id} · {run.run_kind}
                          </div>
                          <div className="text-[11px] text-[var(--ls-muted)]">
                            {t('adminOperations.pinnedRev', { rev: run.pinned_revision_number })}
                            {run.tracking_ref ? ` · Ref ${run.tracking_ref}` : ''}
                            {run.error_code ? ` · ${run.error_code}` : ''}
                          </div>
                        </div>
                        <StatusBadge label={run.status} tone={run.status === 'failed' ? 'danger' : 'info'} />
                      </div>
                    ))}
                    {failedOutboxItems.slice(0, 2).map((item) => (
                      <div
                        key={item.id}
                        className="flex flex-wrap items-center justify-between gap-2 py-2.5"
                      >
                        <div>
                          <div className="font-medium text-[var(--ls-ink)]">
                            {t('adminOperations.emailOutboxFailed')}
                          </div>
                          <div className="truncate text-[11px] text-[var(--ls-muted)]">
                            {item.recipient_email} · {item.last_error || item.subject}
                          </div>
                        </div>
                        <StatusBadge label="FAILED" tone="danger" />
                      </div>
                    ))}
                    {obsoleteJobs.length > 0 || recoveredRunsCount > 0 ? (
                      <div className="pt-2.5 text-[11px] text-[var(--ls-muted)]">
                        {t('adminOperations.historicalAuditNote', {
                          recovered: recoveredRunsCount,
                          cancelled: cancelledObsoleteCount,
                        })}{' '}
                        <button
                          type="button"
                          onClick={() => navigateSpa('/admin/executions')}
                          className="underline underline-offset-2 hover:text-[var(--ls-ink)]"
                        >
                          {t('adminOperations.inspectAllAttempts')}
                        </button>
                      </div>
                    ) : null}
                  </div>
                )}
              </section>

              {/* Honest Runtime Readiness Panel */}
              <section className="space-y-3 rounded-[var(--ls-radius-panel)] border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-4 lg:col-span-5">
                <div className="border-b border-[var(--ls-divider)] pb-2.5">
                  <h2 className="inline-flex items-center gap-1.5 text-sm font-semibold text-[var(--ls-ink)]">
                    <Gauge className="h-4 w-4 shrink-0 text-[var(--ls-muted)]" strokeWidth={1.75} aria-hidden="true" />
                    {t('adminOperations.runtimeReadiness')}
                  </h2>
                </div>
                <div className="divide-y divide-[var(--ls-divider)] text-xs">
                  <div className="flex items-center justify-between py-2.5">
                    <span className="inline-flex items-center gap-1.5 text-[var(--ls-muted)]">
                      <Bot className="h-3.5 w-3.5 shrink-0" strokeWidth={1.75} aria-hidden="true" />
                      {t('adminOperations.activeAiEmployees')}
                    </span>
                    <button
                      type="button"
                      onClick={() => navigateSpa('/admin/ai-employees')}
                      className="font-medium ls-tabular text-[var(--ls-ink)] underline-offset-2 hover:underline"
                    >
                      {opsData
                        ? t('adminOperations.employeesPublishedSummary', {
                            published: publishedEmployeesCount,
                            setup: unconfiguredEmployeesCount,
                          })
                        : opsError
                          ? t('adminOperations.unavailable')
                          : t('adminOperations.loading')}
                    </button>
                  </div>
                  <div className="flex items-center justify-between py-2.5">
                    <span className="text-[var(--ls-muted)]">
                      {t('adminOperations.deptAiProviders')}
                    </span>
                    <StatusBadge
                      label={
                        opsData
                          ? configuredProviders.length > 0
                            ? t('adminOperations.providersConfiguredUnverified', {
                                count: configuredProviders.length,
                              })
                            : t('adminOperations.providersUnconfigured')
                          : opsError
                            ? t('adminOperations.unavailable')
                            : t('adminOperations.loading')
                      }
                      tone={
                        opsData
                          ? configuredProviders.length > 0
                            ? 'info'
                            : 'warning'
                          : 'neutral'
                      }
                    />
                  </div>
                  <div className="flex items-center justify-between py-2.5">
                    <span className="inline-flex items-center gap-1.5 text-[var(--ls-muted)]">
                      <Terminal className="h-3.5 w-3.5 shrink-0" strokeWidth={1.75} aria-hidden="true" />
                      {t('adminOperations.executionTraces')}
                    </span>
                    <button
                      type="button"
                      onClick={() => navigateSpa('/admin/executions')}
                      className="font-medium text-[var(--ls-ink)] underline-offset-2 hover:underline"
                    >
                      {t('adminOperations.openExplorer')}
                    </button>
                  </div>
                  <div className="flex items-center justify-between py-2.5">
                    <span className="text-[var(--ls-muted)]">
                      {t('adminOperations.workflowWorkerProcess')}
                    </span>
                    <StatusBadge
                      label={
                        opsData?.worker_status === 'active'
                          ? t('adminOperations.workerActive')
                          : opsData?.worker_status === 'idle'
                            ? t('adminOperations.workerIdle')
                            : t('adminOperations.workerUnknown')
                      }
                      tone={
                        opsData?.worker_status === 'active'
                          ? 'success'
                          : opsData?.worker_status === 'idle'
                            ? 'info'
                            : 'neutral'
                      }
                    />
                  </div>
                  <div className="flex items-center justify-between py-2.5">
                    <span className="text-[var(--ls-muted)]">
                      {t('adminOperations.gmailMailboxes')}
                    </span>
                    <span className="font-medium ls-tabular text-[var(--ls-ink)]">
                      {opsData?.connector_health
                        ? t('adminOperations.mailboxesSummary', {
                            connected: opsData.connector_health.mailboxes_connected,
                            errors: opsData.connector_health.mailboxes_error,
                          })
                        : '—'}
                    </span>
                  </div>
                  <div className="flex items-center justify-between py-2.5">
                    <span className="text-[var(--ls-muted)]">
                      {t('adminOperations.smtpOutboxQueue')}
                    </span>
                    <span className="font-medium ls-tabular text-[var(--ls-ink)]">
                      {outbox
                        ? t('adminOperations.outboxQueueSummary', {
                            count: outbox.total,
                            mode: outbox.storage_mode,
                          })
                        : outboxError
                          ? t('adminOperations.unavailable')
                          : t('adminOperations.loading')}
                    </span>
                  </div>
                </div>
                <p className="text-[11px] text-[var(--ls-muted)]">
                  {t('adminOperations.workerDisclaimer')}
                </p>
              </section>
            </div>
          </div>
        )}

        {activeView === 'executions' && (
          <OperationsControlPanel
            scope="platform_admin"
            onChanged={loadOverviewData}
          />
        )}

        {activeView === 'delivery' && (
          <div className="space-y-3">
            {outboxError && <InlineNotice tone="danger" description={outboxError} />}
            <NotificationOutboxMonitor
              initialOutbox={outbox}
              onRefresh={loadOutboxData}
            />
            {outboxLoading && !outbox && (
              <p className="text-xs text-[var(--ls-muted)]">
                {t('adminOperations.loadingEmailOutbox')}
              </p>
            )}
          </div>
        )}

        {activeView === 'integrations' && (
          <div className="space-y-3">
            <InlineNotice
              tone="warning"
              description={t('adminOperations.open311Warning')}
            />
            <Open311AdapterSandbox />
          </div>
        )}

        {activeView === 'policy_monitor' && <PolicyMonitorPanel />}
      </div>
    </WorkspaceShell>
  )
}
