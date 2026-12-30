import React, { useCallback, useEffect, useState } from 'react'
import { Button, InlineNotice, StatusBadge } from '../../components/ui'
import { featureAuthFetch } from '../sharedAuthFetch'
import { ManagerChatWorkspace } from './ManagerChatWorkspace'
import { ManagerProposalDrawer } from './ManagerProposalDrawer'

async function managerFetch<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers)
  if (init.body && !headers.has('Content-Type')) {
    headers.set('Content-Type', 'application/json')
  }
  const res = await featureAuthFetch(path, { ...init, headers })
  if (!res.ok) {
    let msg = `Request failed (HTTP ${res.status}).`
    try {
      const body = (await res.json()) as { detail?: unknown }
      if (typeof body.detail === 'string') msg = body.detail
      else if (body.detail && typeof body.detail === 'object' && 'message' in body.detail) {
        msg = String((body.detail as { message: unknown }).message)
      }
    } catch {
      // keep fallback message
    }
    throw new Error(msg)
  }
  return (await res.json()) as T
}

interface OnboardingSummary {
  create: number
  diff: number
  noop: number
  invalid: number
}

interface OnboardingPreviewEntry {
  action: 'CREATE' | 'DIFF' | 'NOOP'
  diff_fields: string[]
  department_id: string
  source_department_id: string
  department_name: string
  base_category_ids: string[]
  local_rule_override_count: number
  taluka_scope_count: number
  previous_revision?: number | null
  knowledge_memory?: {
    knowledge_status: string
    knowledge_sources: string[]
    memory_total: number
    memory_approved: number
    memory_pending: number
  }
  communication_bindings?: {
    gmail_mailbox_status: string
    field_contacts_status: string
    field_contacts_count: number
    whatsapp_channel_status: string
    template_status: string
  }
  sensitive_categories: string[]
  identity_hiding_categories: string[]
  validation_valid: boolean
  validation_errors: { code: string; message: string }[]
}

interface OnboardingPreviewResponse {
  dry_run: boolean
  policy_version: string
  policy_snapshot_id: string
  department_count: number
  summary: OnboardingSummary
  departments: OnboardingPreviewEntry[]
}

interface OnboardingProposal {
  proposal_id: string
  proposal_version?: number
  content_sha256?: string
  action: 'CREATE' | 'DIFF'
  status: 'PENDING' | 'PUBLISHING' | 'APPROVED' | 'REJECTED' | 'FAILED'
  department_id: string
  source_department_id: string
  department_name: string
  policy_version: string
  base_category_ids: string[]
  local_rule_override_count: number
  taluka_scope_count?: number
  generation_method?: string
  proposed_rationale?: string
  manual_edited?: boolean
  published_revision?: number
  error?: string
}

interface ManagerTaskItem {
  event_id: string
  occurred_at: string
  task_type?: string
  outcome?: string
  note?: string
}

interface ManagerDiagnosisItem {
  event_id: string
  occurred_at: string
  category?: string
  severity?: string
  method?: string
  note?: string
  diagnosis?: {
    summary: string
    likely_root_cause: string
    recommended_action: string
    evidence_citations: string[]
  }
}

