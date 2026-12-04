import React, { useCallback, useEffect, useState } from 'react'
import { AccessibilityProvider } from '../../accessibility/AccessibilityContext'
import { WorkspaceShell } from '../../components/WorkspaceShell'
import { LocaleProvider } from '../../i18n/LocaleContext'
import { getOfficerNavItems } from '../officer-portal/officerNav'
import {
  coordinateSupervisorTask,
  executeDepartmentWorkItem,
  fetchStaffAiOverview,
} from './api'
import { AiApprovalCard } from './components/AiApprovalCard'
import { DelegationTreePanel } from './components/DelegationTreePanel'
import { DepartmentEmailIntakePanel } from './components/DepartmentEmailIntakePanel'
import { OperationsControlPanel } from './components/OperationsControlPanel'
import { RelatedIncidentsReviewPanel } from './components/RelatedIncidentsReviewPanel'
import type { StaffSupervisorOverviewResponse } from './types'

const WORK_STATUS_BADGE: Record<string, string> = {
  QUEUED_FOR_EMPLOYEE: 'border-slate-200 bg-slate-50 text-slate-700',
  RUNNING: 'border-[#bfdbfe] bg-[#eff6ff] text-[#1d4ed8]',
  WAITING_FOR_REVIEW: 'border-[#fed7aa] bg-[#fff7ed] text-[#9a3412]',
  COMPLETED: 'border-[#bbf7d0] bg-[#f0fdf4] text-[#166534]',
  HANDLED: 'border-[#bbf7d0] bg-[#f0fdf4] text-[#166534]',
  FAILED: 'border-[#fecaca] bg-[#fef2f2] text-[#991b1b]',
  BLOCKED_EMPLOYEE_UNAVAILABLE: 'border-[#fecaca] bg-[#fef2f2] text-[#991b1b]',
  ACKNOWLEDGED_BY_STAFF: 'border-slate-200 bg-slate-50 text-slate-700',
}

