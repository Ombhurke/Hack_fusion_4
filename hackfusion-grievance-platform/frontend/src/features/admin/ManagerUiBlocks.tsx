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
  if (kind === 'added') return 'bg-emerald-50 text-emerald-900 dark:bg-emerald-950/40 dark:text-emerald-200'
  if (kind === 'removed') return 'bg-red-50 text-red-900 dark:bg-red-950/40 dark:text-red-200'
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
        proposal_version?: number
        content_sha256?: string
        status?: ConfigDiffCardData['status']
        previous_revision?: number | null
        base_draft_version?: number | null
        manual_edited?: boolean
        validation?: {
          valid?: boolean
          errors?: Array<{ message?: string }>
          warnings?: Array<{ message?: string }>
        }
        live_diff_fields?: string[]
        draft?: Record<string, unknown>
        current_employee_snapshot?: Record<string, unknown> | null
      }
      setCard((prev) => {
        const nextVer = Number(detail.proposal_version ?? prev.proposal_version)
        const nextSha = String(detail.content_sha256 ?? prev.content_sha256)
        const curSnap = (detail.current_employee_snapshot ?? {}) as Record<string, unknown>
        const nextDraft = (detail.draft ?? {}) as Record<string, unknown>
        const nextChanges = prev.changes.map((ch) => {
          if (ch.field.startsWith('operational_limits.')) {
            const k = ch.field.split('.')[1]
            const cLim = (curSnap.operational_limits ?? {}) as Record<string, unknown>
            const pLim = (nextDraft.operational_limits ?? {}) as Record<string, unknown>
            return {
              ...ch,
              current: cLim[k] !== undefined ? String(cLim[k]) : ch.current,
              proposed: pLim[k] !== undefined ? String(pLim[k]) : ch.proposed,
            }
          }
          if (ch.field in nextDraft) {
            return {
              ...ch,
              proposed: String(nextDraft[ch.field] ?? ch.proposed),
            }
          }
          return ch
        })
        return {
          ...prev,
          proposal_version: nextVer,
          content_sha256: nextSha,
          status: detail.status ?? prev.status,
          current_published_revision: detail.previous_revision ?? prev.current_published_revision,
          base_draft_version: detail.base_draft_version ?? prev.base_draft_version,
          manual_edited: Boolean(detail.manual_edited ?? prev.manual_edited),
          validation_valid: Boolean(detail.validation?.valid ?? prev.validation_valid),
          validation_errors: (detail.validation?.errors ?? []).map((e) => String(e.message ?? e)),
          validation_warnings: (detail.validation?.warnings ?? []).map((w) => String(w.message ?? w)),
          changes: nextChanges,
        }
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
            reason: 'Cancelled from Manager chat preview card.',
          }),
        },
      )
      if (!res.ok) {
        setFeedback({ tone: 'danger', text: `Cancel failed (HTTP ${res.status}).` })
        return
      }
      setCard((prev) => ({ ...prev, status: 'REJECTED', live_employee_untouched: true }))
      setFeedback({
        tone: 'info',
        text: 'Proposal cancelled. Live employee configuration remains unchanged.',
      })
      onProposalsChanged()
    } finally {
      setBusy(null)
    }
  }

  const canAct = card.status === 'PENDING' || card.status === 'FAILED'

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
          label={card.status}
          tone={
            card.status === 'APPROVED'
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
        <div className="mt-2 rounded border border-red-200 bg-red-50 px-2.5 py-1.5 text-[11px] text-red-900">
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
              disabled={busy !== null}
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

const PolicyComparisonComponent: React.FC<{ data: PolicyComparisonData }> = ({ data }) => (
  <div className="rounded-lg border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-3 text-xs">
    <div className="mb-2 font-semibold text-[var(--ls-ink)]">{data.title}</div>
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
          {data.rows.map((r) => (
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
    {data.note && <p className="mt-2 text-[11px] text-[var(--ls-muted)]">{data.note}</p>}
  </div>
)

const ErrorReportComponent: React.FC<{ data: ErrorReportData }> = ({ data }) => (
  <div
    role="alert"
    className="rounded-lg border border-red-200 bg-red-50/70 p-3 text-xs text-red-950 dark:border-red-900 dark:bg-red-950/30 dark:text-red-100"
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
          case 'tool_sources':
            return <ToolSourcesComponent key={`block-${idx}`} data={raw as unknown as ToolSourcesData} />
          default:
            return null
        }
      })}
    </div>
  )
}
