import React, { useState } from 'react'
import { Button, InlineNotice, StatusBadge } from '../../components/ui'
import { featureAuthFetch } from '../sharedAuthFetch'

export interface DiffLineItem {
  kind: 'context' | 'added' | 'removed' | 'header'
  text: string
}

export interface ConfigFieldChangeItem {
  field: string
  current: string
  proposed: string
  is_multiline: boolean
  diff_lines: DiffLineItem[]
}

export interface ConfigDiffCardData {
  type: 'config_diff_card'
  proposal_id: string
  department_id: string
  source_department_id: string
  department_name: string
  action: 'CREATE' | 'DIFF'
  status: 'PENDING' | 'PUBLISHING' | 'APPROVED' | 'REJECTED' | 'FAILED'
  current_published_revision: number | null
  base_draft_version: number | null
  proposal_version: number
  content_sha256: string
  validation_valid: boolean
  validation_errors: string[]
  validation_warnings: string[]
  manual_edited: boolean
  preserved_fields_count: number
  live_employee_untouched: boolean
  is_latest?: boolean
  historical_only?: boolean
  superseded_by_version?: number | null
  changes: ConfigFieldChangeItem[]
}

export interface EmployeeTableData {
  type: 'employee_table'
  title: string
  policy_version?: string | null
  total: number
  rows: Array<{
    department_id: string
    source_department_id: string
    department_name: string
    live_status: string
    published_revision?: number | null
    model?: string | null
    taluka_scope_count: number
    pending_proposal_id?: string | null
    pending_proposal_version?: number | null
    pending_proposal_action?: string | null
  }>
}

export interface GrievanceTableData {
  type: 'grievance_table'
  title: string
  total: number
  rows: Array<{
    reference: string
    category: string
    status: string
    severity?: string | null
    summary: string
    error_code?: string | null
    recommended_action?: string | null
  }>
  empty_reason?: string | null
}

export interface KpiRowData {
  type: 'kpi_row'
  title: string
  items: Array<{
    label: string
    value: string
    detail?: string | null
    tone: 'neutral' | 'success' | 'warning' | 'danger'
  }>
}

export interface BarChartData {
  type: 'bar_chart'
  title: string
  subtitle?: string | null
  unit?: string
  series: Array<{ label: string; value: number }>
  empty_reason?: string | null
}

export interface PolicyComparisonData {
  type: 'policy_comparison'
  title: string
  left_label: string
  right_label: string
  rows: Array<{
    attribute: string
    left_value: string
    right_value: string
    changed: boolean
  }>
  note?: string | null
  historical_unverified?: boolean
}

export interface ErrorReportData {
  type: 'error_report'
  error_code: string
  title: string
  detail: string
  source: string
  recoverable: boolean
  suggested_action?: string | null
}

export interface WorkforceTableRow {
  department_id: string
  source_department_id: string
  department_name: string
  employee_status: string
  published_revision?: number | null
  workforce_state:
    | 'unconfigured'
    | 'unpublished'
    | 'paused'
    | 'failed'
    | 'active'
    | 'waiting'
    | 'stale_unknown'
    | 'idle'
  open_grievances: number
  resolved_or_closed_grievances: number
  completed_jobs: number
  pending_jobs: number
  failed_jobs: number
  dead_letter_jobs: number
  waiting_threads: number
  pending_approvals: number
  open_work_orders: number
  error_codes: string[]
  completed_jobs_with_open_cases: boolean
}

export interface WorkforceTableData {
  type: 'workforce_table'
  title: string
  total: number
  active_leases: number
  heartbeat_status: 'fresh' | 'stale' | 'missing'
  latest_heartbeat_at?: string | null
  rows: WorkforceTableRow[]
  note?: string | null
}

export interface CaseTimelineData {
  type: 'case_timeline'
  tracking_ref: string
  department_code: string
  case_status: string
  case_version: number
  priority: string
  thread_status?: string | null
  epoch?: number | null
  checkpoint_cursor?: string | null
  active_leases: number
  heartbeat_status: 'fresh' | 'stale' | 'missing'
  blocker_code: string
  blocker_detail: string
  next_permitted_action: string
  waits: Array<{
    wait_kind: string
    resume_event_kind?: string | null
    status: string
    wake_at?: string | null
  }>
  tool_steps: Array<{
    tool_name: string
    status: string
    duration_ms?: number | null
    error_code?: string | null
    created_at?: string | null
  }>
  source_refs: string[]
}

export interface RecoveryProposalCardData {
  type: 'recovery_proposal_card'
  proposal_id: string
  operation: string
  status: 'PENDING' | 'CLAIMING' | 'BLOCKED' | 'APPROVED' | 'REJECTED' | 'FAILED' | 'UNKNOWN'
  content_sha256: string
  permissible: boolean
  blocked_reason?: string | null
  target_label: string
  case_version?: number | null
  impact_summary: string
  reason: string
  approval_endpoint: string
  executed: boolean
  worker_started: boolean
}

export interface ToolSourcesData {
  type: 'tool_sources'
  tool_name: string
  outcome: 'SUCCEEDED' | 'FAILED' | 'BLOCKED' | 'DENIED'
  duration_ms: number
  source_refs: string[]
  summary: string
}

export type ManagerUiBlockData =
  | ConfigDiffCardData
  | EmployeeTableData
  | GrievanceTableData
  | KpiRowData
  | BarChartData
  | PolicyComparisonData
  | ErrorReportData
  | WorkforceTableData
  | CaseTimelineData
  | RecoveryProposalCardData
  | ToolSourcesData

interface BlockRendererProps {
  onOpenProposal: (proposalId: string) => void
  onProposalsChanged: () => void
  onInspectDepartment?: (departmentId: string) => void
}

async function blockFetch(path: string, init: RequestInit = {}): Promise<Response> {
  const headers = new Headers(init.headers)
  if (init.body && !headers.has('Content-Type')) {
    headers.set('Content-Type', 'application/json')
  }
  return featureAuthFetch(path, { ...init, headers })
}

