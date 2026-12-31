import { describe, expect, it } from 'vitest'
import type { V4CoordinationSnapshotDto } from '../v4-portals/v4ApiClient'
import { WORKFLOW_STATIONS, type StationId } from './agenticEventMapper'
import { caseStations, currentStation } from './caseProgress'
import { cityCase, contractor, event } from './operations/testData'

const ids = WORKFLOW_STATIONS.map((s) => s.id)
type Snap = Partial<V4CoordinationSnapshotDto>
const v4 = (over: Snap = {}) => ({
  threadStatus: 'WAITING', checkpointCursor: null, workOrderStatus: null, officialStatus: 'IN_PROGRESS',
  drafts: [], dispatches: [], communications: [], evidenceItems: [], proofSummary: null, consultationSummary: null, ...over,
}) as unknown as V4CoordinationSnapshotDto
const draft = (sendStatus: string) => [{ sendStatus }] as unknown as V4CoordinationSnapshotDto['drafts']
const dispatch = (sendStatus: string) => [{ sendStatus }] as unknown as V4CoordinationSnapshotDto['dispatches']
const reply = (over = {}) => [{ direction: 'inbound', deliveryStatus: 'RECEIVED', ...over }] as unknown as V4CoordinationSnapshotDto['communications']
const evidence = (verificationStatus: string) => [{ verificationStatus }] as unknown as V4CoordinationSnapshotDto['evidenceItems']

/** The states in stage order, for example "completed review_required idle ...". */
const line = (record = cityCase(), snap: V4CoordinationSnapshotDto | null = null, events = record.recent_events) => {
  const states = caseStations(events, record, snap)
  return ids.map((id) => states[id].state)
}
const rest = (n: number) => Array(n).fill('idle')

describe('where a case stands now', () => {
  it('shows an accepted case that waits for an approval at its next stage', () => {
    const record = cityCase({ pending_approvals: 1, next_permitted_action: 'Decide the pending approval.' })
    expect(line(record)).toEqual(['completed', 'review_required', ...rest(7)])
    const states = caseStations([], record, null)
    expect(states.contractor_discovery.lastSummary).toBe('Decide the pending approval.')
    expect(currentStation(states)).toBe('contractor_discovery')
  })
  it('waits at the first stage before triage, and nowhere once the case is over', () => {
    expect(line(cityCase({ status: 'TRIAGE_PENDING' }))).toEqual(['waiting', ...rest(8)])
    expect(line(cityCase({ status: 'RESOLVED' }))).toEqual(['completed', ...rest(8)])
    expect(line(cityCase({ status: 'REJECTED' }))).toEqual(rest(9))
  })
  it('uses the contractor and evidence on record when their events are missing', () => {
    const at = (response: string, evidenceOver = {}) => line(cityCase({ contractor: contractor({ response, work_order_status: null }), evidence: { ...cityCase().evidence, ...evidenceOver } }))
    expect(at('PENDING_CONFIRMATION').slice(0, 5)).toEqual(['completed', 'completed', 'idle', 'waiting', 'idle'])
    expect(at('IN_PROGRESS').slice(3, 7)).toEqual(['completed', 'idle', 'processing', 'idle'])
    expect(at('IN_PROGRESS', { completion_items: 1, pending_review: 1 }).slice(6, 8)).toEqual(['completed', 'review_required'])
    expect(at('COMPLETED', { completion_items: 1, approved: 1 }).slice(5, 9)).toEqual(['completed', 'completed', 'completed', 'waiting'])
    expect(line(cityCase({ contractor: contractor({ name: 'Not assigned', response: 'NOT_REQUESTED', work_order_status: 'DRAFT' }) }))[1]).toBe('waiting')
  })
  it('never replaces a recorded event', () => {
    const sent = event({ event_type: 'ASSIGNMENT_DISPATCH', delivery_status: 'FAILED', source_group: 'group4_work_order' })
    expect(line(cityCase(), v4({ dispatches: dispatch('SENT'), communications: reply() }), [sent])[2]).toBe('failed')
  })
})

describe('the V4 case workflow', () => {
  const stages = (over: Snap, from: StationId, count: number) => line(cityCase(), v4(over)).slice(ids.indexOf(from), ids.indexOf(from) + count)
  it('moves from the work order to the message and the reply', () => {
    expect(stages({ workOrderStatus: 'PLANNED' }, 'contractor_discovery', 2)).toEqual(['review_required', 'idle'])
    expect(stages({ workOrderStatus: 'APPROVED_FOR_DISPATCH' }, 'contractor_discovery', 2)).toEqual(['waiting', 'idle'])
    expect(stages({ drafts: draft('PENDING_APPROVAL') }, 'contractor_discovery', 3)).toEqual(['completed', 'review_required', 'idle'])
    expect(stages({ drafts: draft('SENT'), dispatches: dispatch('SENT') }, 'contractor_discovery', 3)).toEqual(['completed', 'processing', 'waiting'])
    expect(stages({ dispatches: dispatch('FAILED') }, 'contractor_comms', 2)).toEqual(['failed', 'idle'])
    expect(stages({ dispatches: dispatch('SENT'), communications: reply() }, 'contractor_comms', 2)).toEqual(['completed', 'completed'])
    expect(stages({ dispatches: dispatch('SENT'), communications: reply(), checkpointCursor: 'a07:REPLY_NEEDS_OFFICER_ACTION' }, 'acceptance', 2)).toEqual(['review_required', 'idle'])
  })
  it('does not take a quarantined or unverified sender for a reply', () => {
    expect(stages({ dispatches: dispatch('SENT'), communications: reply({ quarantineReason: 'spoof' }) }, 'contractor_comms', 2)).toEqual(['processing', 'waiting'])
    expect(stages({ dispatches: dispatch('SENT'), communications: reply({ senderAuthFailed: true }) }, 'contractor_comms', 2)).toEqual(['processing', 'waiting'])
  })
  it('moves from field work to evidence, approval and the citizen', () => {
    expect(stages({ workOrderStatus: 'IN_PROGRESS' }, 'field_ops', 2)).toEqual(['processing', 'idle'])
    expect(stages({ dispatches: dispatch('SENT'), communications: reply({ claimsCompletion: true }), checkpointCursor: 'a07:REPLY_CLAIMS_COMPLETION_NO_PROOF' }, 'field_ops', 2)).toEqual(['completed', 'waiting'])
    expect(stages({ evidenceItems: evidence('pending') }, 'field_ops', 3)).toEqual(['completed', 'completed', 'review_required'])
    expect(stages({ evidenceItems: evidence('verified'), consultationSummary: { status: 'ACTIVE' } as never }, 'evidence_verification', 3)).toEqual(['completed', 'completed', 'processing'])
    expect(stages({ evidenceItems: evidence('verified'), checkpointCursor: 'a08:OFFICER_RESOLVED', officialStatus: 'RESOLVED' }, 'officer_approval', 2)).toEqual(['completed', 'completed'])
  })
})
