import { describe, expect, it } from 'vitest'
import { deduplicateAndSortEvents, type SharedDomainEvent } from './agenticApi'
import { WORKFLOW_STATIONS, classifyEventToStation, deriveStationStates, hasRejectionOrReassignment, trackWorkflowCompletions } from './agenticEventMapper'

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

  it('routes officer evidence_approved/rejected to officer_approval and detects timeout/reassignment', () => {
    const approved = makeEvent({
      event_id: 'ev-ev-ok',
      event_type: 'contractor.evidence_approved',
      source_group: 'group4_work_order',
      status: 'APPROVED',
    })
    expect(classifyEventToStation(approved)).toBe('officer_approval')

    const timeout = makeEvent({
      event_id: 'ev-to',
      event_type: 'contractor.assignment.timeout',
      source_group: 'group4_work_order',
      status: 'TIMEOUT',
    })
    expect(classifyEventToStation(timeout)).toBe('contractor_comms')
    expect(hasRejectionOrReassignment([timeout])).toBe(true)

    const reassigned = makeEvent({
      event_id: 'ev-ra',
      event_type: 'contractor.reassigned',
      source_group: 'group4_work_order',
      status: 'REASSIGNED',
    })
    expect(classifyEventToStation(reassigned)).toBe('contractor_discovery')
    expect(hasRejectionOrReassignment([reassigned])).toBe(true)
  })
})

describe('Nine workflow models', () => {
  const work = (event_type: string, status: string) => makeEvent({
    event_type, source_group: 'group4_work_order', status,
  })

  it('keeps sent, accepted, citizen confirmation and resolution delivery independent', () => {
    const sent = work('ASSIGNMENT_DISPATCH', 'SENT')
    const accepted = work('contractor.assignment.accepted', 'ACCEPTED')
    const update = work('CITIZEN_CONTRACTOR_CONFIRMED', 'DELIVERED')
    const states = deriveStationStates([sent, accepted, update], 'RESOLVED')
    expect(states.contractor_comms.state).toBe('processing')
    expect(states.acceptance.state).toBe('completed')
    expect(states.assignment_notice.state).toBe('completed')
    expect(states.citizen_notification.state).toBe('idle')
    expect(deriveStationStates([work('CITIZEN_COMPLETED', 'FAILED')]).citizen_notification.state).toBe('failed')
  })

  it('uses recorded work transitions and never treats completion as proof approval', () => {
    const events = ['IN_PROGRESS', 'COMPLETION_SUBMITTED', 'COMPLETED'].map((status) => ({
      ...work('contractor.assignment.updated', status), contractor_response: status,
    }))
    const states = deriveStationStates(events)
    expect(states.field_ops.state).toBe('completed')
    expect(states.evidence_verification.state).toBe('completed')
    expect(states.officer_approval.state).toBe('idle')
    expect(states.acceptance.state).toBe('idle')
  })

  it('keeps all nine models idle on unknown events and clears the retry path on acceptance', () => {
    const states = deriveStationStates([work('unknown', 'recorded')])
    expect(new Set(WORKFLOW_STATIONS.map(({ id }) => id)).size).toBe(9)
    for (const { id } of WORKFLOW_STATIONS) expect(states[id].state).toBe('idle')
    expect(hasRejectionOrReassignment([
      work('contractor.assignment.timeout', 'TIMEOUT'),
      work('contractor.assignment.accepted', 'ACCEPTED'),
    ])).toBe(false)
  })
})

