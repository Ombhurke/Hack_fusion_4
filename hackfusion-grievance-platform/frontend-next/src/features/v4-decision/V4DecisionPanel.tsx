'use client'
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
      className="space-y-4 rounded-lg border border-slate-200 bg-white p-4 shadow-sm"
    >
      <div className="flex flex-wrap items-start justify-between gap-2 border-b border-slate-100 pb-3">
        <div>
          <h2 className="text-base font-semibold text-slate-900">
            Decision Packet {preview.packetId} (v{preview.packetVersion})
          </h2>
          <p className="text-xs text-slate-600">
            Case {preview.caseId} • Epoch {preview.epoch} • Digest{' '}
            {preview.packetDigest.slice(0, 12)}…
          </p>
        </div>
        <div className="flex items-center gap-2">
          <span className="rounded border border-slate-300 bg-slate-100 px-2 py-0.5 text-xs font-semibold text-slate-900">
            {preview.controllingRuleId}
          </span>
          <span className="rounded border border-slate-300 bg-slate-50 px-2 py-0.5 text-xs font-medium text-slate-800">
            {preview.recommendedStatus}
          </span>
        </div>
      </div>

      {preview.retainedTimeoutReceipt && (
        <div
          role="status"
          className="rounded border border-amber-300 bg-amber-50 p-2.5 text-xs text-amber-900"
        >
          Cleared R07 silence exception (evidence v{preview.r07EvidenceVersion ?? '?'}) • Retained
          timeout receipt: {preview.retainedTimeoutReceipt}
        </div>
      )}

      {hasBlockers ? (
        <div role="region" aria-label="Resolution Blockers" className="space-y-2">
          <h3 className="text-xs font-semibold uppercase tracking-wide text-rose-800">
            Blocked — What Clears This Hold ({preview.blockers.length})
          </h3>
          {preview.blockers.map((blocker) => (
            <div
              key={`${blocker.ruleId}-${blocker.blockerCode}`}
              role="alert"
              className="rounded border border-rose-200 bg-rose-50 p-3 text-xs text-rose-950"
            >
              <div className="flex items-center justify-between font-semibold">
                <span>
                  {blocker.ruleId} — {blocker.blockerCode}
                </span>
                <span className="text-[11px] font-normal text-rose-800">
                  Requires: {blocker.requiredFact}
                </span>
              </div>
              <p className="mt-1">{blocker.explanation}</p>
              <p className="mt-1 font-medium text-slate-800">How to clear: {blocker.wayOut}</p>
            </div>
          ))}
        </div>
      ) : (
        <div role="status" className="rounded border border-emerald-200 bg-emerald-50 p-3 text-xs">
          {preview.canAutoResolveDigital
            ? 'Eligible for R08 routine digital auto-resolution under AI_SYSTEM with post-write read-back check.'
            : `All rule gates passed under ${preview.controllingRuleId}. Ready for explicit decision commit.`}
        </div>
      )}

      {preview.evidenceRefs.length > 0 && (
        <div className="text-xs text-slate-600">
          Evidence refs: {preview.evidenceRefs.join(', ')}
        </div>
      )}

      {requiresHumanCheckbox && (
        <div className="space-y-2 rounded border border-slate-200 bg-slate-50 p-3">
          <label className="flex items-start gap-2 text-xs font-medium text-slate-900">
            <input
              type="checkbox"
              checked={explicitApproval}
              onChange={(event) => setExplicitApproval(event.target.checked)}
              aria-label="Explicit Human Approval Confirmation"
              className="mt-0.5 h-4 w-4 rounded border-slate-300"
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
            className="w-full rounded border border-slate-300 bg-white px-2.5 py-1.5 text-xs text-slate-900"
          />
        </div>
      )}

      <div className="flex flex-wrap items-center gap-2 pt-1">
        {onCommitDecision && (
          <button
            type="button"
            disabled={!canSubmitCommit}
            onClick={handleCommit}
            className="rounded border border-slate-900 bg-slate-900 px-3 py-1.5 text-xs font-medium text-white disabled:cursor-not-allowed disabled:border-slate-200 disabled:bg-slate-200 disabled:text-slate-500"
          >
            Commit Decision
          </button>
        )}
        {onRefreshPacket && (
          <button
            type="button"
            onClick={() => onRefreshPacket(preview.caseId)}
            className="rounded border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-800 hover:bg-slate-50"
          >
            Refresh Packet
          </button>
        )}
      </div>
    </section>
  );
};