export const ManagerOnboardingPanel: React.FC = () => {
  const [preview, setPreview] = useState<OnboardingPreviewResponse | null>(null)
  const [proposals, setProposals] = useState<OnboardingProposal[]>([])
  const [tasks, setTasks] = useState<ManagerTaskItem[]>([])
  const [diagnoses, setDiagnoses] = useState<ManagerDiagnosisItem[]>([])
  const [reviewProposalId, setReviewProposalId] = useState<string | null>(null)
  const [panelTab, setPanelTab] = useState<'chat' | 'proposals'>('chat')
  const [useModelTailoring, setUseModelTailoring] = useState(false)
  const [policySourceId, setPolicySourceId] = useState('')
  const [loading, setLoading] = useState(false)
  const [busy, setBusy] = useState<string | null>(null)
  const [notice, setNotice] = useState<{ tone: 'success' | 'warning' | 'danger' | 'info'; text: string } | null>(null)

  const loadAll = useCallback(async () => {
    setLoading(true)
    try {
      const [prev, propRes, taskRes] = await Promise.all([
        managerFetch<OnboardingPreviewResponse>('/officer/operations/manager/onboarding/preview'),
        managerFetch<{ items: OnboardingProposal[] }>('/officer/operations/manager/onboarding/proposals'),
        managerFetch<{ tasks: ManagerTaskItem[]; diagnoses: ManagerDiagnosisItem[] }>(
          '/officer/operations/manager/tasks?limit=15',
        ),
      ])
      setPreview(prev)
      setProposals(propRes.items ?? [])
      setTasks(taskRes.tasks ?? [])
      setDiagnoses(taskRes.diagnoses ?? [])
    } catch (err) {
      setNotice({
        tone: 'danger',
        text: err instanceof Error ? err.message : 'Unable to load Manager Agent workspace.',
      })
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    void loadAll()
  }, [loadAll])

  const handleGenerateProposals = async () => {
    setBusy('propose')
    setNotice(null)
    try {
      const res = await managerFetch<{
        created_count: number
        refreshed_count?: number
        preserved_manual_edits?: number
        deduped_existing_pending: number
        skipped_noop: number
        blocked_invalid: number
      }>('/officer/operations/manager/onboarding/propose', {
        method: 'POST',
        body: JSON.stringify({
          reason: 'Admin-initiated V4 employee onboarding proposal refresh from active DB snapshot.',
          use_model: useModelTailoring,
          replace_manual_edits: false,
        }),
      })
      setNotice({
        tone: res.blocked_invalid > 0 ? 'warning' : 'success',
        text: `Created ${res.created_count} · refreshed ${res.refreshed_count ?? 0} · preserved manual ${res.preserved_manual_edits ?? 0} · unchanged pending ${res.deduped_existing_pending} · NOOP ${res.skipped_noop} · invalid ${res.blocked_invalid}.`,
      })
      await loadAll()
    } catch (err) {
      setNotice({
        tone: 'danger',
        text: err instanceof Error ? err.message : 'Failed to generate proposals.',
      })
    } finally {
      setBusy(null)
    }
  }

  const handleDecision = async (proposalId: string, decision: 'reject') => {
    setBusy(proposalId)
    setNotice(null)
    try {
      await managerFetch<{ status: string }>(
        `/officer/operations/manager/onboarding/proposals/${proposalId}/decision`,
        {
          method: 'POST',
          body: JSON.stringify({
            decision,
            reason: 'Rejected after review in Manager panel.',
          }),
        },
      )
      setNotice({
        tone: 'info',
        text: 'Proposal rejected; live employee configuration unchanged.',
      })
      await loadAll()
    } catch (err) {
      setNotice({
        tone: 'danger',
        text: err instanceof Error ? err.message : 'Unable to apply decision.',
      })
    } finally {
      setBusy(null)
    }
  }

  const handleRecoverBlocked = async (deptId: string, deptCode: string) => {
    setBusy(`recover:${deptId}`)
    setNotice(null)
    try {
      const res = await managerFetch<{
        eligible_found: number
        recovered_count: number
        skipped_already_recovered: number
      }>(`/officer/operations/manager/employees/${deptId}/recover-blocked-cases`, {
        method: 'POST',
        body: JSON.stringify({
          reason: `Recovering cases blocked by missing employee for ${deptCode}.`,
        }),
      })
      setNotice({
        tone: 'success',
        text: `${deptCode}: recovered ${res.recovered_count}/${res.eligible_found} blocked case(s) (${res.skipped_already_recovered} already resumed).`,
      })
      await loadAll()
    } catch (err) {
      setNotice({
        tone: 'danger',
        text: err instanceof Error ? err.message : 'Blocked-case recovery failed.',
      })
    } finally {
      setBusy(null)
    }
  }

  const handleRunDiagnosis = async (useModel: boolean) => {
    setBusy(useModel ? 'diagnose_ai' : 'diagnose')
    setNotice(null)
    try {
      const res = await managerFetch<{ summary: string }>(
        '/officer/operations/manager/tasks/run',
        {
          method: 'POST',
          body: JSON.stringify({
            task_type: 'operations_diagnosis',
            reason: useModel
              ? 'Admin-requested bounded AI incident diagnosis.'
              : 'Admin-requested deterministic incident diagnosis.',
            use_model: useModel,
          }),
        },
      )
      setNotice({ tone: 'info', text: res.summary })
      await loadAll()
    } catch (err) {
      setNotice({
        tone: 'danger',
        text: err instanceof Error ? err.message : 'Diagnosis task failed.',
      })
    } finally {
      setBusy(null)
    }
  }

  const handleRunPolicyResearch = async () => {
    setBusy('policy_research')
    setNotice(null)
    try {
      const res = await managerFetch<{ summary: string; outcome: string }>(
        '/officer/operations/manager/tasks/run',
        {
          method: 'POST',
          body: JSON.stringify({
            task_type: 'policy_research',
            reason: 'Admin-requested DB-first policy research.',
            policy_source_id: policySourceId.trim() || null,
            search_limit: 3,
          }),
        },
      )
      setNotice({
        tone: res.outcome === 'BLOCKED' ? 'warning' : 'info',
        text: res.summary,
      })
      await loadAll()
    } catch (err) {
      setNotice({
        tone: 'danger',
        text: err instanceof Error ? err.message : 'Policy research failed.',
      })
    } finally {
      setBusy(null)
    }
  }

  const pendingProposals = proposals.filter((p) => p.status === 'PENDING')

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-start justify-between gap-3 rounded-[var(--ls-radius-panel)] border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-4">
        <div>
          <h2 className="text-sm font-semibold text-[var(--ls-ink)]">
            Manager Agent — Employee Onboarding & Diagnosis
          </h2>
          <p className="mt-1 text-xs text-[var(--ls-muted)]">
            Generates validated drafts strictly from the active PostgreSQL policy snapshot.
            Preview never writes live configuration; publishing requires explicit admin approval.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <div className="flex rounded border border-[var(--ls-divider)] bg-[var(--ls-surface-subtle)] p-0.5 text-xs">
            <button
              type="button"
              onClick={() => setPanelTab('chat')}
              className={`rounded px-2.5 py-1 transition-colors ${panelTab === 'chat' ? 'bg-[var(--ls-surface)] font-medium text-[var(--ls-ink)]' : 'text-[var(--ls-muted)]'}`}
            >
              Conversation
            </button>
            <button
              type="button"
              onClick={() => setPanelTab('proposals')}
              className={`rounded px-2.5 py-1 transition-colors ${panelTab === 'proposals' ? 'bg-[var(--ls-surface)] font-medium text-[var(--ls-ink)]' : 'text-[var(--ls-muted)]'}`}
            >
              Proposals &amp; diagnostics ({proposals.length})
            </button>
          </div>
          <label className="flex items-center gap-1.5 rounded border border-[var(--ls-divider)] px-2 py-1 text-[11px] text-[var(--ls-ink-secondary)]">
            <input
              type="checkbox"
              checked={useModelTailoring}
              onChange={(e) => setUseModelTailoring(e.target.checked)}
            />
            AI tailoring (optional)
          </label>
          <Button variant="secondary" size="sm" disabled={loading || busy !== null} onClick={() => void handleRunDiagnosis(false)}>
            Run Diagnosis
          </Button>
          <Button variant="secondary" size="sm" disabled={loading || busy !== null} onClick={() => void handleRunDiagnosis(true)}>
            Run AI Diagnosis
          </Button>
          <Button variant="primary" size="sm" disabled={loading || busy !== null} onClick={() => void handleGenerateProposals()}>
            Refresh / Generate V4 Proposals
          </Button>
        </div>
      </div>

      {panelTab === 'chat' && (
        <ManagerChatWorkspace
          departments={preview?.departments ?? []}
          proposals={proposals}
          policyVersion={preview?.policy_version ?? 'V4'}
          onOpenProposal={(pid) => setReviewProposalId(pid)}
          onProposalsChanged={() => void loadAll()}
        />
      )}

      {panelTab === 'proposals' && (
        <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-2 rounded-[var(--ls-radius-panel)] border border-[var(--ls-divider)] bg-[var(--ls-surface)] px-4 py-3 text-xs">
        <span className="font-medium text-[var(--ls-ink)]">Policy Research (DB-first):</span>
        <input
          type="text"
          value={policySourceId}
          onChange={(e) => setPolicySourceId(e.target.value)}
          placeholder="Optional registered source ID (leave blank for DB-only)"
          className="min-w-[240px] flex-1 rounded border border-[var(--ls-divider)] bg-[var(--ls-surface-subtle)] px-2.5 py-1.5 text-xs text-[var(--ls-ink)] focus:outline-none"
        />
        <Button
          variant="secondary"
          size="sm"
          disabled={loading || busy !== null}
          onClick={() => void handleRunPolicyResearch()}
        >
          Check Policy
        </Button>
      </div>

      {notice && <InlineNotice tone={notice.tone} description={notice.text} />}

      {preview && (
        <div className="grid grid-cols-2 gap-3 sm:grid-cols-5">
          <div className="rounded-[var(--ls-radius-panel)] border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-3">
            <div className="text-[11px] text-[var(--ls-muted)]">Active Policy</div>
            <div className="mt-1 font-mono text-sm font-semibold text-[var(--ls-ink)]">{preview.policy_version}</div>
          </div>
          <div className="rounded-[var(--ls-radius-panel)] border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-3">
            <div className="text-[11px] text-[var(--ls-muted)]">Create</div>
            <div className="mt-1 text-sm font-semibold text-[var(--ls-ink)]">{preview.summary.create}</div>
          </div>
          <div className="rounded-[var(--ls-radius-panel)] border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-3">
            <div className="text-[11px] text-[var(--ls-muted)]">Diff Review</div>
            <div className="mt-1 text-sm font-semibold text-[var(--ls-ink)]">{preview.summary.diff}</div>
          </div>
          <div className="rounded-[var(--ls-radius-panel)] border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-3">
            <div className="text-[11px] text-[var(--ls-muted)]">Unchanged (NOOP)</div>
            <div className="mt-1 text-sm font-semibold text-[var(--ls-ink)]">{preview.summary.noop}</div>
          </div>
          <div className="rounded-[var(--ls-radius-panel)] border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-3">
            <div className="text-[11px] text-[var(--ls-muted)]">Invalid</div>
            <div className="mt-1 text-sm font-semibold text-[var(--ls-ink)]">{preview.summary.invalid}</div>
          </div>
        </div>
      )}

      {proposals.length > 0 && (
        <section className="rounded-[var(--ls-radius-panel)] border border-[var(--ls-divider)] bg-[var(--ls-surface)]">
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--ls-divider)] px-4 py-3">
            <h3 className="text-xs font-semibold text-[var(--ls-ink)]">
              Onboarding Proposals ({pendingProposals.length} pending / {proposals.length} total)
            </h3>
            <span className="text-[11px] text-[var(--ls-muted)]">
              Unreviewed bulk publish is disabled. Open Review &amp; Edit to verify and approve each version.
            </span>
          </div>
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead className="border-b border-[var(--ls-divider)] bg-[var(--ls-surface-subtle)] text-[var(--ls-muted)]">
                <tr>
                  <th className="px-3 py-2 font-medium">Department</th>
                  <th className="px-3 py-2 font-medium">Action</th>
                  <th className="px-3 py-2 font-medium">Scope &amp; Provenance</th>
                  <th className="px-3 py-2 font-medium">Status</th>
                  <th className="px-3 py-2 text-right font-medium">Controls</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[var(--ls-divider)]">
                {proposals.map((p) => (
                  <tr key={p.proposal_id}>
                    <td className="px-3 py-2">
                      <div className="font-medium text-[var(--ls-ink)]">
                        {p.source_department_id} — {p.department_name}
                      </div>
                      <div className="text-[11px] text-[var(--ls-muted)]">{p.policy_version}</div>
                    </td>
                    <td className="px-3 py-2 font-mono text-[11px]">
                      {p.action}
                      {p.proposal_version ? ` · v${p.proposal_version}` : ''}
                    </td>
                    <td className="px-3 py-2 text-[11px] text-[var(--ls-muted)]">
                      <div>
                        {p.base_category_ids?.length ?? 0} base · {p.local_rule_override_count ?? 0} local rules ·{' '}
                        {p.taluka_scope_count ?? 16} talukas
                      </div>
                      <div className="font-mono text-[10px]">
                        {p.generation_method ?? 'legacy (refresh recommended)'}
                        {p.manual_edited ? ' · manual edit' : ''}
                      </div>
                    </td>
                    <td className="px-3 py-2">
                      <StatusBadge
                        label={
                          p.status === 'APPROVED' && p.published_revision
                            ? `PUBLISHED v${p.published_revision}`
                            : p.status
                        }
                        tone={
                          p.status === 'APPROVED'
                            ? 'success'
                            : p.status === 'FAILED'
                              ? 'danger'
                              : p.status === 'REJECTED'
                                ? 'neutral'
                                : 'warning'
                        }
                      />
                    </td>
                    <td className="px-3 py-2 text-right">
                      <div className="flex justify-end gap-1.5">
                        {(p.status === 'PENDING' || p.status === 'FAILED') && (
                          <>
                            <Button
                              variant="primary"
                              size="sm"
                              disabled={busy !== null}
                              onClick={() => setReviewProposalId(p.proposal_id)}
                            >
                              Review &amp; Edit
                            </Button>
                            <Button
                              variant="secondary"
                              size="sm"
                              disabled={busy !== null}
                              onClick={() => void handleDecision(p.proposal_id, 'reject')}
                            >
                              Reject
                            </Button>
                          </>
                        )}
                        {p.status === 'APPROVED' && (
                          <>
                            <Button
                              variant="secondary"
                              size="sm"
                              disabled={busy !== null}
                              onClick={() => setReviewProposalId(p.proposal_id)}
                            >
                              View
                            </Button>
                            <Button
                              variant="secondary"
                              size="sm"
                              disabled={busy !== null}
                              onClick={() => void handleRecoverBlocked(p.department_id, p.source_department_id)}
                            >
                              Recover Cases
                            </Button>
                          </>
                        )}
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}

      {diagnoses.length > 0 && (
        <section className="rounded-[var(--ls-radius-panel)] border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-4">
          <h3 className="text-xs font-semibold text-[var(--ls-ink)]">
            Recent Incident Diagnoses ({diagnoses.length})
          </h3>
          <div className="mt-3 space-y-2">
            {diagnoses.slice(0, 6).map((d) => (
              <div
                key={d.event_id}
                className="rounded border border-[var(--ls-divider)] bg-[var(--ls-surface-subtle)] p-2.5 text-xs"
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <span className="font-medium text-[var(--ls-ink)]">
                    {d.category} · {d.diagnosis?.recommended_action ?? 'MANUAL_REVIEW'}
                  </span>
                  <span className="font-mono text-[11px] text-[var(--ls-muted)]">{d.method}</span>
                </div>
                <p className="mt-1 text-[var(--ls-muted)]">{d.diagnosis?.summary ?? d.note}</p>
              </div>
            ))}
          </div>
        </section>
      )}

      {tasks.length > 0 && (
        <section className="rounded-[var(--ls-radius-panel)] border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-4">
          <h3 className="text-xs font-semibold text-[var(--ls-ink)]">Manager Task History</h3>
          <ul className="mt-2 space-y-1.5 text-xs text-[var(--ls-muted)]">
            {tasks.slice(0, 8).map((t) => (
              <li key={t.event_id} className="flex flex-wrap justify-between gap-2 border-b border-[var(--ls-divider)] pb-1.5 last:border-b-0">
                <span>
                  <strong className="text-[var(--ls-ink)]">{t.task_type}</strong> — {t.note}
                </span>
                <span className="font-mono text-[11px]">{t.outcome}</span>
              </li>
            ))}
          </ul>
        </section>
      )}
        </div>
      )}

      <ManagerProposalDrawer
        proposalId={reviewProposalId}
        onClose={() => setReviewProposalId(null)}
        onChanged={(text, tone) => {
          setNotice({ tone, text })
          void loadAll()
        }}
      />
    </div>
  )
}
