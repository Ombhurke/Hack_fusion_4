import React, { useCallback, useEffect, useMemo, useState } from 'react'
import { WorkspaceShell } from '../../components/WorkspaceShell'
import {
  Button,
  ContextualSelector,
  DataTable,
  InlineNotice,
  ModalDialog,
  SearchInput,
  Select,
  StatusBadge,
  Toolbar,
  type BadgeTone,
  type DataTableColumn,
} from '../../components/ui'
import { AdminAuthStateView } from '../admin/AdminAuthGate'
import { getAdminNavItems } from '../admin/adminNav'
import { useAdminSessionGate } from '../admin/useAdminSessionGate'
import { navigateSpa } from '../ai-support/tourEngine'
import { fetchAdminAiCatalog } from '../department-ai/api'
import { ModelConfidence } from '../department-ai/components/ModelConfidence'
import type { DepartmentReferenceOption } from '../department-ai/types'
import {
  createExecutionShare,
  fetchExecutionDetail,
  fetchExecutions,
  type ExecutionDetailResponse,
  type ExecutionGraphNode,
  type ExecutionListItem,
} from './executionExplorerApi'

export interface AdminExecutionExplorerPageProps {
  selectedRunId?: string | null
}

type DetailTab = 'trace' | 'explainability' | 'report'

function statusTone(status: string): BadgeTone {
  const s = status.toUpperCase()
  if (s === 'COMPLETED' || s === 'SUCCEEDED' || s === 'APPROVED' || s === 'DONE') return 'success'
  if (s === 'FAILED' || s === 'DEAD_LETTER' || s === 'ERROR' || s === 'REJECTED') return 'danger'
  if (
    s === 'INTERRUPTED' ||
    s === 'WAITING_FOR_INPUT' ||
    s === 'WAITING_APPROVAL' ||
    s === 'PENDING'
  ) {
    return 'warning'
  }
  if (s === 'RUNNING' || s === 'LEASED') return 'info'
  return 'neutral'
}

function formatDuration(ms: number | null | undefined): string {
  if (ms === null || ms === undefined) return '—'
  if (ms < 1000) return `${ms} ms`
  return `${(ms / 1000).toFixed(1)} s`
}

function formatTime(iso: string | null | undefined): string {
  if (!iso) return '—'
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return iso
  return d.toLocaleString('en-IN', {
    day: '2-digit',
    month: 'short',
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
  })
}

const NODE_KIND_LABEL: Record<ExecutionGraphNode['kind'], string> = {
  workflow: 'Workflow',
  job: 'Queued Job',
  retry: 'Retry Job',
  agent: 'AI Employee',
  tool: 'Tool Call',
  approval: 'Approval Gate',
  checkpoint: 'Checkpoint',
  field_task: 'Field Task',
  communication: 'Communication',
}

