import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { MultiAgentGraphView } from './components/MultiAgentGraphView'

describe('MultiAgentGraphView interactive canvas (WP3)', () => {
  it('supports zoom controls, fit-to-view, expand/collapse, and node selection', () => {
    render(
      <MultiAgentGraphView
        assignments={[
          {
            id: 'root-1',
            parent_id: null,
            assignment_kind: 'supervisor_root',
            grievance_id: 'g-1',
            tracking_ref: 'LS-2026-W9',
            target_department_id: 'd-2',
            target_department_code: 'D002',
            target_department_name: 'Water Supply Department',
            work_item_id: null,
            status: 'completed',
            outcome: 'done',
            brief: 'Coordinate water leak near school',
            result_summary: 'Coordinated D002 and D001.',
            allowed_scope: {},
            created_at: '2026-12-22T06:00:00Z',
            updated_at: '2026-12-22T06:01:00Z',
          } as never,
          {
            id: 'child-1',
            parent_id: 'root-1',
            assignment_kind: 'department_work',
            grievance_id: 'g-1',
            tracking_ref: 'LS-2026-W9',
            target_department_id: 'd-1',
            target_department_code: 'D001',
            target_department_name: 'Public Works Department',
            work_item_id: null,
            status: 'running',
            outcome: null,
            brief: 'Inspect damaged road shoulder',
            result_summary: null,
            allowed_scope: {},
            created_at: '2026-12-22T06:00:30Z',
            updated_at: '2026-12-22T06:01:00Z',
          } as never,
        ]}
        workItems={[]}
      />,
    )

    // Zoom controls
    expect(screen.getByText(/100%/i)).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Zoom in graph' }))
    expect(screen.getByText(/110%/i)).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Fit' }))
    expect(screen.getByText(/100%/i)).toBeInTheDocument()

    // Collapse & expand child branch
    expect(screen.getByText('Public Works Department')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Collapse' }))
    expect(screen.queryByText('Public Works Department')).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: /Expand \(1\)/i }))
    expect(screen.getByText('Public Works Department')).toBeInTheDocument()

    // Selecting node populates inspector
    fireEvent.click(screen.getByText('Public Works Department'))
    const inspector = screen.getByRole('complementary')
    expect(inspector).toHaveTextContent(/Inspect damaged road shoulder/i)
  })
})
