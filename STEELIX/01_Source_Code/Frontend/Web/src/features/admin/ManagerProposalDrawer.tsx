import React, { useEffect, useMemo, useState } from 'react'
import { Button, InlineNotice, StatusBadge } from '../../components/ui'
import { fetchAdminAiCatalog } from '../department-ai/api'
import { PromptPreview } from '../department-ai/components/PromptPreview'
import { ToolSelectionCard } from '../department-ai/components/ToolSelectionCard'
import { ValidationBanner } from '../department-ai/components/ValidationBanner'
import type {
  AdminAiCatalogResponse,
  DepartmentEmployeeDraftInput,
  DraftValidationPreviewResponse,
  ModelProviderId,
  ToolGrantInput,
  ValidationIssue,
} from '../department-ai/types'
import { featureAuthFetch } from '../sharedAuthFetch'

export interface CategoryRichDetail {
  category_id: string
  category_name: string
  subcategory: string
  sla_days: number
  sensitive: boolean
  identity_hiding: boolean
  auto_resolution_allowed: boolean
  default_priority: string
  policy_note: string
  required_fields: string[]
  evidence_mode: string
  escalation_supervisor_hours: number | null
  escalation_senior_hours: number | null
}

export interface LocalOverrideCategoryDetail extends CategoryRichDetail {
  ownership?: 'local_override'
  master_sla_days?: number | null
  override_sla_days?: number[]
  override_talukas?: string[]
  review_required_talukas?: string[]
  effective_requires_human_review?: boolean
  master_manual_review_only?: boolean
  taluka_rules?: Array<{ taluka_name: string; sla_days: number; require_review: boolean }>
}

export interface LocalRuleDetail {
  category_id: string
  taluka_name: string
  sla_days: number
  require_review: boolean
}

export interface OnboardingProposalDetail {
  proposal_id: string
  proposal_version: number
  content_sha256: string
  action: 'CREATE' | 'DIFF'
  status: 'PENDING' | 'PUBLISHING' | 'APPROVED' | 'REJECTED' | 'FAILED'
  department_id: string
  source_department_id: string
  department_name: string
  service_scope: string
  policy_version: string
  policy_snapshot_id: string
  active_policy_version: string
  active_policy_snapshot_id: string
  stale_policy: boolean
  stale_employee_version: boolean
  base_draft_version: number | null
  previous_revision: number | null
  published_revision?: number | null
  diff_fields: string[]
  live_diff_fields: string[]
  base_category_ids: string[]
  category_details: CategoryRichDetail[]
  local_rule_override_count: number
  local_rules_detail: LocalRuleDetail[]
  local_override_category_details?: LocalOverrideCategoryDetail[]
  sensitive_categories: string[]
  identity_hiding_categories: string[]
  taluka_scope_count: number
  authorized_talukas?: Array<{ id: string; name: string; jurisdiction_code: string }>
  knowledge_memory: {
    knowledge_status: 'configured' | 'unconfigured'
    knowledge_sources: string[]
    memory_total: number
    memory_approved: number
    memory_pending: number
  }
  communication_bindings: {
    gmail_mailbox_status: string
    gmail_mailbox_email: string | null
    field_contacts_status: 'configured' | 'unconfigured'
    field_contacts_count: number
    whatsapp_channel_status: string
    template_status: 'bound' | 'unconfigured'
  }
  proposed_rationale: string
  generation_method: string
  generation_error_code: string | null
  current_employee_snapshot: Record<string, unknown> | null
  validation: DraftValidationPreviewResponse | null
  draft: DepartmentEmployeeDraftInput
  edit_history?: Array<{
    proposal_version: number
    edited_at: string
    edited_by?: string
    note?: string
    content_sha256: string
  }>
}

type DrawerTab = 'overview' | 'tools' | 'scope' | 'diff' | 'preview'

interface ManagerProposalDrawerProps {
  proposalId: string | null
  onClose: () => void
  onChanged: (message: string, tone: 'success' | 'info' | 'warning' | 'danger') => void
}

async function drawerFetch<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers)
  if (init.body && !headers.has('Content-Type')) {
    headers.set('Content-Type', 'application/json')
  }
  const res = await featureAuthFetch(path, { ...init, headers })
  if (!res.ok) {
    let msg = `Request failed (HTTP ${res.status}).`
    let issues: ValidationIssue[] = []
    try {
      const body = (await res.json()) as {
        detail?: string | { message?: string; errors?: ValidationIssue[] }
      }
      if (typeof body.detail === 'string') msg = body.detail
      else if (body.detail && typeof body.detail === 'object') {
        msg = body.detail.message || msg
        issues = Array.isArray(body.detail.errors) ? body.detail.errors : []
      }
    } catch {
      // keep fallback
    }
    const err = new Error(msg) as Error & { issues?: ValidationIssue[] }
    err.issues = issues
    throw err
  }
  return (await res.json()) as T
}