function diffLineClass(kind: DiffLineItem['kind']): string {
  if (kind === 'added') return 'bg-[var(--ls-state-success-bg)] text-[var(--ls-state-success-fg)]'
  if (kind === 'removed') return 'bg-[var(--ls-state-danger-bg)] text-[var(--ls-state-danger-fg)]'
  if (kind === 'header') return 'bg-[var(--ls-surface-subtle)] text-[var(--ls-muted)]'
  return 'text-[var(--ls-ink-secondary)]'
}

const ConfigDiffCardComponent: React.FC<{
  data: ConfigDiffCardData
} & BlockRendererProps> = ({ data, onOpenProposal, onProposalsChanged }) => {
  const [card, setCard] = useState<ConfigDiffCardData>(data)
  const [busy, setBusy] = useState<'approve' | 'cancel' | 'refresh' | null>(null)
  const [staleWarning, setStaleWarning] = useState<string | null>(null)
  const [feedback, setFeedback] = useState<{
    tone: 'success' | 'danger' | 'warning' | 'info'
    text: string
  } | null>(null)
  const [reviewAcknowledged, setReviewAcknowledged] = useState(true)

  const refreshFromServer = async () => {
    setBusy('refresh')
    try {
      const res = await blockFetch(`/officer/operations/manager/onboarding/proposals/${card.proposal_id}`)
      if (!res.ok) {
        setFeedback({ tone: 'danger', text: `Failed to refresh proposal (HTTP ${res.status}).` })
        return
      }
      const detail = (await res.json()) as {
        config_diff_card?: ConfigDiffCardData
      }
      if (!detail.config_diff_card) {
        setFeedback({
          tone: 'danger',
          text: 'Server did not return a rebuilt diff card. Open Edit to review full latest state.',
        })
        return
      }
      // Replace the ENTIRE card strictly with the server-rebuilt diff (added/removed fields + multiline lines).
      setCard({
        ...detail.config_diff_card,
        is_latest:
          detail.config_diff_card.status === 'PENDING' || detail.config_diff_card.status === 'FAILED',
        historical_only:
          detail.config_diff_card.status !== 'PENDING' && detail.config_diff_card.status !== 'FAILED',
      })
      setReviewAcknowledged(false)
      onProposalsChanged()
    } finally {
      setBusy(null)
    }
  }

  const handleApprove = async () => {
    setBusy('approve')
    setFeedback(null)
    try {
      const res = await blockFetch(
        `/officer/operations/manager/onboarding/proposals/${card.proposal_id}/decision`,
        {
          method: 'POST',
          body: JSON.stringify({
            decision: 'approve',
            reason: `Approved preview v${card.proposal_version} from Manager chat.`,
            expected_proposal_version: card.proposal_version,
            expected_content_sha256: card.content_sha256,
          }),
        },
      )
      if (res.status === 409) {
        let detailText = 'This preview is stale because the proposal or employee changed.'
        try {
          const body = (await res.json()) as { detail?: unknown }
          if (typeof body.detail === 'string') detailText = body.detail
        } catch {
          // keep fallback
        }
        setStaleWarning(`${detailText} Refreshed latest version below — review again before approving.`)
        await refreshFromServer()
        return
      }
      if (!res.ok) {
        let detailText = `Approval rejected (HTTP ${res.status}).`
        try {
          const body = (await res.json()) as { detail?: unknown }
          if (typeof body.detail === 'string') detailText = body.detail
        } catch {
          // keep fallback
        }
        setFeedback({ tone: 'danger', text: detailText })
        return
      }
      const body = (await res.json()) as { published_revision?: number }
      setStaleWarning(null)
      setCard((prev) => ({
        ...prev,
        status: 'APPROVED',
        current_published_revision: body.published_revision ?? prev.current_published_revision,
        live_employee_untouched: false,
      }))
      setFeedback({
        tone: 'success',
        text: `Approved & published ${card.source_department_id} revision v${body.published_revision ?? '?'}.`,
      })
      onProposalsChanged()
    } finally {
      setBusy(null)
    }
  }

  const handleCancel = async () => {
    setBusy('cancel')
    setFeedback(null)
    try {
      const res = await blockFetch(
        `/officer/operations/manager/onboarding/proposals/${card.proposal_id}/decision`,
        {
          method: 'POST',
          body: JSON.stringify({
            decision: 'reject',
            reason: `Cancelled preview v${card.proposal_version} from Manager chat.`,
            expected_proposal_version: card.proposal_version,
            expected_content_sha256: card.content_sha256,
          }),
        },
      )
      if (res.status === 409) {
        let detailText = 'This preview is stale because the proposal changed before cancellation.'
        try {
          const body = (await res.json()) as { detail?: unknown }
          if (typeof body.detail === 'string') detailText = body.detail
        } catch {
          // keep fallback
        }
        setStaleWarning(`${detailText} Refreshed latest version below — review again before cancelling or approving.`)
        await refreshFromServer()
        return
      }
      if (!res.ok) {
        let detailText = `Cancel failed (HTTP ${res.status}).`
        try {
          const body = (await res.json()) as { detail?: unknown }
          if (typeof body.detail === 'string') detailText = body.detail
        } catch {
          // keep fallback
        }
        setFeedback({ tone: 'danger', text: detailText })
        return
      }
      setStaleWarning(null)
      setCard((prev) => ({
        ...prev,
        status: 'REJECTED',
        is_latest: false,
        historical_only: true,
        live_employee_untouched: true,
      }))
      setFeedback({
        tone: 'info',
        text: 'Proposal cancelled. Live employee configuration remains unchanged.',
      })
      onProposalsChanged()
    } finally {
      setBusy(null)
    }
  }

  const isHistorical =
    Boolean(data.historical_only) ||
    data.is_latest === false ||
    Boolean(card.historical_only) ||
    card.is_latest === false
  const canAct = !isHistorical && (card.status === 'PENDING' || card.status === 'FAILED')

  return (
    <div
      data-testid="config-diff-card"
      className="rounded-lg border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-3 text-xs"
    >
      <div className="flex flex-wrap items-start justify-between gap-2 border-b border-[var(--ls-divider)] pb-2">
        <div>
          <div className="flex flex-wrap items-center gap-2">
            <span className="font-semibold text-[var(--ls-ink)]">
              {card.source_department_id} — {card.department_name}
            </span>
            <StatusBadge
              label={card.action === 'DIFF' ? 'DIFF proposal' : 'CREATE proposal'}
              tone="info"
            />
            <StatusBadge
              label={card.validation_valid ? 'Valid' : 'Validation errors'}
              tone={card.validation_valid ? 'success' : 'danger'}
            />
            {card.manual_edited && <StatusBadge label="Manual edit" tone="neutral" />}
          </div>
          <div className="mt-1 font-mono text-[10px] text-[var(--ls-muted)] tabular-nums">
            Live: {card.current_published_revision ? `v${card.current_published_revision}` : 'none'} · Proposed: v{card.proposal_version} · {card.content_sha256.slice(0, 12)} · {card.preserved_fields_count} unrelated field(s) preserved
          </div>
        </div>
        <StatusBadge
          label={
            isHistorical
              ? card.superseded_by_version
                ? `Historical (v${card.superseded_by_version} newer)`
                : card.status === 'PENDING'
                  ? 'Historical (read-only)'
                  : card.status
              : card.status
          }
          tone={
            isHistorical
              ? 'neutral'
              : card.status === 'APPROVED'
                ? 'success'
                : card.status === 'FAILED'
                  ? 'danger'
                  : card.status === 'REJECTED'
                    ? 'neutral'
                    : 'warning'
          }
        />
      </div>

      {staleWarning && (
        <div className="mt-2">
          <InlineNotice tone="warning" description={staleWarning} />
        </div>
      )}
      {feedback && (
        <div className="mt-2">
          <InlineNotice tone={feedback.tone} description={feedback.text} />
        </div>
      )}
      {card.validation_errors.length > 0 && (
        <div className="mt-2 rounded border border-[var(--ls-state-danger-border)] bg-[var(--ls-state-danger-bg)] px-2.5 py-1.5 text-[11px] text-[var(--ls-state-danger-fg)]">
          {card.validation_errors.join(' · ')}
        </div>
      )}

      {card.changes.length === 0 ? (
        <p className="mt-2 text-[11px] text-[var(--ls-muted)]">No field differences detected.</p>
      ) : (
        <div className="mt-2 space-y-2">
          <div className="overflow-x-auto">
            <table className="w-full text-left text-[11px]">
              <thead className="border-b border-[var(--ls-divider)] text-[var(--ls-muted)]">
                <tr>
                  <th className="py-1.5 pr-3 font-medium">Field</th>
                  <th className="py-1.5 pr-3 font-medium">Current</th>
                  <th className="py-1.5 font-medium">Proposed</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[var(--ls-divider)]">
                {card.changes
                  .filter((c) => !c.is_multiline)
                  .map((c) => (
                    <tr key={c.field}>
                      <td className="py-1.5 pr-3 font-mono text-[10px] text-[var(--ls-ink)]">{c.field}</td>
                      <td className="py-1.5 pr-3 text-[var(--ls-muted)]">{c.current}</td>
                      <td className="py-1.5 font-medium text-[var(--ls-ink)]">{c.proposed}</td>
                    </tr>
                  ))}
              </tbody>
            </table>
          </div>

          {card.changes
            .filter((c) => c.is_multiline)
            .map((c) => (
              <div key={c.field} className="rounded border border-[var(--ls-divider)]">
                <div className="border-b border-[var(--ls-divider)] bg-[var(--ls-surface-subtle)] px-2.5 py-1 font-mono text-[10px] text-[var(--ls-ink-secondary)]">
                  {c.field} (line diff)
                </div>
                <pre className="max-h-48 overflow-auto p-2 font-mono text-[10px] leading-relaxed">
                  {c.diff_lines.length > 0 ? (
                    c.diff_lines.map((ln, idx) => (
                      <div key={idx} className={`px-1 whitespace-pre-wrap ${diffLineClass(ln.kind)}`}>
                        {ln.text}
                      </div>
                    ))
                  ) : (
                    <div className="text-[var(--ls-muted)]">{c.proposed}</div>
                  )}
                </pre>
              </div>
            ))}
        </div>
      )}

      {canAct && (
        <div className="mt-3 flex flex-wrap items-center justify-between gap-2 border-t border-[var(--ls-divider)] pt-2">
          {!reviewAcknowledged ? (
            <label className="flex items-center gap-1.5 text-[11px] text-[var(--ls-ink-secondary)]">
              <input
                type="checkbox"
                checked={reviewAcknowledged}
                onChange={(e) => setReviewAcknowledged(e.target.checked)}
              />
              I reviewed refreshed v{card.proposal_version} ({card.content_sha256.slice(0, 8)})
            </label>
          ) : (
            <span className="text-[10px] text-[var(--ls-muted)]">
              Fenced to v{card.proposal_version} · {card.content_sha256.slice(0, 8)}
            </span>
          )}
          <div className="flex flex-wrap items-center gap-1.5">
            <Button
              variant="secondary"
              size="sm"
              disabled={busy !== null || !reviewAcknowledged}
              onClick={() => void handleCancel()}
            >
              Cancel
            </Button>
            <Button
              variant="secondary"
              size="sm"
              disabled={busy !== null}
              onClick={() => onOpenProposal(card.proposal_id)}
            >
              Edit
            </Button>
            <Button
              variant="primary"
              size="sm"
              disabled={busy !== null || !card.validation_valid || !reviewAcknowledged}
              onClick={() => void handleApprove()}
            >
              {busy === 'approve' ? 'Publishing...' : 'Approve & Publish'}
            </Button>
          </div>
        </div>
      )}
    </div>
  )
}

