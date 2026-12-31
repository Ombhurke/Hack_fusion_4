import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { V4DecisionPanel } from './V4DecisionPanel';

describe('V4DecisionPanel', () => {
  it('displays blockers clearly and keeps Commit disabled when held under R07/R03', () => {
    const onCommit = vi.fn();
    render(
      <V4DecisionPanel
        preview={{
          caseId: 'case-101',
          epoch: 2,
          packetId: 'pkt-101',
          packetVersion: 1,
          packetDigest: 'abcdef1234567890abcdef',
          controllingRuleId: 'R03',
          recommendedStatus: 'HELD',
          canAutoResolveDigital: false,
          canCommitPhysical: false,
          blockers: [
            {
              ruleId: 'R03',
              blockerCode: 'MANDATORY_TASK_INCOMPLETE',
              explanation: '1 mandatory field task remains incomplete.',
              requiredFact: 'mandatory_tasks_completed',
              wayOut: 'Complete remaining mandatory field task(s).',
            },
          ],
          evidenceRefs: ['ev-proof-1'],
        }}
        onCommitDecision={onCommit}
      />,
    );

    expect(screen.getByText('R03')).toBeInTheDocument();
    expect(screen.getByRole('alert')).toHaveTextContent('MANDATORY_TASK_INCOMPLETE');
    expect(screen.getByRole('button', { name: 'Commit Decision' })).toBeDisabled();
  });

  it('never preselects human approval and requires explicit check before committing R09 physical work', () => {
    const onCommit = vi.fn();
    render(
      <V4DecisionPanel
        preview={{
          caseId: 'case-102',
          epoch: 3,
          packetId: 'pkt-102',
          packetVersion: 2,
          packetDigest: '1234567890abcdef123456',
          controllingRuleId: 'R09',
          recommendedStatus: 'RESOLVED',
          canAutoResolveDigital: false,
          canCommitPhysical: true,
          blockers: [],
          evidenceRefs: ['ev-proof-9', 'c4:v2'],
          r07EvidenceVersion: 2,
          retainedTimeoutReceipt: 'timeout_rcpt_v2_99',
        }}
        onCommitDecision={onCommit}
      />,
    );

    const checkbox = screen.getByLabelText('Explicit Human Approval Confirmation');
    const commitBtn = screen.getByRole('button', { name: 'Commit Decision' });
    expect(checkbox).not.toBeChecked();
    expect(commitBtn).toBeDisabled();
    expect(screen.getByText(/timeout_rcpt_v2_99/)).toBeInTheDocument();

    fireEvent.click(checkbox);
    fireEvent.change(screen.getByLabelText('Decision Rationale'), {
      target: { value: 'Verified completion photo and citizen feedback.' },
    });
    expect(commitBtn).toBeEnabled();
    fireEvent.click(commitBtn);

    expect(onCommit).toHaveBeenCalledWith({
      packetId: 'pkt-102',
      packetVersion: 2,
      packetDigest: '1234567890abcdef123456',
      explicitHumanApproval: true,
      rationale: 'Verified completion photo and citizen feedback.',
    });
  });
});