export const AdminExecutionExplorerPage: React.FC<AdminExecutionExplorerPageProps> = ({
  selectedRunId = null,
}) => {
  const auth = useAdminSessionGate()

  const [departments, setDepartments] = useState<DepartmentReferenceOption[]>([])
  const [items, setItems] = useState<ExecutionListItem[]>([])
  const [totalCount, setTotalCount] = useState(0)
  const [grievanceCount, setGrievanceCount] = useState(0)
  const [standaloneCount, setStandaloneCount] = useState(0)
  const [loadingList, setLoadingList] = useState(false)
  const [listError, setListError] = useState<string | null>(null)

  const [executionType, setExecutionType] = useState<'all' | 'grievance' | 'standalone'>('all')
  const [deptFilter, setDeptFilter] = useState('')
  const [outcomeFilter, setOutcomeFilter] = useState('all')
  const [search, setSearch] = useState('')
  const [offset, setOffset] = useState(0)
  const limit = 25

  const [detail, setDetail] = useState<ExecutionDetailResponse | null>(null)
  const [loadingDetail, setLoadingDetail] = useState(false)
  const [detailError, setDetailError] = useState<string | null>(null)
  const [detailTab, setDetailTab] = useState<DetailTab>('trace')
  const [selectedNodeId, setSelectedNodeId] = useState<string | null>(null)
  const [judgeFullscreen, setJudgeFullscreen] = useState(false)

  const [shareOpen, setShareOpen] = useState(false)
  const [shareTitle, setShareTitle] = useState('')
  const [shareMinutes, setShareMinutes] = useState(60)
  const [shareBusy, setShareBusy] = useState(false)
  const [shareResult, setShareResult] = useState<{
    viewer_path: string
    expires_at: string
    storage: string
  } | null>(null)
  const [shareError, setShareError] = useState<string | null>(null)

  const loadList = useCallback(async () => {
    if (auth.status !== 'authorized') return
    setLoadingList(true)
    setListError(null)
    try {
      const res = await fetchExecutions({
        department_id: deptFilter || undefined,
        execution_type: executionType,
        outcome: outcomeFilter,
        search: search || undefined,
        limit,
        offset,
      })
      setItems(res.items)
      setTotalCount(res.total_count)
      setGrievanceCount(res.grievance_runs_count)
      setStandaloneCount(res.standalone_runs_count)
    } catch (err) {
      setListError(err instanceof Error ? err.message : 'Unable to load execution runs.')
    } finally {
      setLoadingList(false)
    }
  }, [auth.status, deptFilter, executionType, offset, outcomeFilter, search])

  const loadDetail = useCallback(async (runId: string) => {
    if (auth.status !== 'authorized') return
    setLoadingDetail(true)
    setDetailError(null)
    try {
      const res = await fetchExecutionDetail(runId)
      setDetail(res)
      setSelectedNodeId((prev) =>
        prev && res.graph_nodes.some((n) => n.id === prev)
          ? prev
          : res.graph_nodes[0]?.id ?? null,
      )
    } catch (err) {
      setDetailError(err instanceof Error ? err.message : 'Unable to load execution details.')
    } finally {
      setLoadingDetail(false)
    }
  }, [auth.status])

  useEffect(() => {
    if (auth.status !== 'authorized') return
    let active = true
    void fetchAdminAiCatalog()
      .then((cat) => {
        if (active) setDepartments(cat.departments)
      })
      .catch(() => {})
    return () => {
      active = false
    }
  }, [auth.status])

  useEffect(() => {
    if (auth.status !== 'authorized' || selectedRunId) return
    const timer = window.setTimeout(() => {
      void loadList()
    }, 0)
    return () => window.clearTimeout(timer)
  }, [auth.status, loadList, selectedRunId])

  useEffect(() => {
    if (auth.status !== 'authorized' || !selectedRunId) return
    const timer = window.setTimeout(() => {
      void loadDetail(selectedRunId)
    }, 0)
    return () => window.clearTimeout(timer)
  }, [auth.status, loadDetail, selectedRunId])

  // Auto-refresh while a selected run is actively running or queued
  useEffect(() => {
    if (!selectedRunId || !detail) return
    if (detail.run.outcome !== 'running' && detail.run.outcome !== 'queued') return
    const interval = window.setInterval(() => {
      void loadDetail(selectedRunId)
    }, 8000)
    return () => window.clearInterval(interval)
  }, [detail, loadDetail, selectedRunId])

  useEffect(() => {
    if (!judgeFullscreen) return
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setJudgeFullscreen(false)
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [judgeFullscreen])

  const selectedNode = useMemo(
    () => detail?.graph_nodes.find((n) => n.id === selectedNodeId) ?? null,
    [detail, selectedNodeId],
  )

  const handleExportJson = () => {
    if (!detail) return
    const blob = new Blob([JSON.stringify(detail, null, 2)], { type: 'application/json' })
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = `loksuno-trace-${detail.run.run_id.slice(0, 8)}.json`
    a.click()
    URL.revokeObjectURL(url)
  }

  const handlePublishShare = async () => {
    if (!detail || shareTitle.trim().length < 3) return
    setShareBusy(true)
    setShareError(null)
    try {
      const res = await createExecutionShare(detail.run.run_id, {
        title: shareTitle.trim(),
        expires_in_minutes: shareMinutes,
      })
      setShareResult(res)
    } catch (err) {
      setShareError(err instanceof Error ? err.message : 'Unable to create share link.')
    } finally {
      setShareBusy(false)
    }
  }

  if (auth.status !== 'authorized') {
    return <AdminAuthStateView auth={auth} />
  }

  const columns: DataTableColumn<ExecutionListItem>[] = [
    {
      id: 'run',
      header: 'Execution',
      renderCell: (row) => (
        <div className="space-y-0.5">
          <div className="flex flex-wrap items-center gap-2">
            <span className="font-medium text-[var(--ls-ink)]">
              {row.tracking_ref || row.workflow_name.replaceAll('_', ' ')}
            </span>
            {row.is_synthetic ? <StatusBadge label="Synthetic" tone="warning" /> : null}
            {row.is_sensitive ? <StatusBadge label="Sensitive" tone="danger" /> : null}
          </div>
          <div className="font-mono text-[11px] text-[var(--ls-muted)]">
            {row.run_id.slice(0, 8)} · {row.execution_type === 'grievance' ? 'Grievance' : 'Standalone'}
            {row.child_runs_count > 1 ? ` · ${row.child_runs_count} agent runs` : ''}
          </div>
        </div>
      ),
    },
    {
      id: 'department',
      header: 'Department & AI Employee',
      renderCell: (row) => (
        <div>
          <div className="text-xs font-medium text-[var(--ls-ink)]">
            {row.employee_name || row.department_name || 'Platform'}
          </div>
          <div className="text-[11px] text-[var(--ls-muted)]">
            {row.department_code ? `${row.department_code}` : 'System'}
            {row.revision_number ? ` · v${row.revision_number}` : ''}
            {row.model_name ? ` · ${row.model_name}` : ''}
          </div>
        </div>
      ),
    },
    {
      id: 'status',
      header: 'Status',
      renderCell: (row) => (
        <div className="flex items-center gap-1.5">
          <StatusBadge label={row.status} tone={statusTone(row.status)} />
          {row.pending_approvals > 0 ? (
            <StatusBadge label={`${row.pending_approvals} approval`} tone="warning" />
          ) : null}
        </div>
      ),
    },
    {
      id: 'confidence',
      header: 'Triage confidence',
      renderCell: (row) => <ModelConfidence value={row.classification_confidence} />,
    },
    {
      id: 'telemetry',
      header: 'Activity',
      renderCell: (row) => (
        <div className="font-mono text-[11px] ls-tabular text-[var(--ls-ink-secondary)]">
          {row.event_count} events ·{' '}
          {row.tool_calls_used !== null ? `${row.tool_calls_used} tools` : 'tools n/a'}
          {row.attempt_count > 1 ? ` · ${row.attempt_count} attempts` : ''}
        </div>
      ),
    },
    {
      id: 'duration',
      header: 'Elapsed',
      renderCell: (row) => (
        <span className="font-mono text-xs ls-tabular text-[var(--ls-ink-secondary)]">
          {formatDuration(row.duration_ms)}
        </span>
      ),
    },
    {
      id: 'created',
      header: 'Started',
      renderCell: (row) => (
        <span className="text-[11px] ls-tabular text-[var(--ls-muted)]">
          {formatTime(row.started_at ?? row.created_at)}
        </span>
      ),
    },
  ]

  // Detail View
  if (selectedRunId) {
    const content = (
      <div className="space-y-4">
        {detailError ? <InlineNotice tone="danger" description={detailError} /> : null}

        {loadingDetail && !detail ? (
          <div className="rounded-[var(--ls-radius-panel)] border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-6 text-xs text-[var(--ls-muted)]">
            Loading persisted execution trace…
          </div>
        ) : detail ? (
          <>
            {/* Summary strip */}
            <div className="grid grid-cols-2 divide-x divide-y divide-[var(--ls-divider)] rounded-[var(--ls-radius-panel)] border border-[var(--ls-divider)] bg-[var(--ls-surface)] sm:grid-cols-3 xl:grid-cols-6 xl:divide-y-0">
              <div className="px-4 py-3">
                <div className="text-[11px] text-[var(--ls-muted)]">Status</div>
                <div className="mt-1">
                  <StatusBadge label={detail.run.status} tone={statusTone(detail.run.status)} />
                </div>
              </div>
              <div className="px-4 py-3">
                <div className="text-[11px] text-[var(--ls-muted)]">Department / Employee</div>
                <div className="mt-1 truncate text-xs font-medium text-[var(--ls-ink)]">
                  {detail.run.department_code ? `${detail.run.department_code} · ` : ''}
                  {detail.run.employee_name || detail.run.department_name || 'Platform'}
                  {detail.run.revision_number ? ` (v${detail.run.revision_number})` : ''}
                </div>
              </div>
              <div className="px-4 py-3">
                <div className="text-[11px] text-[var(--ls-muted)]">Triage confidence</div>
                <div className="mt-1">
                  <ModelConfidence value={detail.run.classification_confidence} />
                </div>
              </div>
              <div className="px-4 py-3">
                <div className="text-[11px] text-[var(--ls-muted)]">Recorded Events</div>
                <div className="mt-1 font-mono text-sm font-semibold ls-tabular text-[var(--ls-ink)]">
                  {detail.timeline.length}
                </div>
              </div>
              <div className="px-4 py-3">
                <div className="text-[11px] text-[var(--ls-muted)]">Tool Calls / Attempts</div>
                <div className="mt-1 font-mono text-sm font-semibold ls-tabular text-[var(--ls-ink)]">
                  {detail.run.tool_calls_used !== null ? detail.run.tool_calls_used : '—'} /{' '}
                  {detail.run.attempt_count || 1}
                </div>
              </div>
              <div className="px-4 py-3">
                <div className="text-[11px] text-[var(--ls-muted)]">Elapsed Time</div>
                <div className="mt-1 font-mono text-sm font-semibold ls-tabular text-[var(--ls-ink)]">
                  {formatDuration(detail.report.elapsed_ms)}
                </div>
              </div>
            </div>

            {detail.run.is_synthetic ? (
              <InlineNotice
                tone="warning"
                description="Synthetic test execution: generated from controlled verification data, not a real citizen grievance."
              />
            ) : null}

            {detail.missing_telemetry.length > 0 ? (
              <InlineNotice
                tone="info"
                description={`Observed telemetry gaps: ${detail.missing_telemetry.join(' ')}`}
              />
            ) : null}

            <div className="flex flex-wrap items-center justify-between gap-2 print:hidden">
              <ContextualSelector
                label="Execution detail views"
                mode="segmented"
                value={detailTab}
                onChange={(v) => setDetailTab(v as DetailTab)}
                options={[
                  { value: 'trace', label: 'Graph & Timeline' },
                  { value: 'explainability', label: 'Explainability' },
                  { value: 'report', label: 'Report' },
                ]}
              />
              <div className="flex flex-wrap items-center gap-2">
                <Button
                  variant="secondary"
                  size="sm"
                  onClick={() => setJudgeFullscreen((v) => !v)}
                >
                  {judgeFullscreen ? 'Exit Demo View' : 'Judge Demo View'}
                </Button>
                <Button variant="secondary" size="sm" onClick={() => window.print()}>
                  Print Report
                </Button>
                <Button variant="secondary" size="sm" onClick={handleExportJson}>
                  Export JSON
                </Button>
                <Button
                  variant="primary"
                  size="sm"
                  disabled={!detail.share_eligible}
                  onClick={() => {
                    setShareTitle(
                      detail.run.tracking_ref
                        ? `Trace ${detail.run.tracking_ref}`
                        : `Execution ${detail.run.run_id.slice(0, 8)}`,
                    )
                    setShareResult(null)
                    setShareError(null)
                    setShareOpen(true)
                  }}
                >
                  Share Redacted Link
                </Button>
              </div>
            </div>

            {!detail.share_eligible && detail.share_block_reason ? (
              <p className="text-[11px] text-[var(--ls-muted)]">
                Public sharing disabled: {detail.share_block_reason}
              </p>
            ) : null}

            {detailTab === 'trace' && (
              <div className="grid grid-cols-1 gap-4 lg:grid-cols-12">
                {/* Observed Execution Graph */}
                <section className="space-y-3 rounded-[var(--ls-radius-panel)] border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-4 lg:col-span-5">
                  <div className="flex items-center justify-between border-b border-[var(--ls-divider)] pb-2">
                    <h2 className="text-sm font-semibold text-[var(--ls-ink)]">
                      Observed Execution Graph
                    </h2>
                    <span className="font-mono text-[11px] ls-tabular text-[var(--ls-muted)]">
                      {detail.graph_nodes.length} nodes · {detail.graph_edges.length} links
                    </span>
                  </div>
                  <div className="space-y-2">
                    {detail.graph_nodes.map((node) => {
                      const incoming = detail.graph_edges.filter((e) => e.target === node.id)
                      const active = selectedNodeId === node.id
                      return (
                        <button
                          key={node.id}
                          type="button"
                          onClick={() => setSelectedNodeId(node.id)}
                          className={`w-full rounded-[var(--ls-radius-control)] border p-3 text-left transition-colors ${
                            active
                              ? 'border-[var(--ls-brand)] bg-[var(--ls-selected)]'
                              : 'border-[var(--ls-divider)] bg-[var(--ls-surface)] hover:bg-[var(--ls-hover)]'
                          }`}
                        >
                          <div className="flex items-center justify-between gap-2">
                            <span className="text-[11px] font-medium text-[var(--ls-muted)]">
                              {NODE_KIND_LABEL[node.kind]}
                              {incoming[0]?.label ? ` ← ${incoming[0].label}` : ''}
                            </span>
                            <StatusBadge label={node.status} tone={statusTone(node.status)} />
                          </div>
                          <div className="mt-1 text-xs font-semibold text-[var(--ls-ink)]">
                            {node.label}
                          </div>
                          {node.subtitle ? (
                            <div className="mt-0.5 font-mono text-[11px] text-[var(--ls-muted)]">
                              {node.subtitle}
                              {node.duration_ms !== null ? ` · ${formatDuration(node.duration_ms)}` : ''}
                            </div>
                          ) : null}
                        </button>
                      )
                    })}
                  </div>
                  {selectedNode ? (
                    <div className="rounded-[var(--ls-radius-control)] border border-[var(--ls-divider)] bg-[var(--ls-surface-subtle)] p-3 text-xs">
                      <div className="font-semibold text-[var(--ls-ink)]">Selected node</div>
                      <div className="mt-1 font-mono text-[11px] text-[var(--ls-muted)]">
                        {selectedNode.id}
                      </div>
                      <div className="mt-1 text-[var(--ls-ink-secondary)]">
                        {selectedNode.detail || 'No additional detail recorded.'}
                      </div>
                    </div>
                  ) : null}
                </section>

                {/* Chronological Event Timeline */}
                <section className="space-y-3 rounded-[var(--ls-radius-panel)] border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-4 lg:col-span-7">
                  <div className="flex items-center justify-between border-b border-[var(--ls-divider)] pb-2">
                    <h2 className="text-sm font-semibold text-[var(--ls-ink)]">
                      Chronological Timeline
                    </h2>
                    <span className="font-mono text-[11px] ls-tabular text-[var(--ls-muted)]">
                      {detail.timeline.length} persisted event(s)
                    </span>
                  </div>
                  {detail.timeline.length === 0 ? (
                    <p className="py-6 text-center text-xs text-[var(--ls-muted)]">
                      No execution events have been persisted for this run yet.
                    </p>
                  ) : (
                    <ol className="divide-y divide-[var(--ls-divider)]">
                      {detail.timeline.map((ev) => (
                        <li key={ev.event_id} className="py-3 text-xs">
                          <div className="flex flex-wrap items-center justify-between gap-2">
                            <div className="flex flex-wrap items-center gap-2">
                              <span className="font-mono text-[11px] ls-tabular text-[var(--ls-muted)]">
                                #{ev.seq_id}
                              </span>
                              <span className="font-semibold text-[var(--ls-ink)]">
                                {ev.event_type}
                              </span>
                              <StatusBadge label={ev.actor_kind} tone="neutral" />
                              {ev.classification_confidence != null && (
                                <ModelConfidence
                                  label="Triage confidence"
                                  value={ev.classification_confidence}
                                />
                              )}
                              {ev.is_retry ? <StatusBadge label="Retry" tone="warning" /> : null}
                              {ev.status ? (
                                <StatusBadge label={ev.status} tone={statusTone(ev.status)} />
                              ) : null}
                            </div>
                            <span className="font-mono text-[11px] ls-tabular text-[var(--ls-muted)]">
                              {formatTime(ev.occurred_at)}
                              {ev.duration_ms !== null ? ` · ${formatDuration(ev.duration_ms)}` : ''}
                            </span>
                          </div>
                          {Object.keys(ev.safe_payload).length > 0 ? (
                            <pre className="mt-2 overflow-x-auto rounded border border-[var(--ls-divider)] bg-[var(--ls-surface-subtle)] p-2 font-mono text-[11px] text-[var(--ls-ink-secondary)]">
                              {JSON.stringify(ev.safe_payload, null, 2)}
                            </pre>
                          ) : null}
                        </li>
                      ))}
                    </ol>
                  )}
                </section>
              </div>
            )}

            {detailTab === 'explainability' && (
              <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
                <section className="space-y-3 rounded-[var(--ls-radius-panel)] border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-4">
                  <h2 className="border-b border-[var(--ls-divider)] pb-2 text-sm font-semibold text-[var(--ls-ink)]">
                    Decision Summaries
                  </h2>
                  {detail.decision_summaries.length === 0 ? (
                    <p className="text-xs text-[var(--ls-muted)]">
                      No sanitized decision summaries were recorded. Hidden model chain-of-thought and private prompts are never exposed.
                    </p>
                  ) : (
                    <ul className="divide-y divide-[var(--ls-divider)] text-xs">
                      {detail.decision_summaries.map((d, idx) => (
                        <li key={`${d.event_type}-${idx}`} className="py-2.5">
                          <div className="font-medium text-[var(--ls-ink)]">{d.event_type}</div>
                          <p className="mt-0.5 text-[var(--ls-ink-secondary)]">{d.summary}</p>
                        </li>
                      ))}
                    </ul>
                  )}
                </section>

                <section className="space-y-3 rounded-[var(--ls-radius-panel)] border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-4">
                  <h2 className="border-b border-[var(--ls-divider)] pb-2 text-sm font-semibold text-[var(--ls-ink)]">
                    Policy, Permissions &amp; Approvals
                  </h2>
                  {detail.approvals.length > 0 ? (
                    <ul className="divide-y divide-[var(--ls-divider)] text-xs">
                      {detail.approvals.map((ap) => (
                        <li key={ap.approval_id} className="flex items-start justify-between gap-2 py-2.5">
                          <div>
                            <div className="font-medium text-[var(--ls-ink)]">{ap.tool_name}</div>
                            <div className="text-[11px] text-[var(--ls-muted)]">
                              {ap.rationale || ap.action_type}
                            </div>
                          </div>
                          <StatusBadge label={ap.status} tone={statusTone(ap.status)} />
                        </li>
                      ))}
                    </ul>
                  ) : (
                    <p className="text-xs text-[var(--ls-muted)]">
                      No approval gates triggered for this run.
                    </p>
                  )}
                  {detail.policy_checks.length > 0 ? (
                    <div className="border-t border-[var(--ls-divider)] pt-2">
                      <div className="mb-1 text-xs font-medium text-[var(--ls-ink)]">
                        Recorded policy events
                      </div>
                      <ul className="space-y-1 text-[11px] text-[var(--ls-ink-secondary)]">
                        {detail.policy_checks.map((pc, i) => (
                          <li key={i}>
                            <span className="font-mono">{pc.event_type}</span>: {pc.detail}
                          </li>
                        ))}
                      </ul>
                    </div>
                  ) : null}
                  {detail.field_tasks && detail.field_tasks.length > 0 ? (
                    <div className="border-t border-[var(--ls-divider)] pt-3">
                      <div className="mb-2 text-xs font-medium text-[var(--ls-ink)]">
                        Field Work &amp; Communications
                      </div>
                      <ul className="space-y-2 text-[11px]">
                        {detail.field_tasks.map((ft) => (
                          <li
                            key={ft.id}
                            className="rounded border border-[var(--ls-divider)] bg-[var(--ls-surface-paper)] p-2"
                          >
                            <div className="flex items-center justify-between gap-2">
                              <span className="font-medium text-[var(--ls-ink)]">
                                {ft.action_required}
                              </span>
                              <StatusBadge label={ft.workflow_state} tone={statusTone(ft.workflow_state)} />
                            </div>
                            {ft.communications.length > 0 ? (
                              <div className="mt-1 space-y-0.5 text-[var(--ls-muted)]">
                                {ft.communications.map((c) => (
                                  <div key={c.id}>
                                    {c.direction}: {c.delivery_status}
                                    {c.interpretation ? ` · ${c.interpretation}` : ''}
                                    {c.contact_provenance ? ` · ${c.contact_provenance}` : ''}
                                  </div>
                                ))}
                              </div>
                            ) : null}
                          </li>
                        ))}
                      </ul>
                    </div>
                  ) : null}
                </section>
              </div>
            )}

            {detailTab === 'report' && (
              <section className="space-y-4 rounded-[var(--ls-radius-panel)] border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-5 text-xs">
                <div className="border-b border-[var(--ls-divider)] pb-3">
                  <h2 className="text-base font-semibold text-[var(--ls-ink)]">
                    Sanitized Execution Report
                  </h2>
                  <p className="mt-0.5 font-mono text-[11px] text-[var(--ls-muted)]">
                    Run {detail.run.run_id} · {detail.run.workflow_name}
                  </p>
                </div>
                <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
                  <div>
                    <h3 className="font-semibold text-[var(--ls-ink)]">Objective</h3>
                    <p className="mt-1 text-[var(--ls-ink-secondary)]">{detail.report.objective}</p>
                  </div>
                  <div>
                    <h3 className="font-semibold text-[var(--ls-ink)]">Result</h3>
                    <p className="mt-1 text-[var(--ls-ink-secondary)]">
                      {detail.report.result} · Elapsed: {formatDuration(detail.report.elapsed_ms)}
                    </p>
                  </div>
                  <div>
                    <h3 className="font-semibold text-[var(--ls-ink)]">Findings</h3>
                    <ul className="mt-1 list-disc space-y-1 pl-4 text-[var(--ls-ink-secondary)]">
                      {detail.report.findings.map((f, i) => (
                        <li key={i}>{f}</li>
                      ))}
                    </ul>
                  </div>
                  <div>
                    <h3 className="font-semibold text-[var(--ls-ink)]">Actions &amp; Approvals</h3>
                    <ul className="mt-1 list-disc space-y-1 pl-4 text-[var(--ls-ink-secondary)]">
                      {detail.report.proposed_actions.map((a, i) => (
                        <li key={`p-${i}`}>Proposed: {a}</li>
                      ))}
                      {detail.report.executed_actions.map((a, i) => (
                        <li key={`e-${i}`}>Executed: {a}</li>
                      ))}
                      {detail.report.approvals_summary.map((a, i) => (
                        <li key={`a-${i}`}>Approval: {a}</li>
                      ))}
                      {detail.report.proposed_actions.length === 0 &&
                      detail.report.executed_actions.length === 0 &&
                      detail.report.approvals_summary.length === 0 ? (
                        <li>No actions or approvals recorded.</li>
                      ) : null}
                    </ul>
                  </div>
                  {detail.report.evidence_refs.length > 0 ? (
                    <div>
                      <h3 className="font-semibold text-[var(--ls-ink)]">Source References</h3>
                      <ul className="mt-1 list-disc space-y-1 pl-4 font-mono text-[11px] text-[var(--ls-ink-secondary)]">
                        {detail.report.evidence_refs.map((ref, i) => (
                          <li key={i}>{ref}</li>
                        ))}
                      </ul>
                    </div>
                  ) : null}
                  {detail.report.limitations.length > 0 ? (
                    <div>
                      <h3 className="font-semibold text-[var(--ls-ink)]">Limitations</h3>
                      <ul className="mt-1 list-disc space-y-1 pl-4 text-[var(--ls-ink-secondary)]">
                        {detail.report.limitations.map((lim, i) => (
                          <li key={i}>{lim}</li>
                        ))}
                      </ul>
                    </div>
                  ) : null}
                </div>
              </section>
            )}
          </>
        ) : null}
      </div>
    )

    if (judgeFullscreen) {
      return (
        <div className="min-h-screen bg-[var(--ls-canvas)] p-6 text-[var(--ls-ink)]">
          <div className="mx-auto max-w-6xl space-y-4">
            <div className="flex items-center justify-between border-b border-[var(--ls-divider)] pb-3">
              <div>
                <h1 className="text-lg font-semibold">
                  LokSuno Execution Trace {detail?.run.tracking_ref ? `— ${detail.run.tracking_ref}` : ''}
                </h1>
                <p className="font-mono text-xs text-[var(--ls-muted)]">{selectedRunId}</p>
              </div>
              <Button variant="secondary" size="sm" onClick={() => setJudgeFullscreen(false)}>
                Exit Fullscreen (Esc)
              </Button>
            </div>
            {content}
          </div>
        </div>
      )
    }

    return (
      <WorkspaceShell
        workspaceLabel="LokSuno Administration"
        navAriaLabel="Administration navigation"
        navItems={getAdminNavItems('/admin/executions')}
        title={detail?.run.tracking_ref ? `Execution · ${detail.run.tracking_ref}` : 'Execution Detail'}
        subtitle={`Run ${selectedRunId}`}
        headerAction={
          <div className="flex items-center gap-2">
            <Button variant="secondary" size="sm" onClick={() => navigateSpa('/admin/executions')}>
              ← All executions
            </Button>
            <Button variant="secondary" size="sm" onClick={() => void loadDetail(selectedRunId)}>
              Refresh
            </Button>
          </div>
        }
        userLabel={auth.email}
        onSignOut={() => void auth.signOutToLogin()}
        showEmergencyCall={false}
      >
        {content}
        <ModalDialog
          open={shareOpen}
          onClose={() => setShareOpen(false)}
          title="Share Sanitized Execution Trace"
          description="Creates an expiring, revocable public viewer link backed by PostgreSQL. Sensitive and identity-hiding records remain blocked."
        >
          <div className="space-y-3 text-xs">
            {shareError ? <InlineNotice tone="danger" description={shareError} /> : null}
            {shareResult ? (
              <div className="space-y-2 rounded-[var(--ls-radius-control)] border border-[var(--ls-divider)] bg-[var(--ls-surface-subtle)] p-3">
                <div className="font-medium text-[var(--ls-ink)]">
                  Link published ({shareResult.storage})
                </div>
                <code className="block break-all font-mono text-[11px] text-[var(--ls-ink-secondary)]">
                  {window.location.origin}
                  {shareResult.viewer_path}
                </code>
                <div className="text-[11px] text-[var(--ls-muted)]">
                  Expires {formatTime(shareResult.expires_at)}
                </div>
                <div className="flex gap-2">
                  <Button
                    variant="secondary"
                    size="sm"
                    onClick={() =>
                      void navigator.clipboard?.writeText(
                        `${window.location.origin}${shareResult.viewer_path}`,
                      )
                    }
                  >
                    Copy URL
                  </Button>
                  <Button
                    variant="primary"
                    size="sm"
                    onClick={() => window.open(shareResult.viewer_path, '_blank', 'noopener')}
                  >
                    Open Viewer
                  </Button>
                </div>
              </div>
            ) : (
              <>
                <div>
                  <label className="block font-medium text-[var(--ls-ink)]">Public title</label>
                  <input
                    type="text"
                    value={shareTitle}
                    onChange={(e) => setShareTitle(e.target.value)}
                    className="mt-1 w-full rounded-[var(--ls-radius-control)] border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-3 py-2 text-xs"
                  />
                </div>
                <div>
                  <label className="block font-medium text-[var(--ls-ink)]">Expires in</label>
                  <Select
                    value={String(shareMinutes)}
                    onChange={(e) => setShareMinutes(Number(e.target.value))}
                    className="mt-1"
                  >
                    <option value="30">30 minutes</option>
                    <option value="60">1 hour</option>
                    <option value="360">6 hours</option>
                    <option value="1440">24 hours</option>
                  </Select>
                </div>
                <div className="flex justify-end gap-2 pt-2">
                  <Button variant="secondary" size="sm" onClick={() => setShareOpen(false)}>
                    Cancel
                  </Button>
                  <Button
                    variant="primary"
                    size="sm"
                    disabled={shareBusy || shareTitle.trim().length < 3}
                    onClick={() => void handlePublishShare()}
                  >
                    {shareBusy ? 'Publishing…' : 'Publish link'}
                  </Button>
                </div>
              </>
            )}
          </div>
        </ModalDialog>
      </WorkspaceShell>
    )
  }

  // List View
  return (
    <WorkspaceShell
      workspaceLabel="LokSuno Administration"
      navAriaLabel="Administration navigation"
      navItems={getAdminNavItems('/admin/executions')}
      title="Execution Explorer"
      subtitle="Observed workflow runs, autonomous AI employee investigations, tool receipts, and sanitized audit reports."
      headerAction={
        <div className="flex items-center gap-2">
          <Button variant="secondary" size="sm" onClick={() => navigateSpa('/admin/operations')}>
            Operations
          </Button>
          <Button variant="secondary" size="sm" onClick={() => void loadList()}>
            Refresh
          </Button>
        </div>
      }
      userLabel={auth.email}
      onSignOut={() => void auth.signOutToLogin()}
      showEmergencyCall={false}
    >
      <div className="space-y-4">
        {listError ? <InlineNotice tone="danger" description={listError} /> : null}

        <div className="grid grid-cols-3 divide-x divide-[var(--ls-divider)] rounded-[var(--ls-radius-panel)] border border-[var(--ls-divider)] bg-[var(--ls-surface)]">
          <div className="px-4 py-3">
            <div className="text-xs text-[var(--ls-muted)]">Total Runs</div>
            <div className="mt-1 font-mono text-xl font-semibold ls-tabular text-[var(--ls-ink)]">
              {listError ? 'Unavailable' : totalCount}
            </div>
          </div>
          <div className="px-4 py-3">
            <div className="text-xs text-[var(--ls-muted)]">Grievance Investigations</div>
            <div className="mt-1 font-mono text-xl font-semibold ls-tabular text-[var(--ls-ink)]">
              {listError ? 'Unavailable' : grievanceCount}
            </div>
          </div>
          <div className="px-4 py-3">
            <div className="text-xs text-[var(--ls-muted)]">Standalone Runs</div>
            <div className="mt-1 font-mono text-xl font-semibold ls-tabular text-[var(--ls-ink)]">
              {listError ? 'Unavailable' : standaloneCount}
            </div>
          </div>
        </div>

        <div className="overflow-hidden rounded-[var(--ls-radius-panel)] border border-[var(--ls-divider)] bg-[var(--ls-surface)]">
          <p className="px-4 pt-3 text-xs text-[var(--ls-muted)]">
            Triage confidence is the model’s estimate for the latest classification attempt.
            A dash means no score is available.
          </p>
          <Toolbar
            leading={
              <SearchInput
                ariaLabel="Search executions"
                placeholder="Search run ID, grievance ref, department, or employee…"
                value={search}
                onChange={(v) => {
                  setOffset(0)
                  setSearch(v)
                }}
                loading={loadingList}
                className="min-w-[240px] max-w-sm"
              />
            }
            actions={
              <div className="flex flex-wrap items-center gap-2">
                <Select
                  aria-label="Execution type"
                  value={executionType}
                  onChange={(e) => {
                    setOffset(0)
                    setExecutionType(e.target.value as 'all' | 'grievance' | 'standalone')
                  }}
                  className="w-auto min-w-[140px]"
                >
                  <option value="all">All types</option>
                  <option value="grievance">Grievance runs</option>
                  <option value="standalone">Standalone runs</option>
                </Select>
                <Select
                  aria-label="Filter by department"
                  value={deptFilter}
                  onChange={(e) => {
                    setOffset(0)
                    setDeptFilter(e.target.value)
                  }}
                  className="w-auto min-w-[150px]"
                >
                  <option value="">All departments</option>
                  {departments.map((d) => (
                    <option key={d.id} value={d.id}>
                      {d.source_department_id} · {d.department_name}
                    </option>
                  ))}
                </Select>
                <Select
                  aria-label="Filter by outcome"
                  value={outcomeFilter}
                  onChange={(e) => {
                    setOffset(0)
                    setOutcomeFilter(e.target.value)
                  }}
                  className="w-auto min-w-[130px]"
                >
                  <option value="all">All outcomes</option>
                  <option value="running">Running</option>
                  <option value="waiting">Waiting approval</option>
                  <option value="completed">Completed</option>
                  <option value="failed">Failed</option>
                  <option value="queued">Queued</option>
                </Select>
              </div>
            }
          />

          <DataTable<ExecutionListItem>
            ariaLabel="Execution runs"
            columns={columns}
            rows={items}
            getRowKey={(r) => r.run_id}
            onRowActivate={(r) => navigateSpa(`/admin/executions/${encodeURIComponent(r.run_id)}`)}
            loading={loadingList}
            loadingState={
              <p className="p-6 text-center text-xs text-[var(--ls-muted)]">
                Loading execution history…
              </p>
            }
            emptyState={
              <p className="p-6 text-center text-xs text-[var(--ls-muted)]">
                No execution runs match the selected filters.
              </p>
            }
          />

          {totalCount > limit ? (
            <div className="flex items-center justify-between border-t border-[var(--ls-divider)] px-4 py-2.5 text-xs text-[var(--ls-muted)]">
              <span className="ls-tabular">
                Showing {offset + 1}–{Math.min(offset + limit, totalCount)} of {totalCount}
              </span>
              <div className="flex gap-2">
                <Button
                  variant="secondary"
                  size="sm"
                  disabled={offset === 0}
                  onClick={() => setOffset(Math.max(0, offset - limit))}
                >
                  Previous
                </Button>
                <Button
                  variant="secondary"
                  size="sm"
                  disabled={offset + limit >= totalCount}
                  onClick={() => setOffset(offset + limit)}
                >
                  Next
                </Button>
              </div>
            </div>
          ) : null}
        </div>
      </div>
    </WorkspaceShell>
  )
}
