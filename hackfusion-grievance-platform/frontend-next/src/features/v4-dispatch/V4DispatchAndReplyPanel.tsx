'use client'
import React from 'react';
import type { V4DispatchView, V4EscalationView, V4ReplyView } from './types';

export interface V4DispatchAndReplyPanelProps {
  dispatch: V4DispatchView;
  replies: V4ReplyView[];
  escalations: V4EscalationView[];
  onLogManualSend?: (dispatchId: string) => void;
  onReconcileUncertain?: (dispatchId: string) => void;
}

export const V4DispatchAndReplyPanel: React.FC<V4DispatchAndReplyPanelProps> = ({
  dispatch,
  replies,
  escalations,
  onLogManualSend,
  onReconcileUncertain,
}) => {
  return (
    <section
      aria-label="Fieldwork Dispatch and Replies"
      className="space-y-4 rounded-lg border border-slate-200 bg-white p-4 shadow-sm"
    >
      <div className="flex flex-wrap items-start justify-between gap-2 border-b border-slate-100 pb-3">
        <div>
          <h2 className="text-base font-semibold text-slate-900">
            Dispatch {dispatch.workOrderId} ({dispatch.sendMode})
          </h2>
          <p className="text-xs text-slate-600">
            Recipient: {dispatch.recipientEmail} ({dispatch.contactVersion}) • Digest:{' '}
            {dispatch.messageDigest.slice(0, 12)}…
          </p>
        </div>
        <span className="rounded border border-slate-300 bg-slate-50 px-2 py-0.5 text-xs font-semibold text-slate-800">
          {dispatch.sendStatus}
        </span>
      </div>

      {dispatch.statusNote && (
        <p role="status" className="rounded bg-slate-50 p-2 text-xs text-slate-700">
          {dispatch.statusNote}
        </p>
      )}

      <div className="grid gap-2 text-xs text-slate-700 sm:grid-cols-3">
        <div>Ack due: {dispatch.ackDueAt ?? 'Not set'}</div>
        <div>Commitment due: {dispatch.commitmentDueAt ?? 'Not set'}</div>
        <div>
          Reminders: {dispatch.reminderCount}/{dispatch.maxReminders}
        </div>
      </div>

      <div className="flex flex-wrap gap-2">
        {dispatch.sendStatus === 'MANUAL_COPY' && onLogManualSend && (
          <button
            type="button"
            onClick={() => onLogManualSend(dispatch.dispatchId)}
            className="rounded border border-slate-300 bg-white px-2.5 py-1 text-xs font-medium text-slate-800 hover:bg-slate-50"
          >
            Log Manual Send
          </button>
        )}
        {dispatch.sendStatus === 'UNCERTAIN' && onReconcileUncertain && (
          <button
            type="button"
            onClick={() => onReconcileUncertain(dispatch.dispatchId)}
            className="rounded border border-amber-400 bg-amber-50 px-2.5 py-1 text-xs font-medium text-amber-900 hover:bg-amber-100"
          >
            Reconcile Uncertain Send
          </button>
        )}
      </div>

      <div role="region" aria-label="Inbound Reply Audit" className="space-y-2">
        <h3 className="text-xs font-semibold uppercase tracking-wide text-slate-700">
          Replies &amp; Proof Intake ({replies.length})
        </h3>
        {replies.map((rep, idx) => (
          <div key={idx} className="rounded border border-slate-200 p-2.5 text-xs">
            <div className="flex items-center justify-between">
              <span className="font-medium text-slate-900">
                {rep.correlationStatus}
                {rep.replyCategory ? ` (${rep.replyCategory})` : ''}
              </span>
              {rep.completionRequiresProof && (
                <span className="rounded bg-amber-100 px-1.5 py-0.5 text-[11px] font-semibold text-amber-900">
                  Proof Required
                </span>
              )}
              {rep.quarantineReason && (
                <span className="rounded bg-rose-100 px-1.5 py-0.5 text-[11px] font-semibold text-rose-800">
                  Quarantined: {rep.quarantineReason}
                </span>
              )}
            </div>
            <p className="mt-1 text-slate-600">{rep.sanitizedSummary}</p>
          </div>
        ))}
      </div>

      {escalations.length > 0 && (
        <div role="alert" className="space-y-1 rounded border border-rose-200 bg-rose-50 p-3 text-xs text-rose-900">
          <p className="font-semibold">Accountable Escalations ({escalations.length})</p>
          {escalations.map((esc) => (
            <p key={esc.escalationId}>
              {esc.reasonCode} • Owner: {esc.ownerId} • Due: {esc.dueAt}
            </p>
          ))}
        </div>
      )}
    </section>
  );
};
