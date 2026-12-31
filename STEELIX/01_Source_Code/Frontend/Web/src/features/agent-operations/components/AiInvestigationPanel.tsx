import React from 'react'

export interface InvestigationPlanViewData {
  tracking_ref?: string
  grievance_status?: string
  responsible_department?: string
  investigation_objective?: string
  grievance_summary?: string
  known_facts?: string[]
  missing_information?: string[]
  evidence_limitations?: string[]
  supporting_references?: string[]
  related_incidents?: string[]
  recommended_actions?: string[]
  pending_actions?: string[]
  completed_actions?: string[]
  blocked_actions?: string[]
  required_approvals?: Array<{ tool_name?: string; action_type?: string; approval_id?: string }>
  current_next_step?: string
  plan_revision?: number
  revision_reasons?: string[]
  visibility?: 'public' | 'staff_restricted'
}

export interface AiInvestigationPanelProps {
  plan: InvestigationPlanViewData | null
  title?: string
}

/**
 * Reusable AI Investigation panel designed for embedding inside D3's officer case workspace.
 * Strictly separates verified facts, model summaries, supporting references, and pending actions.
 */
export const AiInvestigationPanel: React.FC<AiInvestigationPanelProps> = ({
  plan,
  title = 'AI Investigation Summary',
}) => {
  if (!plan) {
    return (
      <section className="rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface)] p-4 text-xs text-[var(--ls-muted)]">
        No AI investigation plan has been recorded for this case yet.
      </section>
    )
  }

  return (
    <section className="rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface)] p-4 space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--ls-border)] pb-3">
        <div>
          <h3 className="text-sm font-semibold text-[var(--ls-ink)]">{title}</h3>
          <p className="text-xs text-[var(--ls-muted)] tabular-nums">
            {plan.responsible_department ? `${plan.responsible_department} · ` : ''}
            Plan revision {plan.plan_revision ?? 1}
          </p>
        </div>
        <span className="rounded border border-[var(--ls-border-strong)] bg-[var(--ls-canvas)] px-2 py-0.5 text-[11px] font-medium text-[var(--ls-ink)]">
          {plan.visibility === 'public' ? 'Public-safe' : 'Staff restricted'}
        </span>
      </div>

      {plan.grievance_summary ? (
        <div className="space-y-1">
          <p className="text-xs font-semibold text-[var(--ls-muted)]">Model Summary (Advisory)</p>
          <p className="text-xs leading-relaxed text-[var(--ls-ink)]">{plan.grievance_summary}</p>
        </div>
      ) : null}

      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 text-xs">
        <div className="rounded border border-[var(--ls-border)] bg-[var(--ls-canvas)] p-3 space-y-1">
          <p className="font-semibold text-[var(--ls-ink)]">Recorded Case Facts</p>
          {plan.known_facts && plan.known_facts.length > 0 ? (
            <ul className="list-disc pl-4 space-y-0.5 text-[var(--ls-ink)]">
              {plan.known_facts.map((f) => (
                <li key={f}>{f}</li>
              ))}
            </ul>
          ) : (
            <p className="text-[var(--ls-muted)]">None recorded yet.</p>
          )}
        </div>

        <div className="rounded border border-[var(--ls-border)] bg-[var(--ls-canvas)] p-3 space-y-1">
          <p className="font-semibold text-[var(--ls-ink)]">Missing Information</p>
          {plan.missing_information && plan.missing_information.length > 0 ? (
            <ul className="list-disc pl-4 space-y-0.5 text-[var(--ls-ink)]">
              {plan.missing_information.map((m) => (
                <li key={m}>{m}</li>
              ))}
            </ul>
          ) : (
            <p className="text-[var(--ls-muted)]">No missing details flagged.</p>
          )}
        </div>
      </div>

      {(plan.supporting_references?.length ?? 0) > 0 ? (
        <div className="space-y-1 text-xs">
          <p className="font-semibold text-[var(--ls-muted)]">Retrieved Knowledge Citations</p>
          <div className="flex flex-wrap gap-1.5">
            {plan.supporting_references!.map((ref) => (
              <span
                key={ref}
                className="rounded border border-[var(--ls-border)] bg-[var(--ls-canvas)] px-2 py-0.5 font-mono text-[11px] text-[var(--ls-ink)]"
              >
                {ref}
              </span>
            ))}
          </div>
        </div>
      ) : null}

      {(plan.evidence_limitations?.length ?? 0) > 0 ? (
        <div className="rounded border border-[var(--ls-state-warning-border)] bg-[var(--ls-state-warning-bg)] px-3 py-2 text-xs text-[var(--ls-state-warning-fg)] space-y-1">
          <p className="font-semibold">Evidence & Retrieval Limitations</p>
          {plan.evidence_limitations!.map((lim) => (
            <p key={lim}>{lim}</p>
          ))}
        </div>
      ) : null}

      <div className="border-t border-[var(--ls-border)] pt-3 text-xs space-y-1">
        <p className="font-semibold text-[var(--ls-muted)]">Current Next Step</p>
        <p className="text-[var(--ls-ink)] font-medium">
          {plan.current_next_step || 'Awaiting officer review.'}
        </p>
      </div>
    </section>
  )
}