function bindingTone(status: string): 'success' | 'warning' | 'neutral' {
  if (status === 'configured' || status === 'connected' || status === 'enabled' || status === 'bound') {
    return 'success'
  }
  if (status.includes('unconfigured') || status.includes('disabled')) return 'warning'
  return 'neutral'
}

function bindingLabel(status: string): string {
  if (status === 'unconfigured_or_disabled') return 'Unconfigured / Disabled'
  if (status === 'unconfigured') return 'Unconfigured'
  if (status === 'configured') return 'Configured'
  if (status === 'bound') return 'Bound'
  if (status === 'enabled') return 'Enabled'
  return status
}

export const ManagerProposalDrawer: React.FC<ManagerProposalDrawerProps> = ({
  proposalId,
  onClose,
  onChanged,
}) => {
  const [detail, setDetail] = useState<OnboardingProposalDetail | null>(null)
  const [catalog, setCatalog] = useState<AdminAiCatalogResponse | null>(null)
  const [editedDraft, setEditedDraft] = useState<DepartmentEmployeeDraftInput | null>(null)
  const [editNote, setEditNote] = useState('')
  const [decisionNote, setDecisionNote] = useState('Reviewed stored configuration, tools, and policy scope.')
  const [reviewedConfirmed, setReviewedConfirmed] = useState(false)
  const [activeTab, setActiveTab] = useState<DrawerTab>('overview')
  const [loading, setLoading] = useState(false)
  const [busy, setBusy] = useState<'save' | 'approve' | 'reject' | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [issues, setIssues] = useState<ValidationIssue[]>([])

  useEffect(() => {
    if (!proposalId) {
      setDetail(null)
      setEditedDraft(null)
      return
    }
    let cancelled = false
    setLoading(true)
    setError(null)
    setIssues([])
    setReviewedConfirmed(false)
    setActiveTab('overview')
    Promise.all([
      drawerFetch<OnboardingProposalDetail>(`/officer/operations/manager/onboarding/proposals/${proposalId}`),
      fetchAdminAiCatalog(),
    ])
      .then(([propDetail, aiCatalog]) => {
        if (cancelled) return
        setDetail(propDetail)
        setEditedDraft(structuredClone(propDetail.draft))
        setCatalog(aiCatalog)
      })
      .catch((err) => {
        if (cancelled) return
        setError(err instanceof Error ? err.message : 'Unable to load proposal details.')
      })
      .finally(() => {
        if (!cancelled) setLoading(false)
      })
    return () => {
      cancelled = true
    }
  }, [proposalId])

  const isDirty = useMemo(() => {
    if (!detail || !editedDraft) return false
    return JSON.stringify(editedDraft) !== JSON.stringify(detail.draft)
  }, [detail, editedDraft])

  useEffect(() => {
    if (isDirty) setReviewedConfirmed(false)
  }, [isDirty])

  if (!proposalId) return null

  const editable = Boolean(detail && (detail.status === 'PENDING' || detail.status === 'FAILED'))
  const selectedProviderMeta = catalog?.providers.find(
    (p) => p.provider_id === editedDraft?.model_provider,
  )
  const currentSnap = detail?.current_employee_snapshot ?? null

  const handleSaveEdits = async () => {
    if (!detail || !editedDraft) return
    setBusy('save')
    setError(null)
    setIssues([])
    try {
      const updated = await drawerFetch<OnboardingProposalDetail>(
        `/officer/operations/manager/onboarding/proposals/${detail.proposal_id}`,
        {
          method: 'PATCH',
          body: JSON.stringify({
            expected_proposal_version: detail.proposal_version,
            edit_note: editNote.trim() || 'Admin edited proposal configuration in Manager drawer.',
            draft: editedDraft,
          }),
        },
      )
      setDetail(updated)
      setEditedDraft(structuredClone(updated.draft))
      setEditNote('')
      setReviewedConfirmed(false)
      onChanged(
        `${updated.source_department_id}: saved validated edits as proposal v${updated.proposal_version}. Review and confirm before approving.`,
        'info',
      )
    } catch (err) {
      const typed = err as Error & { issues?: ValidationIssue[] }
      setError(typed.message || 'Could not save proposal edits.')
      setIssues(typed.issues ?? [])
    } finally {
      setBusy(null)
    }
  }

  const handleApprove = async () => {
    if (!detail) return
    setBusy('approve')
    setError(null)
    setIssues([])
    try {
      const res = await drawerFetch<{ published_revision?: number }>(
        `/officer/operations/manager/onboarding/proposals/${detail.proposal_id}/decision`,
        {
          method: 'POST',
          body: JSON.stringify({
            decision: 'approve',
            reason: decisionNote.trim() || 'Approved after reviewing full proposal in Manager drawer.',
            expected_proposal_version: detail.proposal_version,
            expected_content_sha256: detail.content_sha256,
          }),
        },
      )
      onChanged(
        `${detail.source_department_id}: approved proposal v${detail.proposal_version} and published employee revision v${res.published_revision ?? '?'}.`,
        'success',
      )
      onClose()
    } catch (err) {
      const typed = err as Error & { issues?: ValidationIssue[] }
      setError(typed.message || 'Approval failed.')
      setIssues(typed.issues ?? [])
    } finally {
      setBusy(null)
    }
  }

  const handleReject = async () => {
    if (!detail) return
    setBusy('reject')
    setError(null)
    try {
      await drawerFetch(`/officer/operations/manager/onboarding/proposals/${detail.proposal_id}/decision`, {
        method: 'POST',
        body: JSON.stringify({
          decision: 'reject',
          reason: decisionNote.trim() || 'Rejected after review in Manager drawer.',
          expected_proposal_version: detail.proposal_version,
          expected_content_sha256: detail.content_sha256,
        }),
      })
      onChanged(`${detail.source_department_id}: proposal rejected. Live configuration unchanged.`, 'info')
      onClose()
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Rejection failed.')
    } finally {
      setBusy(null)
    }
  }

  const toggleCapability = (capId: string) => {
    if (!editedDraft || !editable) return
    const exists = editedDraft.enabled_capabilities.includes(capId)
    setEditedDraft({
      ...editedDraft,
      enabled_capabilities: exists
        ? editedDraft.enabled_capabilities.filter((c) => c !== capId)
        : [...editedDraft.enabled_capabilities, capId],
    })
  }

  const handleToolsChange = (nextGrants: ToolGrantInput[]) => {
    if (!editedDraft || !editable) return
    setEditedDraft({ ...editedDraft, tool_grants: nextGrants })
  }

  return (
    <div
      className="fixed inset-0 z-50 flex justify-end bg-black/40"
      role="dialog"
      aria-modal="true"
      aria-label="Review and edit AI employee proposal"
    >
      <div className="flex h-full w-full max-w-4xl flex-col border-l border-[var(--ls-divider)] bg-[var(--ls-surface)] shadow-[var(--ls-shadow-popover)]">
        {/* Header */}
        <header className="flex flex-wrap items-start justify-between gap-3 border-b border-[var(--ls-divider)] px-5 py-4">
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-2">
              <h2 className="text-base font-semibold text-[var(--ls-ink)]">
                {detail
                  ? `${detail.source_department_id} — ${detail.department_name}`
                  : 'Loading proposal…'}
              </h2>
              {detail && (
                <>
                  <StatusBadge label={detail.action} tone={detail.action === 'DIFF' ? 'info' : 'neutral'} />
                  <StatusBadge
                    label={
                      detail.status === 'APPROVED' && detail.published_revision
                        ? `PUBLISHED v${detail.published_revision}`
                        : detail.status
                    }
                    tone={
                      detail.status === 'APPROVED'
                        ? 'success'
                        : detail.status === 'FAILED'
                          ? 'danger'
                          : detail.status === 'REJECTED'
                            ? 'neutral'
                            : 'warning'
                    }
                  />
                  <code className="rounded bg-[var(--ls-surface-subtle)] px-1.5 py-0.5 font-mono text-[11px] text-[var(--ls-ink-secondary)]">
                    Proposal v{detail.proposal_version}
                  </code>
                </>
              )}
            </div>
            {detail && (
              <p className="mt-1 font-mono text-[11px] text-[var(--ls-muted)]">
                Policy {detail.policy_version} · SHA {detail.content_sha256.slice(0, 16)} · Provenance:{' '}
                {detail.generation_method}
              </p>
            )}
          </div>
          <Button variant="secondary" size="sm" onClick={onClose}>
            Close
          </Button>
        </header>

        {/* Tabs */}
        <nav className="flex flex-wrap gap-1 border-b border-[var(--ls-divider)] bg-[var(--ls-surface-subtle)] px-5 py-2">
          {(
            [
              ['overview', 'Configuration'],
              ['tools', `Tools (${editedDraft?.tool_grants.length ?? 0})`],
              ['scope', 'Policy & Bindings'],
              ['diff', detail?.action === 'DIFF' ? `DIFF (${detail.live_diff_fields.length})` : 'CREATE vs Live'],
              ['preview', 'Effective Prompt'],
            ] as Array<[DrawerTab, string]>
          ).map(([id, label]) => (
            <button
              key={id}
              type="button"
              onClick={() => setActiveTab(id)}
              className={`rounded-[var(--ls-radius-control)] px-3 py-1.5 text-xs font-medium transition-colors ${
                activeTab === id
                  ? 'bg-[var(--ls-brand)] text-[var(--ls-on-brand)]'
                  : 'text-[var(--ls-ink-secondary)] hover:bg-[var(--ls-hover)]'
              }`}
            >
              {label}
            </button>
          ))}
        </nav>

        {/* Body */}
        <div className="flex-1 space-y-4 overflow-y-auto px-5 py-4">
          {loading && <p className="text-xs text-[var(--ls-muted)]">Loading stored proposal and AI Studio catalog…</p>}

          <ValidationBanner
            errorMessage={error}
            issues={issues}
            warnings={detail?.validation?.warnings ?? []}
          />

          {detail?.stale_policy && (
            <InlineNotice
              tone="danger"
              description={`Stale policy snapshot: proposal uses ${detail.policy_version}, active DB is ${detail.active_policy_version}. Regenerate proposals before approving.`}
            />
          )}
          {detail?.stale_employee_version && (
            <InlineNotice
              tone="danger"
              description="Employee version changed since this proposal was generated. Approval is blocked to prevent silent overwrite."
            />
          )}
          {isDirty && (
            <InlineNotice
              tone="warning"
              description="Unsaved edits present. Click Save & Validate Edits before approving so the reviewed version matches what gets published."
            />
          )}

          {detail && editedDraft && activeTab === 'overview' && (
            <div className="space-y-4">
              <div className="rounded border border-[var(--ls-divider)] bg-[var(--ls-surface-subtle)] p-3 text-xs">
                <div className="font-semibold text-[var(--ls-ink)]">Proposed Rationale</div>
                <p className="mt-1 text-[var(--ls-ink-secondary)]">
                  {detail.proposed_rationale || 'No rationale recorded.'}
                </p>
              </div>

              <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                <label className="block text-xs">
                  <span className="font-medium text-[var(--ls-ink)]">Employee Name</span>
                  <input
                    type="text"
                    disabled={!editable}
                    value={editedDraft.employee_name}
                    onChange={(e) => setEditedDraft({ ...editedDraft, employee_name: e.target.value })}
                    className="mt-1 w-full rounded border border-[var(--ls-border)] bg-[var(--ls-surface)] px-2.5 py-1.5 text-xs text-[var(--ls-ink)] disabled:bg-[var(--ls-surface-subtle)]"
                  />
                </label>
                <div className="grid grid-cols-3 gap-2 text-xs">
                  <label className="block">
                    <span className="font-medium text-[var(--ls-ink)]">Provider</span>
                    <select
                      disabled={!editable}
                      value={editedDraft.model_provider}
                      onChange={(e) => {
                        const nextProvider = e.target.value as ModelProviderId
                        const firstModel =
                          catalog?.providers.find((p) => p.provider_id === nextProvider)?.supported_models[0] ??
                          editedDraft.model_name
                        setEditedDraft({ ...editedDraft, model_provider: nextProvider, model_name: firstModel })
                      }}
                      className="mt-1 w-full rounded border border-[var(--ls-border)] bg-[var(--ls-surface)] px-2 py-1.5 text-xs"
                    >
                      {(catalog?.providers ?? []).map((p) => (
                        <option key={p.provider_id} value={p.provider_id}>
                          {p.display_name}
                        </option>
                      ))}
                    </select>
                  </label>
                  <label className="block">
                    <span className="font-medium text-[var(--ls-ink)]">Model</span>
                    <input
                      type="text"
                      disabled={!editable}
                      list="manager-drawer-models"
                      value={editedDraft.model_name}
                      onChange={(e) => setEditedDraft({ ...editedDraft, model_name: e.target.value })}
                      className="mt-1 w-full rounded border border-[var(--ls-border)] bg-[var(--ls-surface)] px-2 py-1.5 font-mono text-xs"
                    />
                    <datalist id="manager-drawer-models">
                      {(selectedProviderMeta?.supported_models ?? []).map((m) => (
                        <option key={m} value={m} />
                      ))}
                    </datalist>
                  </label>
                  <label className="block">
                    <span className="font-medium text-[var(--ls-ink)]">Temp</span>
                    <input
                      type="number"
                      step="0.05"
                      min="0"
                      max="1"
                      disabled={!editable}
                      value={editedDraft.temperature}
                      onChange={(e) =>
                        setEditedDraft({ ...editedDraft, temperature: Number(e.target.value) })
                      }
                      className="mt-1 w-full rounded border border-[var(--ls-border)] bg-[var(--ls-surface)] px-2 py-1.5 font-mono text-xs"
                    />
                  </label>
                </div>
              </div>

              <label className="block text-xs">
                <span className="font-medium text-[var(--ls-ink)]">Purpose</span>
                <textarea
                  rows={2}
                  disabled={!editable}
                  value={editedDraft.purpose}
                  onChange={(e) => setEditedDraft({ ...editedDraft, purpose: e.target.value })}
                  className="mt-1 w-full rounded border border-[var(--ls-border)] bg-[var(--ls-surface)] p-2.5 text-xs text-[var(--ls-ink)] disabled:bg-[var(--ls-surface-subtle)]"
                />
              </label>

              <label className="block text-xs">
                <span className="font-medium text-[var(--ls-ink)]">Full System Instructions</span>
                <textarea
                  rows={14}
                  disabled={!editable}
                  value={editedDraft.instructions}
                  onChange={(e) => setEditedDraft({ ...editedDraft, instructions: e.target.value })}
                  className="mt-1 w-full rounded border border-[var(--ls-border)] bg-[var(--ls-surface)] p-2.5 font-mono text-[11px] leading-relaxed text-[var(--ls-ink)] disabled:bg-[var(--ls-surface-subtle)]"
                />
              </label>

              {/* Capabilities */}
              <div>
                <div className="mb-2 text-xs font-semibold text-[var(--ls-ink)]">
                  Specialized Agent Capabilities
                </div>
                <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                  {(catalog?.capabilities ?? []).map((cap) => {
                    const checked = editedDraft.enabled_capabilities.includes(cap.capability_id)
                    return (
                      <label
                        key={cap.capability_id}
                        className="flex cursor-pointer items-start gap-2 rounded border border-[var(--ls-divider)] p-2 text-xs hover:bg-[var(--ls-surface-subtle)]"
                      >
                        <input
                          type="checkbox"
                          disabled={!editable}
                          checked={checked}
                          onChange={() => toggleCapability(cap.capability_id)}
                          className="mt-0.5"
                        />
                        <span>
                          <span className="font-medium text-[var(--ls-ink)]">{cap.label}</span>
                          <span className="block text-[11px] text-[var(--ls-muted)]">{cap.description}</span>
                        </span>
                      </label>
                    )
                  })}
                </div>
              </div>

              {/* Budgets & Limits */}
              <div>
                <div className="mb-2 text-xs font-semibold text-[var(--ls-ink)]">
                  Operational Limits & Budgets
                </div>
                <div className="grid grid-cols-2 gap-2 text-xs sm:grid-cols-5">
                  {(
                    [
                      ['max_steps_per_run', 'Max steps', 1, 25],
                      ['max_tool_calls_per_run', 'Max tool calls', 1, 50],
                      ['max_daily_runs', 'Daily runs', 1, 5000],
                      ['max_tokens_per_run', 'Max tokens', 512, 64000],
                      ['timeout_seconds', 'Timeout (s)', 5, 300],
                    ] as const
                  ).map(([key, label, min, max]) => (
                    <label key={key} className="block">
                      <span className="text-[11px] text-[var(--ls-muted)]">{label}</span>
                      <input
                        type="number"
                        min={min}
                        max={max}
                        disabled={!editable}
                        value={editedDraft.operational_limits[key]}
                        onChange={(e) =>
                          setEditedDraft({
                            ...editedDraft,
                            operational_limits: {
                              ...editedDraft.operational_limits,
                              [key]: Number(e.target.value),
                            },
                          })
                        }
                        className="mt-1 w-full rounded border border-[var(--ls-border)] bg-[var(--ls-surface)] px-2 py-1 font-mono text-xs"
                      />
                    </label>
                  ))}
                </div>
              </div>

              {/* Safety Locks */}
              <div className="rounded border border-[var(--ls-divider)] bg-[var(--ls-surface-subtle)] p-3 text-xs">
                <div className="font-semibold text-[var(--ls-ink)]">Escalation & Locked Safety Rules</div>
                <div className="mt-2 grid grid-cols-1 gap-2 sm:grid-cols-2">
                  <div>Approval mode: <code className="font-mono">{editedDraft.escalation_policy.approval_mode}</code></div>
                  <div>Escalation role: <code className="font-mono">{editedDraft.escalation_policy.escalation_role}</code></div>
                  <div>Auto-close sensitive: <strong>{editedDraft.escalation_policy.allow_auto_close_sensitive ? 'YES' : 'Blocked (locked)'}</strong></div>
                  <div>Auto-reject grievances: <strong>{editedDraft.escalation_policy.allow_auto_reject ? 'YES' : 'Blocked (locked)'}</strong></div>
                  <div>Bypass sensitive review: <strong>{editedDraft.escalation_policy.bypass_human_review_on_sensitive ? 'YES' : 'Blocked (locked)'}</strong></div>
                  <div>Gated tools: <code className="font-mono text-[11px]">{editedDraft.escalation_policy.require_human_approval_for.join(', ') || 'none'}</code></div>
                </div>
              </div>
            </div>
          )}

          {detail && editedDraft && catalog && activeTab === 'tools' && (
            <ToolSelectionCard
              tools={catalog.tools}
              grants={editedDraft.tool_grants}
              approvalTools={editedDraft.escalation_policy.require_human_approval_for}
              onChange={handleToolsChange}
            />
          )}

          {detail && activeTab === 'scope' && (
            <div className="space-y-4 text-xs">
              <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                <section className="rounded border border-[var(--ls-divider)] p-3">
                  <h3 className="font-semibold text-[var(--ls-ink)]">Knowledge & Memory Readiness</h3>
                  <div className="mt-2 space-y-2">
                    <div className="flex items-center justify-between gap-2">
                      <span className="text-[var(--ls-muted)]">Knowledge Sources</span>
                      <StatusBadge
                        label={bindingLabel(detail.knowledge_memory.knowledge_status)}
                        tone={bindingTone(detail.knowledge_memory.knowledge_status)}
                      />
                    </div>
                    {detail.knowledge_memory.knowledge_sources.length > 0 ? (
                      <ul className="list-disc pl-4 text-[11px] text-[var(--ls-ink-secondary)]">
                        {detail.knowledge_memory.knowledge_sources.map((s) => (
                          <li key={s}>{s}</li>
                        ))}
                      </ul>
                    ) : (
                      <p className="text-[11px] text-[var(--ls-muted)]">0 active documents in app.department_knowledge_sources.</p>
                    )}
                    <div className="border-t border-[var(--ls-divider)] pt-2">
                      Department memory: <strong>{detail.knowledge_memory.memory_total}</strong> total ·{' '}
                      {detail.knowledge_memory.memory_approved} approved ·{' '}
                      {detail.knowledge_memory.memory_pending} pending review
                    </div>
                  </div>
                </section>

                <section className="rounded border border-[var(--ls-divider)] p-3">
                  <h3 className="font-semibold text-[var(--ls-ink)]">Communication & Template Bindings</h3>
                  <div className="mt-2 space-y-2">
                    <div className="flex items-center justify-between gap-2">
                      <span className="text-[var(--ls-muted)]">Gmail Mailbox</span>
                      <StatusBadge
                        label={bindingLabel(detail.communication_bindings.gmail_mailbox_status)}
                        tone={bindingTone(detail.communication_bindings.gmail_mailbox_status)}
                      />
                    </div>
                    <div className="flex items-center justify-between gap-2">
                      <span className="text-[var(--ls-muted)]">Field Contacts ({detail.communication_bindings.field_contacts_count})</span>
                      <StatusBadge
                        label={bindingLabel(detail.communication_bindings.field_contacts_status)}
                        tone={bindingTone(detail.communication_bindings.field_contacts_status)}
                      />
                    </div>
                    <div className="flex items-center justify-between gap-2">
                      <span className="text-[var(--ls-muted)]">WhatsApp Channel</span>
                      <StatusBadge
                        label={bindingLabel(detail.communication_bindings.whatsapp_channel_status)}
                        tone={bindingTone(detail.communication_bindings.whatsapp_channel_status)}
                      />
                    </div>
                    <div className="flex items-center justify-between gap-2">
                      <span className="text-[var(--ls-muted)]">Agent Template</span>
                      <StatusBadge
                        label={bindingLabel(detail.communication_bindings.template_status)}
                        tone={bindingTone(detail.communication_bindings.template_status)}
                      />
                    </div>
                  </div>
                </section>
              </div>

              <section className="rounded border border-[var(--ls-divider)] p-3">
                <h3 className="font-semibold text-[var(--ls-ink)]">
                  Department Policy Scope ({detail.category_details.length} base categories · {detail.taluka_scope_count} authorized talukas)
                </h3>
                <p className="mt-1 text-[11px] text-[var(--ls-muted)]">{detail.service_scope || 'No service scope text recorded.'}</p>
                {detail.authorized_talukas && detail.authorized_talukas.length > 0 && (
                  <div className="mt-2 flex flex-wrap gap-1">
                    {detail.authorized_talukas.map((t) => (
                      <span
                        key={t.id}
                        className="rounded border border-[var(--ls-divider)] bg-[var(--ls-surface-subtle)] px-1.5 py-0.5 text-[10px] text-[var(--ls-ink-secondary)]"
                      >
                        {t.name}
                      </span>
                    ))}
                  </div>
                )}
                <div className="mt-2 space-y-2">
                  {detail.category_details.map((cd) => (
                    <div key={cd.category_id} className="rounded border border-[var(--ls-divider)] bg-[var(--ls-surface-subtle)] p-2.5">
                      <div className="flex flex-wrap items-center gap-2">
                        <code className="font-mono font-semibold text-[var(--ls-ink)]">{cd.category_id}</code>
                        <span className="font-medium text-[var(--ls-ink)]">{cd.category_name}{cd.subcategory ? ` — ${cd.subcategory}` : ''}</span>
                        <StatusBadge label={`SLA ${cd.sla_days}d`} tone="neutral" />
                        <StatusBadge label={`Evidence: ${cd.evidence_mode}`} tone="info" />
                        {!cd.auto_resolution_allowed && <StatusBadge label="Manual Review Only" tone="warning" />}
                        {cd.sensitive && <StatusBadge label="Sensitive" tone="warning" />}
                        {cd.identity_hiding && <StatusBadge label="Identity Hiding" tone="warning" />}
                      </div>
                      <div className="mt-1 text-[11px] text-[var(--ls-muted)]">
                        Priority: {cd.default_priority} · Required fields: {cd.required_fields.join(', ') || 'none'} · Post-trigger escalation: supervisor {cd.escalation_supervisor_hours ?? 24}h / senior {cd.escalation_senior_hours ?? 12}h (after dispute or missed deadline)
                      </div>
                      {cd.policy_note && <div className="mt-0.5 text-[11px] text-[var(--ls-ink-secondary)]">Policy note: {cd.policy_note}</div>}
                    </div>
                  ))}
                </div>
              </section>

              <section className="rounded border border-[var(--ls-divider)] p-3">
                <h3 className="font-semibold text-[var(--ls-ink)]">
                  Local Taluka Override Rules ({detail.local_rules_detail.length})
                </h3>
                <p className="mt-1 text-[11px] text-[var(--ls-muted)]">
                  Overrides replace only department and SLA days (and may add review). All master conditions are inherited.
                </p>
                {detail.local_override_category_details && detail.local_override_category_details.length > 0 ? (
                  <div className="mt-2 space-y-2">
                    {detail.local_override_category_details.map((oc) => (
                      <div key={oc.category_id} className="rounded border border-[var(--ls-divider)] bg-[var(--ls-surface-subtle)] p-2.5">
                        <div className="flex flex-wrap items-center gap-2">
                          <code className="font-mono font-semibold text-[var(--ls-ink)]">{oc.category_id}</code>
                          <span className="font-medium text-[var(--ls-ink)]">{oc.category_name}{oc.subcategory ? ` — ${oc.subcategory}` : ''}</span>
                          <StatusBadge label={`Evidence: ${oc.evidence_mode}`} tone="info" />
                          {!oc.auto_resolution_allowed && <StatusBadge label="Manual Review Only (Master)" tone="warning" />}
                          {oc.sensitive && <StatusBadge label="Sensitive (Master)" tone="warning" />}
                          {oc.identity_hiding && <StatusBadge label="Identity Hiding (Master)" tone="warning" />}
                        </div>
                        <div className="mt-1 text-[11px] text-[var(--ls-muted)]">
                          Priority: {oc.default_priority} · Required fields: {oc.required_fields.join(', ') || 'none'} · Post-trigger escalation: supervisor {oc.escalation_supervisor_hours ?? 24}h / senior {oc.escalation_senior_hours ?? 12}h
                        </div>
                        {oc.policy_note && <div className="mt-0.5 text-[11px] text-[var(--ls-ink-secondary)]">Policy note: {oc.policy_note}</div>}
                        <div className="mt-1.5 flex flex-wrap gap-1.5">
                          {(oc.taluka_rules ?? []).map((tr) => (
                            <span
                              key={`${oc.category_id}-${tr.taluka_name}`}
                              className="rounded border border-[var(--ls-divider)] bg-[var(--ls-surface)] px-2 py-0.5 text-[10px] text-[var(--ls-ink-secondary)]"
                            >
                              {tr.taluka_name}: SLA {tr.sla_days}d{tr.require_review ? ' · review required' : ''}
                            </span>
                          ))}
                        </div>
                      </div>
                    ))}
                  </div>
                ) : detail.local_rules_detail.length === 0 ? (
                  <p className="mt-1 text-[11px] text-[var(--ls-muted)]">No local taluka overrides routed to this department.</p>
                ) : (
                  <div className="mt-2 grid grid-cols-1 gap-1.5 sm:grid-cols-2">
                    {detail.local_rules_detail.map((lr) => (
                      <div
                        key={`${lr.category_id}-${lr.taluka_name}`}
                        className="flex items-center justify-between rounded border border-[var(--ls-divider)] px-2.5 py-1.5 text-[11px]"
                      >
                        <span>
                          <code className="font-mono font-semibold">{lr.category_id}</code> @ {lr.taluka_name}
                        </span>
                        <span className="text-[var(--ls-muted)]">
                          SLA {lr.sla_days}d{lr.require_review ? ' · review required' : ''}
                        </span>
                      </div>
                    ))}
                  </div>
                )}
              </section>
            </div>
          )}

          {detail && activeTab === 'diff' && (
            <div className="space-y-3 text-xs">
              {!currentSnap ? (
                <InlineNotice
                  tone="info"
                  description="No live AI employee exists for this department yet. Approving this CREATE proposal will publish initial revision v1."
                />
              ) : (
                <>
                  <InlineNotice
                    tone="info"
                    description={`Comparing proposed v${detail.proposal_version} against live published revision v${String(currentSnap.published_revision_number ?? '?')} (draft v${String(currentSnap.draft_version ?? '?')}). Changed fields: ${detail.live_diff_fields.join(', ') || 'none'}.`}
                  />
                  <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                    <div className="rounded border border-[var(--ls-divider)] p-3">
                      <div className="font-semibold text-[var(--ls-ink)]">Live Employee (Preserved Until Approved)</div>
                      <pre className="mt-2 max-h-96 overflow-auto whitespace-pre-wrap font-mono text-[11px] text-[var(--ls-ink-secondary)]">
                        {String(currentSnap.instructions ?? '')}
                      </pre>
                    </div>
                    <div className="rounded border border-[var(--ls-divider)] p-3">
                      <div className="font-semibold text-[var(--ls-ink)]">Proposed v{detail.proposal_version}</div>
                      <pre className="mt-2 max-h-96 overflow-auto whitespace-pre-wrap font-mono text-[11px] text-[var(--ls-ink)]">
                        {editedDraft?.instructions ?? ''}
                      </pre>
                    </div>
                  </div>
                </>
              )}
            </div>
          )}

          {detail && activeTab === 'preview' && (
            <PromptPreview preview={detail.validation} isValidating={loading} />
          )}
        </div>

        {/* Footer Controls */}
        {detail && editable && (
          <footer className="space-y-3 border-t border-[var(--ls-divider)] bg-[var(--ls-surface-subtle)] px-5 py-3 text-xs">
            {isDirty ? (
              <div className="flex flex-wrap items-center gap-2">
                <input
                  type="text"
                  value={editNote}
                  onChange={(e) => setEditNote(e.target.value)}
                  placeholder="Edit note (why you changed this proposal)"
                  className="min-w-[220px] flex-1 rounded border border-[var(--ls-border)] bg-[var(--ls-surface)] px-2.5 py-1.5 text-xs"
                />
                <Button
                  variant="secondary"
                  size="sm"
                  disabled={busy !== null}
                  onClick={() => editedDraft && setEditedDraft(structuredClone(detail.draft))}
                >
                  Discard
                </Button>
                <Button
                  variant="primary"
                  size="sm"
                  disabled={busy !== null}
                  onClick={() => void handleSaveEdits()}
                >
                  {busy === 'save' ? 'Saving…' : 'Save & Validate Edits'}
                </Button>
              </div>
            ) : (
              <>
                <label className="flex items-start gap-2 text-[11px] text-[var(--ls-ink-secondary)]">
                  <input
                    type="checkbox"
                    checked={reviewedConfirmed}
                    onChange={(e) => setReviewedConfirmed(e.target.checked)}
                    className="mt-0.5"
                  />
                  <span>
                    I reviewed proposal <strong>v{detail.proposal_version}</strong> (SHA{' '}
                    <code className="font-mono">{detail.content_sha256.slice(0, 12)}</code>), its full
                    instructions, tool approval gates, policy scope, and unconfigured bindings.
                  </span>
                </label>
                <div className="flex flex-wrap items-center gap-2">
                  <input
                    type="text"
                    value={decisionNote}
                    onChange={(e) => setDecisionNote(e.target.value)}
                    placeholder="Approval / rejection note"
                    className="min-w-[200px] flex-1 rounded border border-[var(--ls-border)] bg-[var(--ls-surface)] px-2.5 py-1.5 text-xs"
                  />
                  <Button variant="secondary" size="sm" disabled={busy !== null} onClick={() => void handleReject()}>
                    {busy === 'reject' ? 'Rejecting…' : 'Reject'}
                  </Button>
                  <Button
                    variant="primary"
                    size="sm"
                    disabled={
                      busy !== null ||
                      !reviewedConfirmed ||
                      Boolean(detail.stale_policy) ||
                      Boolean(detail.stale_employee_version) ||
                      detail.validation?.valid === false
                    }
                    onClick={() => void handleApprove()}
                  >
                    {busy === 'approve' ? 'Publishing…' : `Approve & Publish v${detail.proposal_version}`}
                  </Button>
                </div>
              </>
            )}
          </footer>
        )}
      </div>
    </div>
  )
}
