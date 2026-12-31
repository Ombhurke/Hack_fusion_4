import React, { useState } from 'react';
import type { V4DecisionCommitPayload, V4DecisionPreviewView } from './types';

export interface V4DecisionPanelProps {
  preview: V4DecisionPreviewView;
  onCommitDecision?: (payload: V4DecisionCommitPayload) => void;
  onRefreshPacket?: (caseId: string) => void;
}

export const V4DecisionPanel: React.FC<V4DecisionPanelProps> = ({
  preview,
  onCommitDecision,
  onRefreshPacket,
}) => {
  // Playbook A08 invariant: explicit human approval is NEVER preselected.
  const [explicitApproval, setExplicitApproval] = useState(false);
  const [rationale, setRationale] = useState('');

  const hasBlockers = preview.blockers.length > 0;
  const requiresHumanCheckbox = !hasBlockers && !preview.canAutoResolveDigital;
  const canSubmitCommit =
    !hasBlockers &&
    (preview.canAutoResolveDigital || explicitApproval) &&
    typeof onCommitDecision === 'function';

  const handleCommit = () => {
    if (!canSubmitCommit || !onCommitDecision) return;
    onCommitDecision({
      packetId: preview.packetId,
      packetVersion: preview.packetVersion,
      packetDigest: preview.packetDigest,
      explicitHumanApproval: explicitApproval,
      rationale: rationale.trim(),
    });
  };

  return (
    <section
      aria-label="Canonical Decision Hold and Commit Panel"
      className="space-y-4 rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface)] p-4 shadow-sm"
    >
      <div className="flex flex-wrap items-start justify-between gap-2 border-b border-[var(--ls-divider)] pb-3">
        <div>
          <h2 className="text-base font-semibold text-[var(--ls-heading)]">
            Decision Packet {preview.packetId} (v{preview.packetVersion})
          </h2>
          <p className="text-xs text-[var(--ls-ink-secondary)]">
            Case {preview.caseId} • Epoch {preview.epoch} • Digest{' '}
            {preview.packetDigest.slice(0, 12)}…
          </p>
        </div>
        <div className="flex items-center gap-2">
          <span className="rounded border border-[var(--ls-border-strong)] bg-[var(--ls-surface-subtle)] px-2 py-0.5 text-xs font-semibold text-[var(--ls-heading)]">
            {preview.controllingRuleId}
          </span>
          <span className="rounded border border-[var(--ls-border-strong)] bg-[var(--ls-surface-subtle)] px-2 py-0.5 text-xs font-medium text-[var(--ls-ink)]">
            {preview.recommendedStatus}
          </span>
        </div>
      </div>

      {preview.retainedTimeoutReceipt && (
        <div
          role="status"
          className="rounded border border-[var(--ls-state-warning-border)] bg-[var(--ls-state-warning-bg)] p-2.5 text-xs text-[var(--ls-state-warning-fg)]"
        >
          Cleared R07 silence exception (evidence v{preview.r07EvidenceVersion ?? '?'}) • Retained
          timeout receipt: {preview.retainedTimeoutReceipt}
        </div>
      )}

      {hasBlockers ? (
        <div role="region" aria-label="Resolution Blockers" className="space-y-2">
          <h3 className="text-xs font-semibold uppercase tracking-wide text-[var(--ls-state-danger-fg)]">
            Blocked — What Clears This Hold ({preview.blockers.length})
          </h3>
          {preview.blockers.map((blocker) => (
            <div
              key={`${blocker.ruleId}-${blocker.blockerCode}`}
              role="alert"
              className="rounded border border-[var(--ls-state-danger-border)] bg-[var(--ls-state-danger-bg)] p-3 text-xs text-[var(--ls-state-danger-fg)]"
            >
              <div className="flex items-center justify-between font-semibold">
                <span>
                  {blocker.ruleId} — {blocker.blockerCode}
                </span>
                <span className="text-[11px] font-normal text-[var(--ls-state-danger-fg)]">
                  Requires: {blocker.requiredFact}
                </span>
              </div>
              <p className="mt-1">{blocker.explanation}</p>
              <p className="mt-1 font-medium text-[var(--ls-ink)]">How to clear: {blocker.wayOut}</p>
            </div>
          ))}
        </div>
      ) : (
        <div role="status" className="rounded border border-[var(--ls-state-success-border)] bg-[var(--ls-state-success-bg)] p-3 text-xs">
          {preview.canAutoResolveDigital
            ? 'Eligible for R08 routine digital auto-resolution under AI_SYSTEM with post-write read-back check.'
            : `All rule gates passed under ${preview.controllingRuleId}. Ready for explicit decision commit.`}
        </div>
      )}

      {preview.evidenceRefs.length > 0 && (
        <div className="text-xs text-[var(--ls-ink-secondary)]">
          Evidence refs: {preview.evidenceRefs.join(', ')}
        </div>
      )}

      {requiresHumanCheckbox && (
        <div className="space-y-2 rounded border border-[var(--ls-border)] bg-[var(--ls-surface-subtle)] p-3">
          <label className="flex items-start gap-2 text-xs font-medium text-[var(--ls-heading)]">
            <input
              type="checkbox"
              checked={explicitApproval}
              onChange={(event) => setExplicitApproval(event.target.checked)}
              aria-label="Explicit Human Approval Confirmation"
              className="mt-0.5 h-4 w-4 rounded border-[var(--ls-border-strong)]"
            />
            <span>
              I explicitly approve committing this resolution under {preview.controllingRuleId} (no
              auto-preselection).
            </span>
          </label>
          <input
            type="text"
            value={rationale}
            onChange={(event) => setRationale(event.target.value)}
            placeholder="Decision rationale (optional)"
            aria-label="Decision Rationale"
            className="w-full rounded border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-2.5 py-1.5 text-xs text-[var(--ls-heading)]"
          />
        </div>
      )}

      <div className="flex flex-wrap items-center gap-2 pt-1">
        {onCommitDecision && (
          <button
            type="button"
            disabled={!canSubmitCommit}
            onClick={handleCommit}
            className="rounded border border-slate-900 bg-[var(--ls-brand)] px-3 py-1.5 text-xs font-medium text-[var(--ls-on-brand)] disabled:cursor-not-allowed disabled:border-[var(--ls-border)] disabled:bg-[var(--ls-surface-muted)] disabled:text-[var(--ls-muted)]"
          >
            Commit Decision
          </button>
        )}
        {onRefreshPacket && (
          <button
            type="button"
            onClick={() => onRefreshPacket(preview.caseId)}
            className="rounded border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-3 py-1.5 text-xs font-medium text-[var(--ls-ink)] hover:bg-[var(--ls-surface-subtle)]"
          >
            Refresh Packet
          </button>
        )}
      </div>
    </section>
  );
};