const SupervisorOrchestrationContent: React.FC = () => {
  const [overview, setOverview] = useState<StaffSupervisorOverviewResponse | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)

  const [grievanceRef, setGrievanceRef] = useState('')
  const [objective, setObjective] = useState('')
  const [targetDeptCode, setTargetDeptCode] = useState('')
  const [coordinating, setCoordinating] = useState(false)
  const [runningWorkId, setRunningWorkId] = useState<string | null>(null)
  const [approvalFilter, setApprovalFilter] = useState<'PENDING' | 'all'>('PENDING')

  const refreshOverview = useCallback(async () => {
    try {
      const data = await fetchStaffAiOverview()
      setOverview(data)
      setError(null)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to load AI supervisor workspace.')
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    let active = true
    fetchStaffAiOverview()
      .then((data) => {
        if (!active) return
        setOverview(data)
        setError(null)
      })
      .catch((err) => {
        if (!active) return
        setError(err instanceof Error ? err.message : 'Unable to load AI supervisor workspace.')
      })
      .finally(() => {
        if (active) setLoading(false)
      })
    return () => {
      active = false
    }
  }, [])

  const openGrievance = (ref: string) => {
    window.history.pushState({}, '', `/officer?trackingRef=${encodeURIComponent(ref)}`)
    window.dispatchEvent(new PopStateEvent('popstate'))
  }

  const handleCoordinate = async (e: React.FormEvent) => {
    e.preventDefault()
    if (grievanceRef.trim().length < 2 || objective.trim().length < 5) {
      setError('Enter a grievance reference and a coordination objective (5+ characters).')
      return
    }
    setCoordinating(true)
    setError(null)
    setNotice(null)
    try {
      const res = await coordinateSupervisorTask({
        grievance_ref_or_id: grievanceRef.trim(),
        objective: objective.trim(),
        target_department_code: targetDeptCode.trim() || null,
      })
      setNotice(
        `Supervisor coordination ${res.root_assignment.status} (${res.child_assignments.length} child delegation(s)).`,
      )
      setObjective('')
      await refreshOverview()
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Supervisor coordination failed.')
    } finally {
      setCoordinating(false)
    }
  }

  const handleRunWorkItem = async (workItemId: string, forceRetry: boolean) => {
    setRunningWorkId(workItemId)
    setError(null)
    setNotice(null)
    try {
      const updated = await executeDepartmentWorkItem(workItemId, forceRetry)
      setNotice(
        `Work item ${updated.work_item.status}${updated.pinned_revision_number != null ? ` (Rev #${updated.pinned_revision_number})` : ''}.`,
      )
      await refreshOverview()
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Work item execution failed.')
    } finally {
      setRunningWorkId(null)
    }
  }

  const approvals = overview?.approvals ?? []
  const filteredApprovals =
    approvalFilter === 'PENDING'
      ? approvals.filter((a) => a.status === 'PENDING')
      : approvals

  return (
    <WorkspaceShell
      workspaceLabel="SUPERVISOR & DEPARTMENT AI OPERATIONS"
      breadcrumb="LOKSUNO / OFFICER / SUPERVISOR AI & APPROVALS"
      title="Supervisor Team, Delegations & Approvals"
      subtitle="Coordinate cross-department AI employee tasks, inspect real execution runs, and approve or reject policy-gated proposals."
      navItems={getOfficerNavItems('/officer/ai-supervisor')}
      showEmergencyCall={false}
    >
      <div className="space-y-6">
        {error && (
          <div
            role="alert"
            className="rounded-lg border border-[#fecaca] bg-[#fef2f2] px-4 py-3 text-xs text-[#991b1b]"
          >
            {error}
          </div>
        )}
        {notice && (
          <div
            role="status"
            className="rounded-lg border border-[#bbf7d0] bg-[#f0fdf4] px-4 py-3 text-xs text-[#166534]"
          >
            {notice}
          </div>
        )}

        <section className="rounded-lg border border-[var(--ls-border)] bg-white p-5 shadow-sm space-y-4">
          <div className="border-b border-[var(--ls-border)] pb-3">
            <p className="text-[11px] font-semibold uppercase tracking-wider text-[var(--ls-ink-muted)]">
              Supervisor AI Coordinator
            </p>
            <h2 className="text-base font-semibold text-[var(--ls-ink)]">
              Coordinate Grievance &amp; Delegate Across Departments
            </h2>
          </div>

          <form onSubmit={handleCoordinate} className="grid grid-cols-1 gap-3 md:grid-cols-12">
            <label className="md:col-span-3 text-xs">
              <span className="font-medium text-[var(--ls-ink)]">Grievance Tracking Ref / ID</span>
              <input
                type="text"
                aria-label="Grievance Tracking Ref"
                value={grievanceRef}
                onChange={(e) => setGrievanceRef(e.target.value)}
                placeholder="e.g. LS-2026-W001"
                className="mt-1 w-full rounded-md border border-[var(--ls-border)] bg-white px-3 py-1.5 text-xs text-[var(--ls-ink)]"
              />
            </label>
            <label className="md:col-span-3 text-xs">
              <span className="font-medium text-[var(--ls-ink)]">Target Department (Optional)</span>
              <input
                type="text"
                aria-label="Target Department Code"
                value={targetDeptCode}
                onChange={(e) => setTargetDeptCode(e.target.value)}
                placeholder="e.g. DEPT-WATER"
                className="mt-1 w-full rounded-md border border-[var(--ls-border)] bg-white px-3 py-1.5 text-xs text-[var(--ls-ink)]"
              />
            </label>
            <label className="md:col-span-4 text-xs">
              <span className="font-medium text-[var(--ls-ink)]">Coordination Objective</span>
              <input
                type="text"
                aria-label="Coordination Objective"
                value={objective}
                onChange={(e) => setObjective(e.target.value)}
                placeholder="Verify field drainage impact and confirm SLA..."
                className="mt-1 w-full rounded-md border border-[var(--ls-border)] bg-white px-3 py-1.5 text-xs text-[var(--ls-ink)]"
              />
            </label>
            <div className="md:col-span-2 flex items-end">
              <button
                type="submit"
                disabled={coordinating}
                className="w-full rounded-md bg-[#14213d] px-3 py-1.5 text-xs font-semibold text-white hover:bg-[#1d2e54] disabled:opacity-50"
              >
                {coordinating ? 'Coordinating...' : 'Run Supervisor'}
              </button>
            </div>
          </form>
        </section>

        <section className="rounded-lg border border-[var(--ls-border)] bg-white p-5 shadow-sm space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--ls-border)] pb-3">
            <div>
              <p className="text-[11px] font-semibold uppercase tracking-wider text-[var(--ls-ink-muted)]">
                Human-in-the-Loop Decision Gate
              </p>
              <h2 className="text-base font-semibold text-[var(--ls-ink)]">
                Pending &amp; Recorded AI Action Approvals ({filteredApprovals.length})
              </h2>
            </div>
            <div className="flex gap-1.5">
              <button
                type="button"
                onClick={() => setApprovalFilter('PENDING')}
                className={`rounded-md px-3 py-1 text-xs font-semibold ${
                  approvalFilter === 'PENDING'
                    ? 'bg-[#14213d] text-white'
                    : 'border border-[var(--ls-border)] bg-white text-[var(--ls-ink)]'
                }`}
              >
                Pending ({approvals.filter((a) => a.status === 'PENDING').length})
              </button>
              <button
                type="button"
                onClick={() => setApprovalFilter('all')}
                className={`rounded-md px-3 py-1 text-xs font-semibold ${
                  approvalFilter === 'all'
                    ? 'bg-[#14213d] text-white'
                    : 'border border-[var(--ls-border)] bg-white text-[var(--ls-ink)]'
                }`}
              >
                All ({approvals.length})
              </button>
            </div>
          </div>

          {loading ? (
            <p className="text-xs text-[var(--ls-ink-muted)]">Loading approvals and tasks...</p>
          ) : filteredApprovals.length === 0 ? (
            <p className="text-xs text-[var(--ls-ink-muted)]">No matching approval items.</p>
          ) : (
            <div className="space-y-3">
              {filteredApprovals.map((approval) => (
                <AiApprovalCard
                  key={approval.id}
                  approval={approval}
                  onOpenGrievance={openGrievance}
                  onDecided={() => void refreshOverview()}
                />
              ))}
            </div>
          )}
        </section>

        <section className="rounded-lg border border-[var(--ls-border)] bg-white p-5 shadow-sm space-y-4">
          <div className="border-b border-[var(--ls-border)] pb-3">
            <p className="text-[11px] font-semibold uppercase tracking-wider text-[var(--ls-ink-muted)]">
              Department Employee Work Execution
            </p>
            <h2 className="text-base font-semibold text-[var(--ls-ink)]">
              Assigned Department AI Work Items ({overview?.work_items.length ?? 0})
            </h2>
          </div>

          {!loading && (!overview || overview.work_items.length === 0) ? (
            <p className="text-xs text-[var(--ls-ink-muted)]">
              No department AI work items are currently in your authorized scope.
            </p>
          ) : (
            <div className="overflow-x-auto rounded-md border border-[var(--ls-border)]">
              <table className="w-full text-left border-collapse text-xs">
                <thead className="bg-[var(--ls-surface-paper)] text-[11px] font-semibold uppercase text-[var(--ls-ink-muted)]">
                  <tr className="border-b border-[var(--ls-border)]">
                    <th className="px-3 py-2">Case</th>
                    <th className="px-3 py-2">Department Employee</th>
                    <th className="px-3 py-2">Execution State</th>
                    <th className="px-3 py-2">Result / Block</th>
                    <th className="px-3 py-2 text-right">Action</th>
                  </tr>
                </thead>
                <tbody>
                  {overview?.work_items.map((item) => {
                    const wi = item.work_item
                    const ref = item.tracking_ref || wi.grievance_id
                    const canRun =
                      wi.status === 'QUEUED_FOR_EMPLOYEE' ||
                      wi.status === 'FAILED' ||
                      wi.status === 'BLOCKED_EMPLOYEE_UNAVAILABLE'
                    return (
                      <tr key={wi.id} className="border-b border-[var(--ls-border)] bg-white">
                        <td className="px-3 py-2.5">
                          <button
                            type="button"
                            onClick={() => openGrievance(ref)}
                            className="font-semibold text-[#14213d] underline underline-offset-2 hover:text-[#8b1e24] tabular-nums"
                          >
                            {ref}
                          </button>
                          <div className="text-[11px] text-[var(--ls-ink-muted)] truncate max-w-[200px]">
                            {item.grievance_title || wi.safe_summary}
                          </div>
                        </td>
                        <td className="px-3 py-2.5">
                          <div className="font-medium text-[var(--ls-ink)]">
                            {item.employee_name || item.department_name || wi.department_id}
                          </div>
                          <div className="text-[11px] text-[var(--ls-ink-muted)] tabular-nums">
                            {item.pinned_revision_number != null
                              ? `Pinned Rev #${item.pinned_revision_number}`
                              : 'Unpinned'}
                          </div>
                        </td>
                        <td className="px-3 py-2.5">
                          <span
                            className={`inline-block rounded border px-2 py-0.5 text-[11px] font-semibold ${
                              WORK_STATUS_BADGE[wi.status] || 'border-slate-200 bg-slate-50'
                            }`}
                          >
                            {wi.status}
                          </span>
                          <div className="mt-0.5 text-[11px] text-[var(--ls-ink-muted)] tabular-nums">
                            Attempts: {item.attempt_count}
                          </div>
                        </td>
                        <td className="px-3 py-2.5 max-w-[260px]">
                          <div className="text-[var(--ls-ink)] break-words">
                            {item.result_summary || wi.blocked_reason || item.error_detail || 'Queued'}
                          </div>
                        </td>
                        <td className="px-3 py-2.5 text-right">
                          {canRun && (
                            <button
                              type="button"
                              disabled={runningWorkId !== null}
                              onClick={() =>
                                void handleRunWorkItem(wi.id, wi.status !== 'QUEUED_FOR_EMPLOYEE')
                              }
                              className="rounded border border-[#14213d] bg-white px-2.5 py-1 text-xs font-semibold text-[#14213d] hover:bg-slate-50 disabled:opacity-50"
                            >
                              {runningWorkId === wi.id
                                ? 'Running...'
                                : wi.status === 'QUEUED_FOR_EMPLOYEE'
                                  ? 'Run Employee'
                                  : 'Retry Execution'}
                            </button>
                          )}
                        </td>
                      </tr>
                    )
                  })}
                </tbody>
              </table>
            </div>
          )}
        </section>

        <section className="rounded-lg border border-[var(--ls-border)] bg-white p-5 shadow-sm space-y-4">
          <div className="border-b border-[var(--ls-border)] pb-3">
            <p className="text-[11px] font-semibold uppercase tracking-wider text-[var(--ls-ink-muted)]">
              Hierarchical Assignment Tree
            </p>
            <h2 className="text-base font-semibold text-[var(--ls-ink)]">
              Supervisor &amp; Department Delegation Tree
            </h2>
          </div>
          <DelegationTreePanel
            assignments={overview?.assignments ?? []}
            onOpenGrievance={openGrievance}
          />
        </section>

        <DepartmentEmailIntakePanel
          onOpenGrievance={openGrievance}
          onRefreshOverview={refreshOverview}
        />

        <RelatedIncidentsReviewPanel onOpenGrievance={openGrievance} />

        <OperationsControlPanel
          scope="department_staff"
          onOpenGrievance={openGrievance}
          onChanged={refreshOverview}
        />

        {overview && overview.execution_events.length > 0 && (
          <section className="rounded-lg border border-[var(--ls-border)] bg-white p-5 shadow-sm space-y-3">
            <h2 className="text-sm font-semibold text-[var(--ls-ink)]">
              Persisted Execution Events ({overview.execution_events.length})
            </h2>
            <ol className="space-y-1.5 text-xs text-[var(--ls-ink-muted)]">
              {overview.execution_events.slice(-15).map((ev) => (
                <li
                  key={ev.seq_id}
                  className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-100 pb-1 last:border-b-0"
                >
                  <span>
                    <strong className="text-[var(--ls-ink)]">{ev.event_type}</strong> ({ev.actor_kind})
                  </span>
                  <span className="tabular-nums">{new Date(ev.occurred_at).toLocaleString()}</span>
                </li>
              ))}
            </ol>
          </section>
        )}
      </div>
    </WorkspaceShell>
  )
}

export const SupervisorOrchestrationPage: React.FC = () => (
  <AccessibilityProvider>
    <LocaleProvider>
      <SupervisorOrchestrationContent />
    </LocaleProvider>
  </AccessibilityProvider>
)
