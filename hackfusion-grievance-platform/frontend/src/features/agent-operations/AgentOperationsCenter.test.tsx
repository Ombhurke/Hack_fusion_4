import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { AgentTimelineAndReplay } from './components/AgentTimelineAndReplay'
import { AiInvestigationPanel } from './components/AiInvestigationPanel'
import { DistrictIntelligencePanel } from './components/DistrictIntelligencePanel'
import { SafePlaygroundPanel } from './components/SafePlaygroundPanel'
import { MultiAgentGraphView } from './components/MultiAgentGraphView'
import type { AiTaskAssignmentRecord } from '../department-ai/types'

afterEach(cleanup)

describe('Agent Operations Center components (D1 Batch A)', () => {
  it('renders empty state cleanly for MultiAgentGraphView', () => {
    render(<MultiAgentGraphView assignments={[]} workItems={[]} />)
    expect(screen.getByText(/No multi-agent execution graphs recorded yet/i)).toBeInTheDocument()
  })

  it('renders parent/child graph nodes and opens Node Inspector on click', () => {
    const now = '2026-12-22T01:00:00Z'
    const base: AiTaskAssignmentRecord = {
      id: 'root-1',
      root_id: 'root-1',
      parent_id: null,
      depth: 0,
      assignment_kind: 'supervisor_root',
      grievance_id: 'g-1',
      tracking_ref: 'LS-2026-CASE',
      work_item_id: null,
      requester_user_id: 'u-1',
      requester_role: 'supervisor',
      requester_department_id: null,
      target_department_id: 'd-water',
      target_department_code: 'D002',
      target_department_name: 'Water Supply Department',
      target_jurisdiction_id: null,
      target_department_agent_id: null,
      pinned_revision_id: null,
      pinned_revision_number: 1,
      workflow_run_id: 'wf-1',
      workflow_job_id: null,
      employee_run_id: null,
      correlation_id: 'corr-1',
      idempotency_key: 'k-root',
      brief: 'Burst pipeline damaging school road',
      allowed_scope: {},
      status: 'completed',
      outcome: 'done',
      outcome_detail: null,
      result_summary: 'Coordinated D002 and D001.',
      executions: 1,
      restarts: 0,
      max_depth: 2,
      max_children: 4,
      max_steps: 8,
      max_tool_calls: 12,
      timeout_seconds: 45,
      children_spawned: 1,
      started_at: now,
      last_activity_at: now,
      finished_at: now,
      created_at: now,
      updated_at: now,
    }
    const child: AiTaskAssignmentRecord = {
      ...base,
      id: 'child-1',
      parent_id: 'root-1',
      depth: 1,
      assignment_kind: 'department_work',
      target_department_id: 'd-roads',
      target_department_code: 'D001',
      target_department_name: 'Public Works Department',
      brief: 'Assess asphalt damage',
      result_summary: 'Patch recommended after D002 shuts valve.',
      children_spawned: 0,
    }
    render(<MultiAgentGraphView assignments={[base, child]} workItems={[]} />)
    fireEvent.click(screen.getByText(/Public Works Department/i))
    const inspector = screen.getByRole('complementary')
    expect(inspector).toHaveTextContent(/Assess asphalt damage/i)
    expect(inspector).toHaveTextContent(/Patch recommended after D002 shuts valve/i)
  })

  it('steps through recorded events in read-only replay without side effects', () => {
    const fetchSpy = vi.spyOn(globalThis, 'fetch')
    const onActive = vi.fn()
    render(
      <AgentTimelineAndReplay
        onActiveEventChange={onActive}
        events={[
          {
            seq_id: 1,
            event_type: 'supervisor.started',
            actor_kind: 'agent',
            occurred_at: '2026-12-22T01:00:00Z',
            safe_payload: { step: 1, department_code: 'D002' },
          },
          {
            seq_id: 2,
            event_type: 'child.completed',
            actor_kind: 'agent',
            occurred_at: '2026-12-22T01:00:05Z',
            safe_payload: { step: 2, department_code: 'D001' },
          },
        ]}
      />,
    )
    expect(screen.getByText(/Event 2 of 2/i)).toBeInTheDocument()
    expect(onActive).toHaveBeenLastCalledWith(
      expect.objectContaining({ seq_id: 2, event_type: 'child.completed' }),
    )
    fireEvent.click(screen.getByRole('button', { name: 'Previous' }))
    expect(screen.getByText(/Event 1 of 2/i)).toBeInTheDocument()
    expect(onActive).toHaveBeenLastCalledWith(
      expect.objectContaining({ seq_id: 1, event_type: 'supervisor.started' }),
    )
    expect(fetchSpy).not.toHaveBeenCalled()
  })

  it('highlights the graph node synchronized with the active replay event', () => {
    const now = '2026-12-22T01:00:00Z'
    const root: AiTaskAssignmentRecord = {
      id: 'root-sync',
      root_id: 'root-sync',
      parent_id: null,
      depth: 0,
      assignment_kind: 'supervisor_root',
      grievance_id: 'g-sync',
      tracking_ref: 'LS-2026-SYNC',
      work_item_id: null,
      requester_user_id: 'u-1',
      requester_role: 'supervisor',
      requester_department_id: null,
      target_department_id: 'd-water',
      target_department_code: 'D002',
      target_department_name: 'Water Supply Department',
      target_jurisdiction_id: null,
      target_department_agent_id: null,
      pinned_revision_id: null,
      pinned_revision_number: 1,
      workflow_run_id: 'wf-sync',
      workflow_job_id: null,
      employee_run_id: null,
      correlation_id: 'corr-sync',
      idempotency_key: 'k-sync-root',
      brief: 'Pipeline leak',
      allowed_scope: {},
      status: 'completed',
      outcome: 'done',
      outcome_detail: null,
      result_summary: 'Delegated.',
      executions: 1,
      restarts: 0,
      max_depth: 2,
      max_children: 4,
      max_steps: 8,
      max_tool_calls: 12,
      timeout_seconds: 45,
      children_spawned: 1,
      started_at: now,
      last_activity_at: now,
      finished_at: now,
      created_at: now,
      updated_at: now,
    }
    const child: AiTaskAssignmentRecord = {
      ...root,
      id: 'child-sync',
      parent_id: 'root-sync',
      depth: 1,
      assignment_kind: 'department_work',
      target_department_id: 'd-roads',
      target_department_code: 'D001',
      target_department_name: 'Public Works Department',
      brief: 'Repair surface',
      result_summary: 'Patch queued.',
      children_spawned: 0,
    }
    render(
      <MultiAgentGraphView
        assignments={[root, child]}
        workItems={[]}
        highlightedDepartmentCode="D001"
      />,
    )
    expect(screen.getByText(/Replay active/i)).toBeInTheDocument()
  })

  it('renders AiInvestigationPanel separating facts, citations and limitations', () => {
    render(
      <AiInvestigationPanel
        plan={{
          responsible_department: 'D002',
          plan_revision: 2,
          visibility: 'staff_restricted',
          known_facts: ['status=TRIAGED'],
          missing_information: ['valve_photo'],
          supporting_references: ['water-sla'],
          evidence_limitations: ['No live photo yet.'],
          current_next_step: 'Await supervisor review.',
        }}
      />,
    )
    expect(screen.getByText(/Plan revision 2/i)).toBeInTheDocument()
    expect(screen.getByText('status=TRIAGED')).toBeInTheDocument()
    expect(screen.getByText('valve_photo')).toBeInTheDocument()
    expect(screen.getByText('water-sla')).toBeInTheDocument()
    expect(screen.getByText('No live photo yet.')).toBeInTheDocument()
    expect(screen.getByText('Staff restricted')).toBeInTheDocument()
  })

  it('renders DistrictIntelligencePanel with sample size and limitations', () => {
    render(
      <DistrictIntelligencePanel
        intelligence={{
          data_available: true,
          sample_size: 120,
          time_window: { from: '2026-01-01', to: '2026-06-30' },
          department_filter: 'D002',
          recurring_categories: [{ category_id: 'CAT_WATER', observed_frequency: 18 }],
          safe_locality_clusters: [
            {
              department_code: 'D002',
              department_name: 'Water Supply Department',
              locality: 'Sector 4',
              observed_frequency: 6,
              recommended_next_investigation: 'Inspect pipeline pressure.',
            },
          ],
          avg_resolution_days_by_department: {},
          min_cell_threshold: 3,
          limitations: 'Correlations do not establish causation.',
        }}
      />,
    )
    expect(screen.getByText(/Sample size: 120/i)).toBeInTheDocument()
    expect(screen.getByText(/Correlations do not establish causation/i)).toBeInTheDocument()
  })

  it('validates synthetic complaint input inside SafePlaygroundPanel', () => {
    render(<SafePlaygroundPanel initialDepartmentCode="D002" />)
    expect(screen.getByText(/Sandbox mode/i)).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: /Run sandbox preview/i }))
    expect(screen.getByText(/at least 5 characters/i)).toBeInTheDocument()
  })
})