const EmployeeTableComponent: React.FC<{
  data: EmployeeTableData
} & BlockRendererProps> = ({ data, onOpenProposal, onInspectDepartment }) => (
  <div className="rounded-lg border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-3 text-xs">
    <div className="mb-2 flex items-center justify-between gap-2">
      <span className="font-semibold text-[var(--ls-ink)]">{data.title}</span>
      <span className="font-mono text-[10px] text-[var(--ls-muted)] tabular-nums">
        {data.total} dept{data.policy_version ? ` · ${data.policy_version}` : ''}
      </span>
    </div>
    <div className="max-h-64 overflow-auto">
      <table className="w-full text-left text-[11px]">
        <thead className="border-b border-[var(--ls-divider)] text-[var(--ls-muted)]">
          <tr>
            <th className="py-1.5 pr-2 font-medium">Dept</th>
            <th className="py-1.5 pr-2 font-medium">Live</th>
            <th className="py-1.5 pr-2 font-medium">Scope</th>
            <th className="py-1.5 text-right font-medium">Action</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-[var(--ls-divider)]">
          {data.rows.map((r) => (
            <tr key={r.department_id}>
              <td className="py-1.5 pr-2">
                <div className="font-medium text-[var(--ls-ink)]">{r.source_department_id}</div>
                <div className="text-[10px] text-[var(--ls-muted)]">{r.department_name}</div>
              </td>
              <td className="py-1.5 pr-2 font-mono text-[10px] text-[var(--ls-ink-secondary)]">
                {r.published_revision ? `active v${r.published_revision}` : r.live_status}
              </td>
              <td className="py-1.5 pr-2 tabular-nums text-[var(--ls-muted)]">
                {r.taluka_scope_count} talukas
              </td>
              <td className="py-1.5 text-right">
                {r.pending_proposal_id ? (
                  <Button
                    variant="secondary"
                    size="sm"
                    onClick={() => onOpenProposal(r.pending_proposal_id!)}
                  >
                    Review v{r.pending_proposal_version ?? 1}
                  </Button>
                ) : onInspectDepartment ? (
                  <Button
                    variant="secondary"
                    size="sm"
                    onClick={() => onInspectDepartment(r.department_id)}
                  >
                    Pin
                  </Button>
                ) : null}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  </div>
)

const GrievanceTableComponent: React.FC<{ data: GrievanceTableData }> = ({ data }) => (
  <div className="rounded-lg border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-3 text-xs">
    <div className="mb-2 flex items-center justify-between gap-2">
      <span className="font-semibold text-[var(--ls-ink)]">{data.title}</span>
      <span className="font-mono text-[10px] text-[var(--ls-muted)] tabular-nums">{data.total} total</span>
    </div>
    {data.rows.length === 0 ? (
      <p className="text-[11px] text-[var(--ls-muted)]">{data.empty_reason ?? 'No records returned.'}</p>
    ) : (
      <div className="max-h-56 overflow-auto">
        <table className="w-full text-left text-[11px]">
          <thead className="border-b border-[var(--ls-divider)] text-[var(--ls-muted)]">
            <tr>
              <th className="py-1.5 pr-2 font-medium">Reference</th>
              <th className="py-1.5 pr-2 font-medium">Status</th>
              <th className="py-1.5 font-medium">Summary</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-[var(--ls-divider)]">
            {data.rows.map((r, i) => (
              <tr key={`${r.reference}-${i}`}>
                <td className="py-1.5 pr-2 font-mono text-[10px] text-[var(--ls-ink)]">{r.reference}</td>
                <td className="py-1.5 pr-2">
                  <StatusBadge
                    label={r.status || r.severity || 'INFO'}
                    tone={
                      r.severity === 'CRITICAL' || r.severity === 'HIGH'
                        ? 'warning'
                        : 'neutral'
                    }
                  />
                </td>
                <td className="py-1.5 text-[var(--ls-ink-secondary)]">{r.summary}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    )}
  </div>
)

const KpiRowComponent: React.FC<{ data: KpiRowData }> = ({ data }) => (
  <div className="rounded-lg border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-3">
    <div className="mb-2 text-xs font-semibold text-[var(--ls-ink)]">{data.title}</div>
    <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
      {data.items.map((item) => (
        <div
          key={item.label}
          className="rounded border border-[var(--ls-divider)] bg-[var(--ls-surface-subtle)] px-2.5 py-2"
        >
          <div className="text-[10px] text-[var(--ls-muted)]">{item.label}</div>
          <div className="mt-0.5 text-sm font-semibold text-[var(--ls-ink)] tabular-nums">
            {item.value}
          </div>
          {item.detail && <div className="mt-0.5 text-[10px] text-[var(--ls-muted)]">{item.detail}</div>}
        </div>
      ))}
    </div>
  </div>
)

const BarChartComponent: React.FC<{ data: BarChartData }> = ({ data }) => {
  const maxVal = data.series.reduce((m, p) => Math.max(m, p.value), 0)
  return (
    <div className="rounded-lg border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-3">
      <div className="flex items-baseline justify-between gap-2">
        <span className="text-xs font-semibold text-[var(--ls-ink)]">{data.title}</span>
        {data.subtitle && <span className="text-[10px] text-[var(--ls-muted)]">{data.subtitle}</span>}
      </div>
      {data.series.length === 0 || maxVal <= 0 ? (
        <div className="mt-2 rounded border border-[var(--ls-divider)] bg-[var(--ls-surface-subtle)] px-3 py-4 text-center text-[11px] text-[var(--ls-muted)]">
          {data.empty_reason ?? 'No data returned for this query.'}
        </div>
      ) : (
        <div className="mt-3 space-y-2" role="img" aria-label={data.title}>
          {data.series.map((pt) => {
            const pct = Math.max(2, Math.round((pt.value / maxVal) * 100))
            return (
              <div key={pt.label} className="grid grid-cols-[minmax(90px,140px)_minmax(0,1fr)_52px] items-center gap-2 text-[11px]">
                <span className="truncate font-mono text-[10px] text-[var(--ls-ink-secondary)]">
                  {pt.label}
                </span>
                <svg viewBox="0 0 100 8" className="h-2 w-full overflow-visible" preserveAspectRatio="none">
                  <rect x="0" y="0" width="100" height="8" rx="2" fill="currentColor" className="text-[var(--ls-divider)]" />
                  <rect x="0" y="0" width={pct} height="8" rx="2" fill="currentColor" className="text-[var(--ls-ink)]" />
                </svg>
                <span className="text-right font-mono text-[10px] text-[var(--ls-ink)] tabular-nums">
                  {Number.isInteger(pt.value) ? pt.value : pt.value.toFixed(1)}
                  {data.unit ? ` ${data.unit}` : ''}
                </span>
              </div>
            )
          })}
        </div>
      )}
    </div>
  )
}

const PolicyComparisonComponent: React.FC<{ data: PolicyComparisonData }> = ({ data }) => {
  const isMasterCard = data.left_label === 'Master policy'
  const detectedLegacy =
    Boolean(data.historical_unverified) ||
    (isMasterCard &&
      data.rows.some(
        (r) => r.left_value === 'inherited' || (r.changed && r.left_value === r.right_value),
      ))
  const projectedRows = detectedLegacy
    ? data.rows.map((r) =>
        isMasterCard &&
        (r.left_value === 'inherited' || (r.changed && r.left_value === r.right_value))
          ? { ...r, left_value: 'unavailable (historical)' }
          : r,
      )
    : data.rows

  return (
    <div
      data-testid="policy-comparison-card"
      className="rounded-lg border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-3 text-xs"
    >
      <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
        <span className="font-semibold text-[var(--ls-ink)]">{data.title}</span>
        {detectedLegacy && <StatusBadge label="Historical / unverified" tone="warning" />}
      </div>
      {detectedLegacy && (
        <div className="mb-2">
          <InlineNotice
            tone="warning"
            description="Generated before master/effective separation was fixed. Original history is unchanged; missing master values are shown as unavailable."
          />
        </div>
      )}
      <div className="overflow-x-auto">
        <table className="w-full text-left text-[11px]">
          <thead className="border-b border-[var(--ls-divider)] text-[var(--ls-muted)]">
            <tr>
              <th className="py-1.5 pr-3 font-medium">Attribute</th>
              <th className="py-1.5 pr-3 font-medium">{data.left_label}</th>
              <th className="py-1.5 font-medium">{data.right_label}</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-[var(--ls-divider)]">
            {projectedRows.map((r) => (
              <tr key={r.attribute} className={r.changed ? 'bg-[var(--ls-surface-subtle)]' : undefined}>
                <td className="py-1.5 pr-3 font-medium text-[var(--ls-ink)]">{r.attribute}</td>
                <td className="py-1.5 pr-3 text-[var(--ls-muted)]">{r.left_value}</td>
                <td className={`py-1.5 ${r.changed ? 'font-medium text-[var(--ls-ink)]' : 'text-[var(--ls-ink-secondary)]'}`}>
                  {r.right_value}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {data.note && !detectedLegacy && <p className="mt-2 text-[11px] text-[var(--ls-muted)]">{data.note}</p>}
    </div>
  )
}

const ErrorReportComponent: React.FC<{ data: ErrorReportData }> = ({ data }) => (
  <div
    role="alert"
    className="rounded-lg border border-[var(--ls-state-danger-border)] bg-[var(--ls-state-danger-bg)] p-3 text-xs text-[var(--ls-state-danger-fg)]"
  >
    <div className="flex flex-wrap items-center justify-between gap-2">
      <span className="font-semibold">{data.title}</span>
      <code className="font-mono text-[10px]">{data.error_code}</code>
    </div>
    <p className="mt-1 text-[11px]">{data.detail}</p>
    {data.suggested_action && (
      <p className="mt-1 text-[10px] opacity-80">Next step: {data.suggested_action}</p>
    )}
  </div>
)

function workforceStateTone(
  state: WorkforceTableRow['workforce_state'],
): 'neutral' | 'success' | 'warning' | 'danger' | 'info' {
  switch (state) {
    case 'failed':
      return 'danger'
    case 'waiting':
    case 'stale_unknown':
    case 'unpublished':
      return 'warning'
    case 'active':
      return 'success'
    case 'paused':
      return 'info'
    default:
      return 'neutral'
  }
}

function workforceStateLabel(state: WorkforceTableRow['workforce_state']): string {
  switch (state) {
    case 'stale_unknown':
      return 'Stale / unknown'
    case 'unconfigured':
      return 'Unconfigured'
    case 'unpublished':
      return 'Unpublished'
    case 'paused':
      return 'Paused'
    case 'failed':
      return 'Failed'
    case 'active':
      return 'Active'
    case 'waiting':
      return 'Waiting'
    default:
      return 'Idle'
  }
}

const WorkforceTableComponent: React.FC<{
  data: WorkforceTableData
  onInspectDepartment?: (departmentId: string) => void
}> = ({ data, onInspectDepartment }) => {
  const hbTone =
    data.heartbeat_status === 'fresh'
      ? 'success'
      : data.heartbeat_status === 'stale'
        ? 'warning'
        : 'danger'

  return (
    <div
      data-testid="workforce-table"
      className="rounded-lg border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-3 text-xs"
    >
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--ls-divider)] pb-2">
        <div>
          <div className="font-medium text-[var(--ls-ink)]">{data.title}</div>
          <div className="mt-0.5 font-mono text-[10px] text-[var(--ls-muted)] tabular-nums">
            {data.total} department{data.total === 1 ? '' : 's'} · {data.active_leases} active lease{data.active_leases === 1 ? '' : 's'} · latest heartbeat: {data.latest_heartbeat_at ? data.latest_heartbeat_at.slice(0, 19).replace('T', ' ') + 'Z' : 'missing'}
          </div>
        </div>
        <StatusBadge label={`Heartbeat ${data.heartbeat_status}`} tone={hbTone} />
      </div>

      {data.heartbeat_status !== 'fresh' && (
        <div className="mt-2">
          <InlineNotice
            tone="warning"
            description="Worker heartbeat is not fresh. Queue execution cannot be assumed active from missing telemetry."
          />
        </div>
      )}

      {data.rows.length === 0 ? (
        <p className="mt-2 text-[11px] text-[var(--ls-muted)]">No department records returned.</p>
      ) : (
        <div className="mt-2 max-h-72 overflow-auto">
          <table className="w-full text-left text-[11px]">
            <thead className="border-b border-[var(--ls-divider)] text-[var(--ls-muted)]">
              <tr>
                <th className="py-1.5 pr-2 font-medium">Department</th>
                <th className="py-1.5 pr-2 font-medium">State</th>
                <th className="py-1.5 pr-2 text-right font-medium">Open cases</th>
                <th className="py-1.5 pr-2 text-right font-medium">Done jobs</th>
                <th className="py-1.5 pr-2 text-right font-medium">Waiting</th>
                <th className="py-1.5 pr-2 text-right font-medium">DLQ</th>
                <th className="py-1.5 font-medium">Errors</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-[var(--ls-divider)]">
              {data.rows.map((r) => (
                <tr key={r.department_id}>
                  <td className="py-1.5 pr-2">
                    <div className="flex items-center gap-1.5">
                      {onInspectDepartment ? (
                        <button
                          type="button"
                          onClick={() => onInspectDepartment(r.department_id)}
                          className="font-mono text-[10px] font-medium text-[var(--ls-ink)] hover:underline"
                        >
                          {r.source_department_id}
                        </button>
                      ) : (
                        <span className="font-mono text-[10px] font-medium text-[var(--ls-ink)]">
                          {r.source_department_id}
                        </span>
                      )}
                      {r.published_revision ? (
                        <span className="font-mono text-[10px] text-[var(--ls-muted)] tabular-nums">
                          v{r.published_revision}
                        </span>
                      ) : null}
                    </div>
                    <div className="text-[10px] text-[var(--ls-muted)]">{r.department_name}</div>
                  </td>
                  <td className="py-1.5 pr-2">
                    <StatusBadge
                      label={workforceStateLabel(r.workforce_state)}
                      tone={workforceStateTone(r.workforce_state)}
                    />
                  </td>
                  <td className="py-1.5 pr-2 text-right font-mono text-[10px] text-[var(--ls-ink)] tabular-nums">
                    {r.open_grievances}
                  </td>
                  <td className="py-1.5 pr-2 text-right font-mono text-[10px] tabular-nums">
                    <span className={r.completed_jobs_with_open_cases ? 'font-medium text-[var(--ls-state-warning-fg)]' : 'text-[var(--ls-ink-secondary)]'}>
                      {r.completed_jobs}
                    </span>
                    {r.completed_jobs_with_open_cases && (
                      <div className="text-[10px] text-[var(--ls-state-warning-fg)]">Not resolved</div>
                    )}
                  </td>
                  <td className="py-1.5 pr-2 text-right font-mono text-[10px] text-[var(--ls-ink-secondary)] tabular-nums">
                    {r.waiting_threads}
                  </td>
                  <td className="py-1.5 pr-2 text-right font-mono text-[10px] tabular-nums">
                    <span className={r.dead_letter_jobs > 0 ? 'font-medium text-[var(--ls-state-danger-fg)]' : 'text-[var(--ls-muted)]'}>
                      {r.dead_letter_jobs}
                    </span>
                  </td>
                  <td className="py-1.5 font-mono text-[10px] text-[var(--ls-muted)]">
                    {r.error_codes.length > 0 ? r.error_codes.slice(0, 2).join(', ') : '—'}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {data.note && <p className="mt-2 text-[11px] text-[var(--ls-muted)]">{data.note}</p>}
    </div>
  )
}

const CaseTimelineComponent: React.FC<{ data: CaseTimelineData }> = ({ data }) => {
  const [stepsOpen, setStepsOpen] = useState(false)
  const hbTone =
    data.heartbeat_status === 'fresh'
      ? 'success'
      : data.heartbeat_status === 'stale'
        ? 'warning'
        : 'danger'

  return (
    <div
      data-testid="case-timeline"
      className="rounded-lg border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-3 text-xs"
    >
      <div className="flex flex-wrap items-start justify-between gap-2 border-b border-[var(--ls-divider)] pb-2">
        <div>
          <div className="flex flex-wrap items-center gap-2">
            <span className="font-mono text-[12px] font-medium text-[var(--ls-ink)]">
              {data.tracking_ref}
            </span>
            <StatusBadge label={data.department_code} tone="neutral" />
            <StatusBadge label={data.case_status} tone="info" />
            <StatusBadge label={data.priority} tone={data.priority === 'HIGH' || data.priority === 'CRITICAL' ? 'warning' : 'neutral'} />
          </div>
          <div className="mt-1 font-mono text-[10px] text-[var(--ls-muted)] tabular-nums">
            Case v{data.case_version} · Thread: {data.thread_status ?? 'none'} · Epoch {data.epoch ?? '—'} · Cursor: {data.checkpoint_cursor ?? '—'} · Leases: {data.active_leases}
          </div>
        </div>
        <StatusBadge label={`Heartbeat ${data.heartbeat_status}`} tone={hbTone} />
      </div>

      <div className="mt-2 rounded border border-[var(--ls-divider)] bg-[var(--ls-surface-subtle)] p-2.5">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <span className="text-[11px] font-medium text-[var(--ls-ink)]">Current blocker</span>
          <code className="font-mono text-[10px] text-[var(--ls-ink-secondary)]">{data.blocker_code}</code>
        </div>
        <p className="mt-1 text-[11px] text-[var(--ls-ink-secondary)]">{data.blocker_detail}</p>
        <p className="mt-1.5 text-[11px] text-[var(--ls-ink)]">
          <span className="text-[var(--ls-muted)]">Next permitted action: </span>
          {data.next_permitted_action}
        </p>
      </div>

      {data.waits.length > 0 && (
        <div className="mt-2">
          <div className="mb-1 text-[11px] font-medium text-[var(--ls-ink)]">Durable waits</div>
          <div className="space-y-1">
            {data.waits.map((w, i) => (
              <div
                key={`${w.wait_kind}-${i}`}
                className="flex flex-wrap items-center justify-between gap-2 rounded border border-[var(--ls-divider)] px-2.5 py-1.5 font-mono text-[10px]"
              >
                <span className="text-[var(--ls-ink)]">
                  {w.wait_kind} · {w.resume_event_kind ?? 'event'}
                </span>
                <span className="text-[var(--ls-muted)] tabular-nums">
                  {w.status}{w.wake_at ? ` · wake ${w.wake_at.slice(0, 19).replace('T', ' ')}Z` : ''}
                </span>
              </div>
            ))}
          </div>
        </div>
      )}

      {data.tool_steps.length > 0 && (
        <div className="mt-2 rounded border border-[var(--ls-divider)] bg-[var(--ls-surface-subtle)]">
          <button
            type="button"
            onClick={() => setStepsOpen((v) => !v)}
            className="flex w-full items-center justify-between gap-2 px-2.5 py-1.5 text-left text-[11px]"
          >
            <span className="font-medium text-[var(--ls-ink-secondary)]">
              Tool steps ({data.tool_steps.length})
            </span>
            <span className="font-mono text-[10px] text-[var(--ls-muted)]">
              {stepsOpen ? 'Hide' : 'Show'}
            </span>
          </button>
          {stepsOpen && (
            <div className="divide-y divide-[var(--ls-divider)] border-t border-[var(--ls-divider)] px-2.5 py-1">
              {data.tool_steps.map((st, idx) => (
                <div key={`${st.tool_name}-${idx}`} className="flex flex-wrap items-center justify-between gap-2 py-1 font-mono text-[10px]">
                  <span className="text-[var(--ls-ink)]">{st.tool_name}</span>
                  <span className="text-[var(--ls-muted)] tabular-nums">
                    {st.status}
                    {st.duration_ms != null ? ` · ${st.duration_ms}ms` : ''}
                    {st.error_code ? ` · ${st.error_code}` : ''}
                  </span>
                </div>
              ))}
            </div>
          )}
        </div>
      )}

      {data.source_refs.length > 0 && (
        <div className="mt-2 font-mono text-[10px] text-[var(--ls-muted)]">
          Sources: {data.source_refs.join(', ')}
        </div>
      )}
    </div>
  )
}

const RecoveryProposalCardComponent: React.FC<{
  data: RecoveryProposalCardData
  onProposalsChanged: () => void
}> = ({ data, onProposalsChanged }) => {
  const [card, setCard] = useState<RecoveryProposalCardData>(data)
  const [busy, setBusy] = useState<'approve' | 'reject' | null>(null)
  const [feedback, setFeedback] = useState<{
    tone: 'success' | 'danger' | 'warning' | 'info'
    text: string
  } | null>(null)
  const [staleLocked, setStaleLocked] = useState(false)

  const decide = async (decision: 'approve' | 'reject') => {
    setBusy(decision)
    setFeedback(null)
    try {
      const res = await blockFetch(
        `/officer/operations/manager/recovery-proposals/${card.proposal_id}/decision`,
        {
          method: 'POST',
          body: JSON.stringify({
            decision,
            reason:
              decision === 'approve'
                ? `Approved ${card.operation} from Manager chat.`
                : `Cancelled ${card.operation} from Manager chat.`,
            expected_content_sha256: card.content_sha256,
          }),
        },
      )
      if (res.status === 409) {
        let detailText = 'Recovery proposal or target state changed. Refresh before retrying.'
        try {
          const body = (await res.json()) as { detail?: unknown }
          if (typeof body.detail === 'string') detailText = body.detail
        } catch {
          // keep fallback
        }
        setStaleLocked(true)
        setFeedback({ tone: 'warning', text: detailText })
        return
      }
      if (!res.ok) {
        let detailText = `Recovery action failed (HTTP ${res.status}).`
        try {
          const body = (await res.json()) as { detail?: unknown }
          if (typeof body.detail === 'string') detailText = body.detail
        } catch {
          // keep fallback
        }
        setFeedback({ tone: 'danger', text: detailText })
        return
      }
      const nextStatus = decision === 'approve' ? 'APPROVED' : 'REJECTED'
      setCard((prev) => ({
        ...prev,
        status: nextStatus,
        executed: decision === 'approve',
        worker_started: false,
      }))
      setFeedback({
        tone: decision === 'approve' ? 'success' : 'info',
        text:
          decision === 'approve'
            ? `Recovery ${card.operation} executed via audited service. Background worker remains stopped.`
            : 'Recovery proposal cancelled. Target job and case remain unchanged.',
      })
      onProposalsChanged()
    } finally {
      setBusy(null)
    }
  }

  const isTerminal =
    card.status === 'APPROVED' ||
    card.status === 'REJECTED' ||
    card.status === 'CLAIMING' ||
    card.status === 'UNKNOWN'
  const canApprove = !isTerminal && !staleLocked && card.permissible && card.status === 'PENDING'
  const canCancel =
    !isTerminal &&
    !staleLocked &&
    (card.status === 'PENDING' || card.status === 'BLOCKED' || card.status === 'FAILED')

  return (
    <div
      data-testid="recovery-proposal-card"
      className="rounded-lg border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-3 text-xs"
    >
      <div className="flex flex-wrap items-start justify-between gap-2 border-b border-[var(--ls-divider)] pb-2">
        <div>
          <div className="flex flex-wrap items-center gap-2">
            <span className="font-mono text-[12px] font-medium text-[var(--ls-ink)]">
              {card.operation}
            </span>
            <span className="text-[11px] text-[var(--ls-ink-secondary)]">{card.target_label}</span>
            {card.case_version != null && (
              <span className="font-mono text-[10px] text-[var(--ls-muted)] tabular-nums">
                case v{card.case_version}
              </span>
            )}
          </div>
          <div className="mt-1 font-mono text-[10px] text-[var(--ls-muted)] tabular-nums">
            Hash: {card.content_sha256.slice(0, 12)} · Worker start: no · Auto-executed: {card.executed ? 'yes' : 'no'}
          </div>
        </div>
        <StatusBadge
          label={card.status}
          tone={
            card.status === 'APPROVED'
              ? 'success'
              : card.status === 'BLOCKED' || card.status === 'FAILED' || card.status === 'UNKNOWN'
                ? 'danger'
                : card.status === 'REJECTED'
                  ? 'neutral'
                  : 'warning'
          }
        />
      </div>

      <p className="mt-2 text-[11px] text-[var(--ls-ink-secondary)]">{card.impact_summary}</p>
      <p className="mt-1 text-[11px] text-[var(--ls-muted)]">Reason: {card.reason}</p>

      {!card.permissible && card.blocked_reason && (
        <div className="mt-2">
          <InlineNotice
            tone="danger"
            description={`Blocked: ${card.blocked_reason}. Resolve this prerequisite before retrying.`}
          />
        </div>
      )}

      {feedback && (
        <div className="mt-2">
          <InlineNotice tone={feedback.tone} description={feedback.text} />
        </div>
      )}

      {!isTerminal && (
        <div className="mt-3 flex flex-wrap items-center justify-between gap-2 border-t border-[var(--ls-divider)] pt-2">
          <span className="font-mono text-[10px] text-[var(--ls-muted)]">
            Fenced to {card.content_sha256.slice(0, 8)}
          </span>
          <div className="flex items-center gap-1.5">
            <Button
              variant="secondary"
              size="sm"
              disabled={busy !== null || !canCancel}
              onClick={() => void decide('reject')}
            >
              Cancel
            </Button>
            <Button
              variant="primary"
              size="sm"
              disabled={busy !== null || !canApprove}
              onClick={() => void decide('approve')}
            >
              {busy === 'approve' ? 'Executing...' : 'Approve & Execute'}
            </Button>
          </div>
        </div>
      )}
    </div>
  )
}

const ToolSourcesComponent: React.FC<{ data: ToolSourcesData }> = ({ data }) => {
  const [open, setOpen] = useState(false)
  return (
    <div className="rounded border border-[var(--ls-divider)] bg-[var(--ls-surface-subtle)] text-[11px]">
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        className="flex w-full items-center justify-between gap-2 px-2.5 py-1.5 text-left"
      >
        <code className="font-mono text-[10px] text-[var(--ls-ink-secondary)]">
          source · {data.tool_name}
        </code>
        <span className="font-mono text-[10px] text-[var(--ls-muted)] tabular-nums">
          {data.outcome} · {data.duration_ms}ms {open ? '−' : '+'}
        </span>
      </button>
      {open && (
        <div className="border-t border-[var(--ls-divider)] px-2.5 py-1.5 font-mono text-[10px] text-[var(--ls-muted)]">
          {data.source_refs.length > 0 ? data.source_refs.join(', ') : 'No external source refs recorded.'}
        </div>
      )}
    </div>
  )
}

export const ManagerUiBlocks: React.FC<{
  blocks: Array<Record<string, unknown>>
} & BlockRendererProps> = ({ blocks, onOpenProposal, onProposalsChanged, onInspectDepartment }) => {
  if (!blocks || blocks.length === 0) return null
  return (
    <div className="space-y-2.5">
      {blocks.map((raw, idx) => {
        const type = typeof raw?.type === 'string' ? raw.type : ''
        switch (type) {
          case 'config_diff_card':
            return (
              <ConfigDiffCardComponent
                key={`block-${idx}-${String(raw.proposal_id ?? '')}`}
                data={raw as unknown as ConfigDiffCardData}
                onOpenProposal={onOpenProposal}
                onProposalsChanged={onProposalsChanged}
              />
            )
          case 'employee_table':
            return (
              <EmployeeTableComponent
                key={`block-${idx}`}
                data={raw as unknown as EmployeeTableData}
                onOpenProposal={onOpenProposal}
                onProposalsChanged={onProposalsChanged}
                onInspectDepartment={onInspectDepartment}
              />
            )
          case 'grievance_table':
            return <GrievanceTableComponent key={`block-${idx}`} data={raw as unknown as GrievanceTableData} />
          case 'kpi_row':
            return <KpiRowComponent key={`block-${idx}`} data={raw as unknown as KpiRowData} />
          case 'bar_chart':
            return <BarChartComponent key={`block-${idx}`} data={raw as unknown as BarChartData} />
          case 'policy_comparison':
            return <PolicyComparisonComponent key={`block-${idx}`} data={raw as unknown as PolicyComparisonData} />
          case 'error_report':
            return <ErrorReportComponent key={`block-${idx}`} data={raw as unknown as ErrorReportData} />
          case 'workforce_table':
            return (
              <WorkforceTableComponent
                key={`block-${idx}`}
                data={raw as unknown as WorkforceTableData}
                onInspectDepartment={onInspectDepartment}
              />
            )
          case 'case_timeline':
            return <CaseTimelineComponent key={`block-${idx}`} data={raw as unknown as CaseTimelineData} />
          case 'recovery_proposal_card':
            return (
              <RecoveryProposalCardComponent
                key={`block-${idx}-${String(raw.proposal_id ?? '')}`}
                data={raw as unknown as RecoveryProposalCardData}
                onProposalsChanged={onProposalsChanged}
              />
            )
          case 'tool_sources':
            return <ToolSourcesComponent key={`block-${idx}`} data={raw as unknown as ToolSourcesData} />
          default:
            return null
        }
      })}
    </div>
  )
}
