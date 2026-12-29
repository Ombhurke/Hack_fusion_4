import { describe, expect, it } from 'vitest'
import { deduplicateAndSortEvents, type SharedDomainEvent } from './agenticApi'
import { deriveStationStates } from './agenticEventMapper'

function makeEvent(overrides: Partial<SharedDomainEvent>): SharedDomainEvent {
  return {
    event_id: 'ev-1',
    event_type: 'agent.execution.completed',
    event_version: '1.0',
    occurred_at: '2026-12-29T10:00:00Z',
    correlation_id: 'corr-1',
    grievance_id: 'grv-1',
    work_order_id: null,
    assignment_id: null,
    contractor_id: null,
    status: 'completed',
    delivery_status: null,
    contractor_response: null,
    source_group: 'group3_agent',
    payload: {},
    ...overrides,
  }
}

describe('Dual-Mode Agentic Event Mapper', () => {
  it('deduplicates repeated events and sorts chronologically', () => {
    const e1 = makeEvent({ event_id: 'ev-2', occurred_at: '2026-12-29T10:05:00Z' })
    const e2 = makeEvent({ event_id: 'ev-1', occurred_at: '2026-12-29T10:00:00Z' })
    const dup = makeEvent({ event_id: 'ev-2', occurred_at: '2026-12-29T10:05:00Z' })
    const out = deduplicateAndSortEvents([e1, e2, dup])
    expect(out.map((x) => x.event_id)).toEqual(['ev-1', 'ev-2'])
  })

  it('keeps delivery_status strictly separate from contractor_response', () => {
    const deliveredOnly = makeEvent({
      event_id: 'ev-comm',
      event_type: 'contractor.invite_sent',
      source_group: 'group4_work_order',
      delivery_status: 'DELIVERED',
      contractor_response: null,
      status: 'DELIVERED',
    })
    const states = deriveStationStates([deliveredOnly])
    expect(states.contractor_comms.deliveryStatus).toBe('DELIVERED')
    expect(states.contractor_comms.contractorResponse).toBeNull()
  })

  it('marks contractor_comms as waiting/retry on contractor rejection', () => {
    const rejected = makeEvent({
      event_id: 'ev-rej',
      event_type: 'contractor.assignment_rejected',
      source_group: 'group4_work_order',
      contractor_response: 'REJECTED',
      status: 'REJECTED',
    })
    const states = deriveStationStates([rejected])
    expect(states.contractor_comms.state).toBe('waiting')
    expect(states.contractor_comms.contractorResponse).toBe('REJECTED')
  })

  it('maps Group 2 approvals to officer_approval and keeps idle stations honest when empty', () => {
    const emptyStates = deriveStationStates([])
    expect(emptyStates.intake.state).toBe('idle')
    expect(emptyStates.ai_understanding.eventCount).toBe(0)

    const approval = makeEvent({
      event_id: 'ev-app',
      event_type: 'officer.decision_pending',
      source_group: 'group2_approval',
      status: 'PENDING',
    })
    const states = deriveStationStates([approval])
    expect(states.officer_approval.state).toBe('review_required')
    expect(states.officer_approval.eventCount).toBe(1)
  })
})