describe('Steps that the backend records under other names', () => {
  const analysis = (events: SharedDomainEvent[], status?: string) => deriveStationStates(events, status).ai_understanding.state
  const ai = (event_type: string) => makeEvent({ event_type, status: 'recorded' })
  const moved = (from_status: string, to_status: string) => makeEvent({
    event_type: 'grievance.status_changed', source_group: 'core_grievance', status: to_status, payload: { from_status },
  })

  it('follows the AI classification and the officer who reviews its routing', () => {
    expect(analysis([ai('grievance.classification_enqueued')])).toBe('processing')
    expect(analysis([ai('grievance.classification_enqueued'), ai('grievance.classification_validated')])).toBe('completed')
    expect(analysis([ai('grievance.classification_needs_review')])).toBe('review_required')
    expect(analysis([ai('grievance.classification_needs_review'), ai('grievance.routing_reviewed')])).toBe('completed')
    expect(analysis([ai('grievance.classification_failed')])).toBe('failed')
  })
  it('counts a case that left triage as analysed, but not one that was only submitted or sent back', () => {
    expect(analysis([moved('TRIAGE_PENDING', 'ASSIGNED')])).toBe('completed')
    expect(analysis([moved('ASSIGNED', 'IN_PROGRESS')])).toBe('completed')
    expect(analysis([moved('REOPENED', 'IN_PROGRESS'), moved('SUBMITTED', 'TRIAGE_PENDING')])).toBe('idle')
    expect(analysis([], 'IN_PROGRESS')).toBe('completed')
    expect(['SUBMITTED', 'TRIAGE_PENDING', 'NEEDS_CLARIFICATION', 'REJECTED'].map((s) => analysis([], s))).toEqual(Array(4).fill('idle'))
    expect(analysis([ai('grievance.classification_failed')], 'IN_PROGRESS')).toBe('failed')
    const others = deriveStationStates([moved('ASSIGNED', 'IN_PROGRESS')], 'IN_PROGRESS')
    expect(WORKFLOW_STATIONS.filter(({ id }) => others[id].state !== 'idle').map(({ id }) => id)).toEqual(['ai_understanding'])
  })
  it('shows a WhatsApp message to the contractor, and treats read as delivered', () => {
    const whatsapp = (status: string, flow = 'contractor_coordination') => makeEvent({
      event_type: 'WHATSAPP_DISPATCH', source_group: 'group4_work_order', status, delivery_status: status, payload: { flow },
    })
    const dispatch = (...events: SharedDomainEvent[]) => deriveStationStates(events).contractor_comms.state
    expect(dispatch(whatsapp('SENT'))).toBe('processing')
    expect(dispatch(whatsapp('READ'))).toBe('completed')
    expect(dispatch(whatsapp('READ', 'milestone_notification'))).toBe('idle')
  })
})

describe('Live workflow completion animations', () => {
  it('emits a cue for every confirmed stage once across overlapping polls', () => {
    const track = trackWorkflowCompletions()
    const completed = [
      makeEvent({ event_type: 'agent.execution.completed' }),
      makeEvent({ event_type: 'contractor.discovery.completed', source_group: 'group4_work_order' }),
      makeEvent({ event_type: 'ASSIGNMENT_DISPATCH', delivery_status: 'DELIVERED', source_group: 'group4_work_order' }),
      makeEvent({ event_type: 'contractor.assignment.accepted', contractor_response: 'ACCEPTED', source_group: 'group4_work_order' }),
      makeEvent({ event_type: 'CITIZEN_CONTRACTOR_CONFIRMED', delivery_status: 'DELIVERED', source_group: 'group4_work_order' }),
      makeEvent({ event_type: 'contractor.assignment.updated', contractor_response: 'COMPLETED', source_group: 'group4_work_order' }),
      makeEvent({ event_type: 'EVIDENCE_SUBMITTED', status: 'SUBMITTED', source_group: 'group4_work_order' }),
      makeEvent({ event_type: 'EVIDENCE_APPROVED', status: 'APPROVED', source_group: 'group4_work_order' }),
      makeEvent({ event_type: 'CITIZEN_COMPLETED', delivery_status: 'DELIVERED', source_group: 'group4_work_order' }),
    ].map((event, index) => ({ ...event, event_id: String(index) }))
    expect(track('grv-1', [], false)).toEqual([])
    expect(track('grv-1', completed, false)).toEqual(WORKFLOW_STATIONS.map(({ id }) => id))
    expect(track('grv-1', completed, false)).toEqual([])
  })

  it('ignores initial history, failed or unconfirmed events and replay catch-up', () => {
    const track = trackWorkflowCompletions()
    const history = makeEvent({})
    const notice = makeEvent({ event_id: 'dispatch', source_group: 'group4_work_order', event_type: 'CITIZEN_COMPLETED' })
    const sent = { ...notice, delivery_status: 'SENT' }
    const delivered = { ...notice, delivery_status: 'DELIVERED' }
    const failed = makeEvent({ event_id: 'rejected', source_group: 'group4_work_order', event_type: 'EVIDENCE_REJECTED', status: 'REJECTED' })
    expect(track('grv-1', [history], false)).toEqual([])
    expect(track('grv-1', [history, sent, failed], false)).toEqual([])
    expect(track('grv-1', [history, delivered], false)).toEqual(['citizen_notification'])
    const later = makeEvent({ event_id: 'later' })
    expect(track('grv-1', [later], true)).toEqual([])
    expect(track('grv-1', [later, makeEvent({ event_id: 'during-exit' })], false)).toEqual([])
    expect(track('grv-2', [history], false)).toEqual([])
    expect(track('grv-2', [makeEvent({ event_id: 'other-case' })], false)).toEqual([])
  })
})
