import React, { useState } from 'react';
import type { V4WorkOrderTaskView } from './types';

export interface V4WorkOrdersPanelProps {
  planId: string;
  planRevision: number;
  tasks: V4WorkOrderTaskView[];
  viewerRole: 'officer' | 'admin' | 'citizen';
  onApproveDispatch?: (taskId: string) => void;
  onManualComplete?: (taskId: string) => void;
  onRequestRework?: (taskId: string) => void;
  onCancelTask?: (taskId: string) => void;
}

export const V4WorkOrdersPanel: React.FC<V4WorkOrdersPanelProps> = ({
  planId,
  planRevision,
  tasks,
  viewerRole,
  onApproveDispatch,
  onManualComplete,
  onRequestRework,
  onCancelTask,
}) => {
  const [activeTab, setActiveTab] = useState<'fieldwork' | 'communications'>('fieldwork');
  const canMutate = viewerRole === 'officer' || viewerRole === 'admin';

  return (
    <section
      aria-label="Fieldwork Tasks and Communications"
      className="space-y-4 rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface)] p-4 shadow-sm"
    >
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--ls-divider)] pb-3">
        <div>
          <h2 className="text-base font-semibold text-[var(--ls-heading)]">
            Work Order Plan {planId} (rev {planRevision})
          </h2>
          <p className="text-xs text-[var(--ls-ink-secondary)]">{tasks.length} dependency task(s)</p>
        </div>

        <div role="tablist" aria-label="Work Order Views" className="inline-flex rounded border border-[var(--ls-border)]">
          {(['fieldwork', 'communications'] as const).map((tab) => (
            <button
              key={tab}
              type="button"
              role="tab"
              aria-selected={activeTab === tab}
              onClick={() => setActiveTab(tab)}
              className={`px-3 py-1.5 text-xs font-medium capitalize focus:outline-none focus:ring-2 focus:ring-sky-600 ${
                activeTab === tab ? 'bg-[var(--ls-brand)] text-[var(--ls-on-brand)]' : 'bg-[var(--ls-surface)] text-[var(--ls-ink-secondary)] hover:bg-[var(--ls-surface-subtle)]'
              }`}
            >
              {tab}
            </button>
          ))}
        </div>
      </div>

      {activeTab === 'fieldwork' ? (
        <div role="tabpanel" aria-label="Fieldwork View" className="space-y-3">
          {tasks.map((task) => {
            const hasBlockers = task.blockerReasons.length > 0;
            return (
              <article key={task.workOrderId} className="rounded-md border border-[var(--ls-border)] p-3">
                <div className="flex flex-wrap items-start justify-between gap-2">
                  <div>
                    <h3 className="text-sm font-semibold text-[var(--ls-heading)]">
                      {task.title} ({task.taskId} • r{task.taskRevision})
                    </h3>
                    <p className="text-xs text-[var(--ls-ink-secondary)]">
                      Owner: {task.owningOfficerId} • Responsible:{' '}
                      {task.responsiblePartyId ?? 'Unassigned'} • Due: {task.dueAt}
                    </p>
                  </div>
                  <span className="rounded border border-[var(--ls-border-strong)] bg-[var(--ls-surface-subtle)] px-2 py-0.5 text-[11px] font-semibold text-[var(--ls-ink)]">
                    {task.status}
                  </span>
                </div>

                {task.dependsOnTaskIds.length > 0 && (
                  <p className="mt-1 text-xs text-[var(--ls-ink-secondary)]">
                    Depends on: {task.dependsOnTaskIds.join(', ')}
                  </p>
                )}

                {hasBlockers && (
                  <div role="alert" className="mt-2 rounded bg-[var(--ls-state-danger-bg)] px-2.5 py-1.5 text-xs text-[var(--ls-state-danger-fg)]">
                    Blocked: {task.blockerReasons.join(' | ')}
                  </div>
                )}

                <div className="mt-2 flex flex-wrap gap-3 text-[11px] text-[var(--ls-ink-secondary)]">
                  <span>Rubric: {task.rubricId}</span>
                  <span>Proof refs: {task.evidenceRefs.length}</span>
                  {task.milestones.acceptedAt && <span>Accepted: {task.milestones.acceptedAt}</span>}
                  {task.milestones.promisedCompletionAt && (
                    <span>Promised: {task.milestones.promisedCompletionAt}</span>
                  )}
                  {task.milestones.actualCompletedAt && (
                    <span>Completed: {task.milestones.actualCompletedAt}</span>
                  )}
                </div>

                {canMutate && (
                  <div className="mt-3 flex flex-wrap gap-2">
                    {onApproveDispatch && !hasBlockers && (
                      <button
                        type="button"
                        onClick={() => onApproveDispatch(task.taskId)}
                        className="rounded border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-2.5 py-1 text-xs font-medium text-[var(--ls-ink)] hover:bg-[var(--ls-surface-subtle)]"
                      >
                        Approve &amp; Dispatch
                      </button>
                    )}
                    {onManualComplete && !hasBlockers && (
                      <button
                        type="button"
                        onClick={() => onManualComplete(task.taskId)}
                        className="rounded border border-[var(--ls-state-success-border)] bg-[var(--ls-state-success-bg)] px-2.5 py-1 text-xs font-medium text-[var(--ls-state-success-fg)] hover:bg-[var(--ls-state-success-bg)]"
                      >
                        Complete Manually
                      </button>
                    )}
                    {onRequestRework && (
                      <button
                        type="button"
                        onClick={() => onRequestRework(task.taskId)}
                        className="rounded border border-[var(--ls-state-warning-border)] bg-[var(--ls-state-warning-bg)] px-2.5 py-1 text-xs font-medium text-[var(--ls-state-warning-fg)] hover:bg-[var(--ls-state-warning-bg)]"
                      >
                        Request Rework
                      </button>
                    )}
                    {onCancelTask && (
                      <button
                        type="button"
                        onClick={() => onCancelTask(task.taskId)}
                        className="rounded border border-[var(--ls-state-danger-border)] bg-[var(--ls-state-danger-bg)] px-2.5 py-1 text-xs font-medium text-[var(--ls-state-danger-fg)] hover:bg-[var(--ls-state-danger-bg)]"
                      >
                        Cancel Task
                      </button>
                    )}
                  </div>
                )}
              </article>
            );
          })}
        </div>
      ) : (
        <div role="tabpanel" aria-label="Communications View" className="space-y-3">
          {tasks.map((task) => (
            <div key={task.workOrderId} className="rounded-md border border-[var(--ls-border)] p-3 text-xs">
              <div className="flex items-center justify-between">
                <span className="font-semibold text-[var(--ls-heading)]">
                  {task.taskId} — Message Version:{' '}
                  {task.reviewedMessageVersion ?? 'Not approved'}
                </span>
                <span className="text-[var(--ls-ink-secondary)]">
                  Dedup key: {task.dispatchDedupKey ?? 'N/A'}
                </span>
              </div>
              <p className="mt-1 text-[var(--ls-ink-secondary)]">
                Receipt: {task.milestones.receiptAt ?? 'Pending'} • Accepted:{' '}
                {task.milestones.acceptedAt ?? 'Pending'}
              </p>
              <ul className="mt-2 list-disc pl-5 text-[var(--ls-ink-secondary)]">
                {task.history.map((ev, idx) => (
                  <li key={`${ev.eventKind}-${idx}`}>
                    {ev.occurredAt} [{ev.actorId}] {ev.eventKind}: {ev.note}
                  </li>
                ))}
              </ul>
            </div>
          ))}
        </div>
      )}
    </section>
  );
};
