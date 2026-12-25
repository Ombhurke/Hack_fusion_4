import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { V4DirectoryReviewAndEligibilityPanel } from './V4DirectoryReviewAndEligibilityPanel';

describe('V4DirectoryReviewAndEligibilityPanel', () => {
  it('renders batch review diff, eligibility cards with expiry, exclusions, and manual routing', () => {
    const onPublish = vi.fn();
    const onSelect = vi.fn();

    render(
      <V4DirectoryReviewAndEligibilityPanel
        stagedBatch={{
          directoryVersion: 'dir-2026-12',
          departmentScope: 'D001',
          environmentScope: 'staging',
          status: 'STAGED',
          rowCount: 18,
          validCount: 18,
          errorCount: 0,
          sharedEmailWarnings: [],
          diff: {
            additions: ['SIM-D001-01'],
            coverageChanges: [],
            contactChanges: [],
            missingRows: ['SIM-D001-09'],
            expiringSoon: ['SIM-D001-05'],
            requiresMissingRowDecision: true,
          },
        }}
        eligibleCards={[
          {
            contractorId: 'SIM-D001-01',
            contractId: 'CT-SIM-D001-01',
            fullName: 'Demo desk 1',
            designation: 'Duty officer',
            fieldTeam: 'Sim Roads 1',
            equipment: 'Roller',
            ownerId: 'SIM-D001',
            authorityRef: 'AUTH-D001',
            contactVersion: 'V1',
            directoryVersion: 'dir-2026-12',
            validTo: '2027-12-31',
            availability: 'AVAILABLE',
            spareCapacity: 7,
            workloadAsOf: '2026-12-25',
            maskedEmail: 'si******@example.invalid',
            isInternalCrew: false,
            rankingTieBreakNote: 'spare=7 authority=AUTH-D001',
          },
        ]}
        exclusions={[
          {
            contractorId: 'SIM-D001-05',
            contractId: 'CT-SIM-D001-05',
            directoryVersion: 'dir-2026-12',
            reasonCodes: ['CONTRACT_EXPIRED'],
          },
        ]}
        manualRoutingTask={null}
        canPublishDirectory
        canSelectContractor
        onPublishBatch={onPublish}
        onSelectContractor={onSelect}
      />,
    );

    expect(screen.getByRole('alert')).toHaveTextContent('missing row(s)');
    expect(screen.getByText(/Sim Roads 1 \(SIM-D001-01\)/)).toBeInTheDocument();
    expect(screen.getByText('2027-12-31')).toBeInTheDocument();
    expect(screen.getByText(/CONTRACT_EXPIRED/)).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: /Approve & Publish Version/i }));
    expect(onPublish).toHaveBeenCalledWith('dir-2026-12');

    fireEvent.click(screen.getByRole('button', { name: 'Select SIM-D001-01' }));
    expect(onSelect).toHaveBeenCalledWith('SIM-D001-01', 'V1');
  });
});
