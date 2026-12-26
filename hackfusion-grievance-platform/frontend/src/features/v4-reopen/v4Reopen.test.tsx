import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { V4ReopenAndReassignmentPanel } from './V4ReopenAndReassignmentPanel';

describe('V4ReopenAndReassignmentPanel', () => {
  it('renders epoch increment, preserved age, exclusions, and supervisor escalation', () => {
    const onConsult = vi.fn();
    const onEscalate = vi.fn();

    render(
      <V4ReopenAndReassignmentPanel
        assignment={{
          caseId: 'case-a09-1',
          policyProfile: 'contest',
          outcome: 'ESCALATED_UNSTAFFED_QUEUE',
          priorEpoch: 1,
          newEpoch: 2,
          preservedOriginalCreatedAt: '2026-12-10T09:00:00Z',
          preservedAttemptCount: 2,
          assignedOwnerId: null,
          priorOwnerId: 'officer-old',
          priorOwnerExcluded: true,
          escalatedSupervisorQueue: 'supervisor-queue:roads:ward-2',
          cancelledTimerIds: ['timer-1'],
          cancelledWorkOrderIds: ['wo-1'],
          freshConsultationPossible: true,
          requiresIndependentReview: false,
          rationale: 'No active unconflicted officer available in scope.',
          excludedCandidates: [
            { officerId: 'officer-exp', reason: 'EXPIRED_TARGET' },
            { officerId: 'officer-old', reason: 'CONFLICTED_OWNER' },
          ],
        }}
        onStartFreshConsultation={onConsult}
        onEscalateSupervisor={onEscalate}
      />,
    );

    expect(screen.getByText('ESCALATED_UNSTAFFED_QUEUE')).toBeInTheDocument();
    expect(screen.getByText(/EXPIRED_TARGET/)).toBeInTheDocument();
    expect(screen.getByText(/CONFLICTED_OWNER/)).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Start Fresh Consultation Round' }));
    expect(onConsult).toHaveBeenCalledWith('case-a09-1', 2);

    fireEvent.click(screen.getByRole('button', { name: 'Open Supervisor Queue' }));
    expect(onEscalate).toHaveBeenCalledWith('case-a09-1', 'supervisor-queue:roads:ward-2');
  });
});
