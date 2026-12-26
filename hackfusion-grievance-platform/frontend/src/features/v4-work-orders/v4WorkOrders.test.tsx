import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { V4WorkOrdersPanel } from './V4WorkOrdersPanel';
import type { V4WorkOrderTaskView } from './types';

describe('V4WorkOrdersPanel', () => {
  const tasks: V4WorkOrderTaskView[] = [
    {
      workOrderId: 'wo-1',
      taskId: 'pressure_test',
      title: 'Pressure Test Pipeline',
      workCode: 'PRESSURE_TEST',
      owningOfficerId: 'officer-wtr-1',
      responsiblePartyId: 'SIM-D002-01',
      rubricId: 'rubric:wtr:v1',
      dueAt: '2026-12-28T10:00:00Z',
      taskRevision: 2,
      dependsOnTaskIds: ['pipe_repair'],
      status: 'FAILED',
      milestones: { receiptAt: '2026-12-25T10:00:00Z' },
      officerReviewed: false,
      reviewedMessageVersion: 'msg-v1',
      dispatchDedupKey: 'inc:wtr-1:PRESSURE_TEST',
      blockerReasons: [],
      evidenceRefs: ['ev-pressure-log-1'],
      history: [
        {
          eventKind: 'task.fail_check',
          actorId: 'officer-wtr-1',
          note: 'Pressure dropped below 2.5 bar',
          occurredAt: '2026-12-26T10:00:00Z',
        },
      ],
    },
    {
      workOrderId: 'wo-2',
      taskId: 'clearance_resurface',
      title: 'Clearance & Resurface Road',
      workCode: 'RESURFACE',
      owningOfficerId: 'officer-rds-1',
      responsiblePartyId: null,
      rubricId: 'rubric:rds:v1',
      dueAt: '2026-12-29T10:00:00Z',
      taskRevision: 1,
      dependsOnTaskIds: ['pressure_test'],
      status: 'BLOCKED',
      milestones: {},
      officerReviewed: false,
      blockerReasons: ['PREREQUISITE_INVALIDATED:pressure_test:FAILED'],
      evidenceRefs: [],
      history: [],
    },
  ];

  it('renders Fieldwork blockers & role actions and toggles to Communications event history', () => {
    const onRework = vi.fn();
    render(
      <V4WorkOrdersPanel
        planId="plan-pipe-1"
        planRevision={3}
        tasks={tasks}
        viewerRole="officer"
        onRequestRework={onRework}
      />,
    );

    expect(screen.getByRole('alert')).toHaveTextContent(
      'PREREQUISITE_INVALIDATED:pressure_test:FAILED',
    );
    fireEvent.click(screen.getAllByRole('button', { name: 'Request Rework' })[0]);
    expect(onRework).toHaveBeenCalledWith('pressure_test');

    fireEvent.click(screen.getByRole('tab', { name: 'communications' }));
    expect(screen.getByRole('tabpanel', { name: 'Communications View' })).toBeInTheDocument();
    expect(screen.getByText(/Pressure dropped below 2.5 bar/)).toBeInTheDocument();
    expect(screen.getByText(/inc:wtr-1:PRESSURE_TEST/)).toBeInTheDocument();
  });
});
