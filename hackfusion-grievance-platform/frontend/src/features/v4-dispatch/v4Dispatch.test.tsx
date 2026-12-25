import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { V4DispatchAndReplyPanel } from './V4DispatchAndReplyPanel';

describe('V4DispatchAndReplyPanel', () => {
  it('renders honest UNCERTAIN state, proof requirement, quarantine, and escalation', () => {
    const onReconcile = vi.fn();

    render(
      <V4DispatchAndReplyPanel
        dispatch={{
          dispatchId: 'disp-0001',
          workOrderId: 'wo-1',
          taskId: 'repair-1',
          responsiblePartyId: 'SIM-D001-01',
          recipientEmail: 'sim-d001-01@example.invalid',
          contactVersion: 'V1',
          messageVersion: 'msg-v1',
          messageDigest: 'abcdef1234567890abcdef',
          sendMode: 'SANDBOX',
          sendStatus: 'UNCERTAIN',
          ackDueAt: '2026-12-26T10:00:00Z',
          commitmentDueAt: '2026-12-28T10:00:00Z',
          reminderCount: 1,
          maxReminders: 2,
          statusNote: 'Provider outcome UNCERTAIN; automatic retries blocked pending reconciliation.',
        }}
        replies={[
          {
            correlationStatus: 'MATCHED',
            replyCategory: 'completed',
            sanitizedSummary: 'Completion claimed without valid B02 proof.',
            proofVerified: false,
            completionRequiresProof: true,
          },
          {
            correlationStatus: 'QUARANTINED',
            quarantineReason: 'wrong_sender',
            sanitizedSummary: 'Wrong sender quarantined.',
            proofVerified: false,
            completionRequiresProof: false,
          },
        ]}
        escalations={[
          {
            escalationId: 'esc-1',
            reasonCode: 'EMAIL_BOUNCED',
            ownerId: 'supervisor-1',
            dueAt: '2026-12-26T14:00:00Z',
            status: 'OPEN',
          },
        ]}
        onReconcileUncertain={onReconcile}
      />,
    );

    expect(screen.getByText('UNCERTAIN')).toBeInTheDocument();
    expect(screen.getByText('Proof Required')).toBeInTheDocument();
    expect(screen.getByText(/Quarantined: wrong_sender/)).toBeInTheDocument();
    expect(screen.getByRole('alert')).toHaveTextContent('EMAIL_BOUNCED');

    fireEvent.click(screen.getByRole('button', { name: 'Reconcile Uncertain Send' }));
    expect(onReconcile).toHaveBeenCalledWith('disp-0001');
  });
});
