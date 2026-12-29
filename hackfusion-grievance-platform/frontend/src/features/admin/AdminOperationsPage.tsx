import React, { useCallback, useEffect, useState } from 'react'
import { WorkspaceShell } from '../../components/WorkspaceShell'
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
      workspaceLabel="LokSuno Administration"
      navAriaLabel="Administration navigation"
      navItems={getAdminNavItems(activeNavPath)}
      title="Operations"
      subtitle="Control center for AI readiness, active work, approvals, job recovery, and delivery health."
      headerAction={
        <div className="flex flex-wrap items-center gap-2">
          <Button
            variant="primary"
            size="sm"
            onClick={() => navigateSpa('/admin/executions')}
          >
            Execution Explorer
          </Button>
          <Button
            variant="secondary"
            size="sm"
            onClick={() => navigateSpa('/admin/ai-employees')}
          >
            AI Studio
          </Button>
          <Button
            variant="secondary"
            size="sm"
            onClick={() => navigateSpa('/admin/departments')}
          >
            Departments
          </Button>
          <Button
            variant="secondary"
            size="sm"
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
            Refresh
          </Button>
        </div>
      }
      userLabel={auth.email}
      onSignOut={() => void auth.signOutToLogin()}
      showEmergencyCall={false}
    >
      <div className="space-y-4">
        <ContextualSelector
          label="Operations views"
          mode="segmented"
          value={activeView}
          onChange={(next) => {
            const view = next as AdminOperationsViewKey
            setActiveView(view)
            navigateSpa(`/admin/operations?view=${view}`)
          }}
          options={[
            { value: 'overview', label: 'Overview' },
            { value: 'manager', label: 'Manager Agent' },
            { value: 'executions', label: 'Executions' },
            { value: 'delivery', label: 'Delivery' },
            { value: 'integrations', label: 'Integrations' },
            { value: 'policy_monitor', label: 'Policy Monitor' },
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
                    ? `Runtime telemetry refresh failed (showing stale snapshot): ${opsError}`
                    : `Runtime telemetry unavailable: ${opsError}`
                }
              />
            )}
            {outboxError && (
              <InlineNotice
                tone="danger"
                description={
                  outbox
                    ? `Notification outbox refresh failed (showing stale snapshot): ${outboxError}`
                    : `Notification outbox unavailable: ${outboxError}`
                }
              />
            )}

            {/* Hairline metric bar — never fabricates 0 when loading or unavailable (AQA-11) */}
            <div className="grid grid-cols-2 divide-x divide-y divide-[var(--ls-divider)] rounded-[var(--ls-radius-panel)] border border-[var(--ls-divider)] bg-[var(--ls-surface)] sm:grid-cols-4 sm:divide-y-0">
              <div className="px-4 py-3">
                <div className="text-xs font-medium text-[var(--ls-muted)]">Active / Blocked Runs</div>
                <div className="mt-1 text-xl font-semibold ls-tabular text-[var(--ls-ink)]">
                  {opsData ? activeOrBlockedRuns.length : opsError ? 'Unavailable' : '…'}
                </div>
              </div>
              <div className="px-4 py-3">
                <div className="text-xs font-medium text-[var(--ls-muted)]">Waiting for Approval</div>
                <div className="mt-1 text-xl font-semibold ls-tabular text-[var(--ls-ink)]">
                  {opsData ? opsData.pending_approvals_count : opsError ? 'Unavailable' : '…'}
                </div>
              </div>
              <div className="px-4 py-3">
                <div className="text-xs font-medium text-[var(--ls-muted)]">Failed Jobs</div>
                <div className="mt-1 text-xl font-semibold ls-tabular text-[var(--ls-ink)]">
                  {opsData ? opsData.queue_health.failed_jobs : opsError ? 'Unavailable' : '…'}
                </div>
              </div>
              <div className="px-4 py-3">
                <div className="text-xs font-medium text-[var(--ls-muted)]">Dead-Letter Jobs</div>
                <div className="mt-1 text-xl font-semibold ls-tabular text-[var(--ls-ink)]">
                  {opsData
                    ? opsData.queue_health.dead_letter_jobs
                    : opsError
                      ? 'Unavailable'
                      : '…'}
                </div>
              </div>
            </div>

            <div className="grid grid-cols-1 gap-5 lg:grid-cols-12">
              {/* Needs intervention list */}
              <section className="space-y-3 rounded-[var(--ls-radius-panel)] border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-4 lg:col-span-7">
                <div className="flex items-center justify-between border-b border-[var(--ls-divider)] pb-2.5">
                  <h2 className="text-sm font-semibold text-[var(--ls-ink)]">Needs intervention</h2>
                  <Button
                    variant="ghost"
                    size="sm"
                    onClick={() => {
                      setActiveView('executions')
                      navigateSpa('/admin/operations?view=executions')
                    }}
                  >
                    Manage jobs →
                  </Button>
                </div>

                {(opsLoading && !opsData) || (outboxLoading && !outbox) ? (
                  <p className="py-4 text-xs text-[var(--ls-muted)]">
                    Loading execution telemetry and notification outbox status…
                  </p>
                ) : (!opsData && opsError) || (!outbox && outboxError) ? (
                  <p className="py-4 text-xs text-[var(--ls-state-danger-fg,theme(colors.red.700))]">
                    Intervention status is incomplete because{' '}
                    {!opsData && opsError && !outbox && outboxError
                      ? 'both execution telemetry and notification outbox'
                      : !opsData && opsError
                        ? 'execution telemetry'
                        : 'notification outbox'}{' '}
                    could not be loaded. Do not assume zero failures.
                  </p>
                ) : !opsData || !outbox ? (
                  <p className="py-4 text-xs text-[var(--ls-muted)]">
                    Waiting for operational telemetry and outbox data…
                  </p>
                ) : actionableJobs.length === 0 &&
                  activeOrBlockedRuns.length === 0 &&
                  failedOutboxItems.length === 0 ? (
                  <p className="py-4 text-xs text-[var(--ls-muted)]">
                    No unresolved jobs, blocked AI runs, or failed notifications currently need operator attention.
                    {recoveredRunsCount > 0 || cancelledObsoleteCount > 0 ? (
                      <>
                        {' '}
                        ({recoveredRunsCount} recovered historical attempts, {cancelledObsoleteCount}{' '}
                        cancelled/obsolete jobs preserved in Execution Explorer.)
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
                            {job.job_type} · {job.department_name || 'Platform'}
                            {job.tracking_ref ? ` · ${job.tracking_ref}` : ''}
                          </div>
                          <div className="text-[11px] text-[var(--ls-muted)]">
                            {job.plain_cause || job.last_error_code || 'Job requires operator inspection'}
                          </div>
                          {job.consequence ? (
                            <div className="text-[11px] text-[var(--ls-ink-secondary)]">
                              Impact: {job.consequence}
                            </div>
                          ) : null}
                          {job.recommended_action ? (
                            <div className="text-[11px] text-[var(--ls-muted)]">
                              Next: {job.recommended_action}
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
                            Pinned Rev v{run.pinned_revision_number}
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
                            Email outbox delivery failed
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
                        Historical audit only (not active failures): {recoveredRunsCount} recovered
                        AI attempt(s), {cancelledObsoleteCount} cancelled/obsolete job(s).{' '}
                        <button
                          type="button"
                          onClick={() => navigateSpa('/admin/executions')}
                          className="underline underline-offset-2 hover:text-[var(--ls-ink)]"
                        >
                          Inspect all attempts in Execution Explorer
                        </button>
                      </div>
                    ) : null}
                  </div>
                )}
              </section>

              {/* Honest Runtime Readiness Panel */}
              <section className="space-y-3 rounded-[var(--ls-radius-panel)] border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-4 lg:col-span-5">
                <div className="border-b border-[var(--ls-divider)] pb-2.5">
                  <h2 className="text-sm font-semibold text-[var(--ls-ink)]">Runtime readiness</h2>
                </div>
                <div className="divide-y divide-[var(--ls-divider)] text-xs">
                  <div className="flex items-center justify-between py-2.5">
                    <span className="text-[var(--ls-muted)]">Active AI employees</span>
                    <button
                      type="button"
                      onClick={() => navigateSpa('/admin/ai-employees')}
                      className="font-medium ls-tabular text-[var(--ls-ink)] underline-offset-2 hover:underline"
                    >
                      {opsData
                        ? `${publishedEmployeesCount} published (${unconfiguredEmployeesCount} need setup)`
                        : opsError
                          ? 'Unavailable'
                          : 'Loading…'}
                    </button>
                  </div>
                  <div className="flex items-center justify-between py-2.5">
                    <span className="text-[var(--ls-muted)]">Department AI providers</span>
                    <StatusBadge
                      label={
                        opsData
                          ? configuredProviders.length > 0
                            ? `${configuredProviders.length} configured · unverified`
                            : 'Unconfigured'
                          : opsError
                            ? 'Unavailable'
                            : 'Loading…'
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
                    <span className="text-[var(--ls-muted)]">Execution traces</span>
                    <button
                      type="button"
                      onClick={() => navigateSpa('/admin/executions')}
                      className="font-medium text-[var(--ls-ink)] underline-offset-2 hover:underline"
                    >
                      Open Explorer →
                    </button>
                  </div>
                  <div className="flex items-center justify-between py-2.5">
                    <span className="text-[var(--ls-muted)]">Workflow worker process</span>
                    <StatusBadge
                      label={
                        opsData?.worker_status === 'active'
                          ? 'Active (holding lease)'
                          : opsData?.worker_status === 'idle'
                            ? 'Recently active (idle)'
                            : 'Unknown (no heartbeat telemetry)'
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
                    <span className="text-[var(--ls-muted)]">Gmail mailboxes</span>
                    <span className="font-medium ls-tabular text-[var(--ls-ink)]">
                      {opsData?.connector_health
                        ? `${opsData.connector_health.mailboxes_connected} connected (${opsData.connector_health.mailboxes_error} error)`
                        : '—'}
                    </span>
                  </div>
                  <div className="flex items-center justify-between py-2.5">
                    <span className="text-[var(--ls-muted)]">SMTP outbox queue</span>
                    <span className="font-medium ls-tabular text-[var(--ls-ink)]">
                      {outbox
                        ? `${outbox.total} item(s) (${outbox.storage_mode})`
                        : outboxError
                          ? 'Unavailable'
                          : 'Loading…'}
                    </span>
                  </div>
                </div>
                <p className="text-[11px] text-[var(--ls-muted)]">
                  API server availability does not guarantee the background `workflow_worker` process is active. Inspect queue lease ages under Executions.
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
              <p className="text-xs text-[var(--ls-muted)]">Loading email outbox…</p>
            )}
          </div>
        )}

        {activeView === 'integrations' && (
          <div className="space-y-3">
            <InlineNotice
              tone="warning"
              description="Open311 GeoReport v2 submission performs an authorized write into grievance intake when submitted. Avoid test submissions against live hosted data."
            />
            <Open311AdapterSandbox />
          </div>
        )}

        {activeView === 'policy_monitor' && <PolicyMonitorPanel />}
      </div>
    </WorkspaceShell>
  )
}
