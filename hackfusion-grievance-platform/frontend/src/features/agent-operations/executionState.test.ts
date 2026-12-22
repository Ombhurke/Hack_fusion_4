import { describe, expect, it } from 'vitest'
import type {
  AiTaskAssignmentRecord,
  TriageExecutionEventSummary,
} from '../department-ai/types'
import {
  buildExecutionRunOptions,
  deriveNodeActivityState,
  filterEventsForExecution,
} from './executionState'

const now = '2026-12-22T01:00:00Z'

function makeAssignment(overrides: Partial<AiTaskAssignmentRecord>): AiTaskAssignmentRecord {
  return {
    id: 'a-1',
    root_id: 'a-1',
    parent_id: null,
    depth: 0,
    assignment_kind: 'supervisor_root',
    grievance_id: 'g-shared',
    tracking_ref: 'LS-2026-SHARED',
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
    workflow_run_id: 'run-1',
    workflow_job_id: null,
    employee_run_id: null,
    correlation_id: 'corr-1',
    idempotency_key: 'k-1',
    brief: 'Investigate pipeline leak',
    allowed_scope: {},
    status: 'completed',
    outcome: 'done',
    outcome_detail: null,
    result_summary: 'Completed.',
    executions: 1,
    restarts: 0,
    max_depth: 2,
    max_children: 4,
    max_steps: 8,
    max_tool_calls: 12,
    timeout_seconds: 45,
    children_spawned: 0,
    started_at: '2026-12-22T01:00:00Z',
    last_activity_at: '2026-12-22T01:00:10Z',
    finished_at: '2026-12-22T01:00:10Z',
    created_at: now,
    updated_at: now,
    ...overrides,
  }
}

describe('executionState (authoritative run isolation & visual activity states)', () => {
  it('never mixes events from two separate execution runs sharing the same grievance', () => {
    const a1 = makeAssignment({ id: 'root-1', root_id: 'root-1', workflow_run_id: 'run-A', correlation_id: 'c-A' })
    const a2 = makeAssignment({ id: 'root-2', root_id: 'root-2', workflow_run_id: 'run-B', correlation_id: 'c-B' })
    const events: TriageExecutionEventSummary[] = [
      {
        seq_id: 1,
        event_type: 'supervisor.started',
        actor_kind: 'agent',
        occurred_at: '2026-12-22T01:00:00Z',
        workflow_run_id: 'run-A',
        grievance_id: 'g-shared',
        safe_payload: {},
      },
      {
        seq_id: 2,
        event_type: 'supervisor.started',
        actor_kind: 'agent',
        occurred_at: '2026-12-22T02:00:00Z',
        workflow_run_id: 'run-B',
        grievance_id: 'g-shared',
        safe_payload: {},
      },
    ]

    const runA = filterEventsForExecution(events, 'run-A', [a1, a2], [])
    const runB = filterEventsForExecution(events, 'run-B', [a1, a2], [])
    expect(runA.map((e) => e.seq_id)).toEqual([1])
    expect(runB.map((e) => e.seq_id)).toEqual([2])
  })

  it('shows future nodes as Pending during replay instead of prematurely completed', () => {
    const child = makeAssignment({
      id: 'child-1',
      parent_id: 'root-1',
      status: 'completed',
      started_at: '2026-12-22T01:00:20Z',
      finished_at: '2026-12-22T01:00:30Z',
    })
    const stateBefore = deriveNodeActivityState(child, null, [], {
      isReplayMode: true,
      replayTimestampMs: Date.parse('2026-12-22T01:00:05Z'),
    })
    const stateDuring = deriveNodeActivityState(child, null, [], {
      isReplayMode: true,
      replayTimestampMs: Date.parse('2026-12-22T01:00:25Z'),
    })
    const stateAfter = deriveNodeActivityState(child, null, [], {
      isReplayMode: true,
      replayTimestampMs: Date.parse('2026-12-22T01:00:35Z'),
    })
    expect(stateBefore).toBe('Pending')
    expect(stateDuring).toBe('Investigating')
    expect(stateAfter).toBe('Completed')
  })

  it('deduplicates execution run options cleanly', () => {
    const a1 = makeAssignment({ id: 'r1', root_id: 'r1', workflow_run_id: 'run-1' })
    const a2 = makeAssignment({ id: 'r2', root_id: 'r2', workflow_run_id: 'run-2' })
    const opts = buildExecutionRunOptions([a1, a2], [])
    expect(opts).toHaveLength(2)
    expect(opts.map((o) => o.runId)).toEqual(['run-1', 'run-2'])
  })

  it('deduplicates duplicate seq_ids, sorts out-of-order events, and drops unattributed events', () => {
    const a1 = makeAssignment({ id: 'root-1', root_id: 'root-1', workflow_run_id: 'run-A' })
    const events: TriageExecutionEventSummary[] = [
      {
        seq_id: 20,
        event_type: 'child.completed',
        actor_kind: 'agent',
        occurred_at: '2026-12-22T01:00:20Z',
        workflow_run_id: 'run-A',
        safe_payload: {},
      },
      {
        seq_id: 10,
        event_type: 'supervisor.started',
        actor_kind: 'agent',
        occurred_at: '2026-12-22T01:00:05Z',
        workflow_run_id: 'run-A',
        safe_payload: {},
      },
      {
        seq_id: 10,
        event_type: 'supervisor.started',
        actor_kind: 'agent',
        occurred_at: '2026-12-22T01:00:05Z',
        workflow_run_id: 'run-A',
        safe_payload: {},
      },
      {
        seq_id: 99,
        event_type: 'unknown.event',
        actor_kind: 'system',
        occurred_at: '2026-12-22T01:00:10Z',
        safe_payload: {},
      },
    ]
    const out = filterEventsForExecution(events, 'run-A', [a1], [])
    expect(out.map((e) => e.seq_id)).toEqual([10, 20])
  })

  it('rejects events with conflicting explicit workflow_run_id even when correlation matches', () => {
    const a1 = makeAssignment({
      id: 'root-1',
      root_id: 'root-1',
      workflow_run_id: 'run-A',
      correlation_id: 'shared-corr',
    })
    const events: TriageExecutionEventSummary[] = [
      {
        seq_id: 1,
        event_type: 'shared.corr.but.wrong.payload.run',
        actor_kind: 'agent',
        occurred_at: '2026-12-22T01:00:01Z',
        correlation_id: 'shared-corr',
        safe_payload: { workflow_run_id: 'run-B' },
      },
      {
        seq_id: 2,
        event_type: 'top.and.payload.disagree',
        actor_kind: 'agent',
        occurred_at: '2026-12-22T01:00:02Z',
        workflow_run_id: 'run-A',
        safe_payload: { workflow_run_id: 'run-B' },
      },
      {
        seq_id: 3,
        event_type: 'valid.fallback.corr',
        actor_kind: 'agent',
        occurred_at: '2026-12-22T01:00:03Z',
        correlation_id: 'shared-corr',
        safe_payload: {},
      },
    ]
    const out = filterEventsForExecution(events, 'run-A', [a1], [])
    expect(out.map((e) => e.seq_id)).toEqual([3])
  })
})
