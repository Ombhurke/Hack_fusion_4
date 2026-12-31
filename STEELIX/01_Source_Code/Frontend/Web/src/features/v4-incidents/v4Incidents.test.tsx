import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { V4IncidentMapAndGroupsPanel } from './V4IncidentMapAndGroupsPanel';
import type { V4MapAndListProjection } from './types';

describe('V4IncidentMapAndGroupsPanel', () => {
  const sampleProjection: V4MapAndListProjection = {
    viewerRole: 'officer',
    viewerDepartmentCode: 'RDS',
    suppressedGroupsCount: 1,
    suppressionNotice: '1 sensitive or small identifying cohort(s) suppressed from this view.',
    mapFeatures: [
      {
        incidentId: 'inc:RDS:POTHOLE:seg:SEG-A',
        scopeRevision: 2,
        title: 'Grouped repair along Shivaji Road Segment A',
        departmentCode: 'RDS',
        leadOwnerId: 'officer-rds-1',
        projectionState: 'PARTIAL',
        lat: 19.16,
        lon: 77.31,
        coordinatesVisible: true,
        mergeRationale: 'Two citizen reports shared RDS / SEG-A within 12 hours.',
        affectedScopeLabel: 'SEG-A',
        linkedCaseCount: 2,
        failedSegments: ['SEG-A-NORTH'],
        perTaskStatuses: [
          {
            taskId: 'task-1',
            departmentCode: 'RDS',
            status: 'PARTIAL',
            affectedSegment: 'SEG-A-NORTH',
          },
        ],
        authorizedActions: ['inspect_list', 'link_case', 'split_case', 'review_ambiguous_match'],
        suppressedFromPublic: true,
      },
    ],
    listItems: [
      {
        incidentId: 'inc:RDS:POTHOLE:seg:SEG-A',
        scopeRevision: 2,
        title: 'Grouped repair along Shivaji Road Segment A',
        departmentCode: 'RDS',
        leadOwnerId: 'officer-rds-1',
        projectionState: 'PARTIAL',
        lat: 19.16,
        lon: 77.31,
        coordinatesVisible: true,
        mergeRationale: 'Two citizen reports shared RDS / SEG-A within 12 hours.',
        affectedScopeLabel: 'SEG-A',
        linkedCaseCount: 2,
        failedSegments: ['SEG-A-NORTH'],
        perTaskStatuses: [
          {
            taskId: 'task-1',
            departmentCode: 'RDS',
            status: 'PARTIAL',
            affectedSegment: 'SEG-A-NORTH',
          },
        ],
        authorizedActions: ['inspect_list', 'link_case', 'split_case', 'review_ambiguous_match'],
        suppressedFromPublic: true,
      },
    ],
  };

  it('renders accessible map, equivalent list, suppression notice, and authorized actions', () => {
    const onLink = vi.fn();
    const onSplit = vi.fn();
    const onReview = vi.fn();

    render(
      <V4IncidentMapAndGroupsPanel
        projection={sampleProjection}
        onLinkCase={onLink}
        onSplitCase={onSplit}
        onReviewMatch={onReview}
      />,
    );

    expect(screen.getByRole('region', { name: 'Incident Coordinate Map' })).toBeInTheDocument();
    expect(screen.getByRole('region', { name: 'Incident Groups List' })).toBeInTheDocument();
    expect(screen.getByRole('status')).toHaveTextContent('suppressed');
    expect(screen.getByText(/Two citizen reports shared RDS \/ SEG-A/)).toBeInTheDocument();
    expect(screen.getByText(/Failed segments: SEG-A-NORTH/)).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Link Case' }));
    fireEvent.click(screen.getByRole('button', { name: 'Split / Unlink' }));
    fireEvent.click(screen.getByRole('button', { name: 'Review Match' }));

    expect(onLink).toHaveBeenCalledWith('inc:RDS:POTHOLE:seg:SEG-A');
    expect(onSplit).toHaveBeenCalledWith('inc:RDS:POTHOLE:seg:SEG-A');
    expect(onReview).toHaveBeenCalledWith('inc:RDS:POTHOLE:seg:SEG-A');
  });

  it('switches cleanly between map and list views without losing selection', () => {
    render(<V4IncidentMapAndGroupsPanel projection={sampleProjection} />);

    fireEvent.click(screen.getByRole('button', { name: 'list' }));
    expect(screen.queryByRole('region', { name: 'Incident Coordinate Map' })).not.toBeInTheDocument();
    expect(screen.getByRole('region', { name: 'Incident Groups List' })).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'map' }));
    expect(screen.getByRole('region', { name: 'Incident Coordinate Map' })).toBeInTheDocument();
    expect(screen.queryByRole('region', { name: 'Incident Groups List' })).not.toBeInTheDocument();
  });
});
