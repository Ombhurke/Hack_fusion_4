'use client'
import React from 'react';
import type { V4ReopenAssignmentView } from './types';

export interface V4ReopenAndReassignmentPanelProps {
  assignment: V4ReopenAssignmentView;
  onStartFreshConsultation?: (caseId: string, epoch: number) => void;
  onEscalateSupervisor?: (caseId: string, queueName: string) => void;
}

export const V4ReopenAndReassignmentPanel: React.FC<V4ReopenAndReassignmentPanelProps> = ({
  assignment,
  onStartFreshConsultation,
  onEscalateSupervisor,
}) => {
  return (
    <section
      aria-label="Dispute Reopen and Reassignment Panel"
      className="space-y-4 rounded-lg border border-slate-200 bg-white p-4 shadow-sm"
    >
      <div className="flex flex-wrap items-start justify-between gap-2 border-b border-slate-100 pb-3">
        <div>
          <h2 className="text-base font-semibold text-slate-900">
            Case {assignment.caseId} — Policy: {assignment.policyProfile.toUpperCase()}
          </h2>
          <p className="text-xs text-slate-600">
            Epoch {assignment.priorEpoch} &rarr; {assignment.newEpoch} • Original age preserved:{' '}
            {assignment.preservedOriginalCreatedAt} • Attempts: {assignment.preservedAttemptCount}
          </p>
        </div>
        <span className="rounded border border-slate-300 bg-slate-100 px-2 py-0.5 text-xs font-semibold text-slate-900">
          {assignment.outcome}
        </span>
      </div>

      <div className="rounded border border-slate-200 bg-slate-50 p-3 text-xs text-slate-800">
        <div className="font-semibold">
          {assignment.assignedOwnerId
            ? `Assigned Owner: ${assignment.assignedOwnerId}`
            : `Escalated Review Queue: ${assignment.escalatedSupervisorQueue ?? 'Unassigned'}`}
        </div>
        <p className="mt-1 text-slate-700">{assignment.rationale}</p>
        {assignment.priorOwnerExcluded && assignment.priorOwnerId && (
          <p className="mt-1 text-amber-800">
            Prior owner {assignment.priorOwnerId} excluded from re-assignment.
          </p>
        )}
      </div>

      {(assignment.cancelledTimerIds.length > 0 || assignment.cancelledWorkOrderIds.length > 0) && (
        <div className="text-xs text-slate-600">
          Cancelled prior artifacts: timers ({assignment.cancelledTimerIds.length}), work orders (
          {assignment.cancelledWorkOrderIds.length})
        </div>
      )}

      {assignment.excludedCandidates.length > 0 && (
        <div role="region" aria-label="Excluded Roster Candidates" className="space-y-1 text-xs">
          <div className="font-semibold text-slate-700">Excluded Candidates</div>
          {assignment.excludedCandidates.map((item) => (
            <div
              key={item.officerId}
              className="flex items-center justify-between rounded border border-slate-200 px-2 py-1"
            >
              <span>{item.officerId}</span>
              <span className="text-slate-600">{item.reason}</span>
            </div>
          ))}
        </div>
      )}

      {assignment.requiresIndependentReview && (
        <div role="alert" className="rounded border border-rose-200 bg-rose-50 p-2.5 text-xs">
          Independent review required (repeated failure or municipal policy safeguard).
        </div>
      )}

      <div className="flex flex-wrap gap-2">
        {assignment.freshConsultationPossible && onStartFreshConsultation && (
          <button
            type="button"
            onClick={() => onStartFreshConsultation(assignment.caseId, assignment.newEpoch)}
            className="rounded border border-slate-900 bg-slate-900 px-3 py-1.5 text-xs font-medium text-white"
          >
            Start Fresh Consultation Round
          </button>
        )}
        {assignment.escalatedSupervisorQueue && onEscalateSupervisor && (
          <button
            type="button"
            onClick={() =>
              onEscalateSupervisor(assignment.caseId, assignment.escalatedSupervisorQueue ?? '')
            }
            className="rounded border border-amber-400 bg-amber-50 px-3 py-1.5 text-xs font-medium text-amber-900"
          >
            Open Escalated Queue
          </button>
        )}
      </div>
    </section>
  );
};
