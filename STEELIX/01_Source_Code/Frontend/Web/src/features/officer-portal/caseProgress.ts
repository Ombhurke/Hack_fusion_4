import type { V4CoordinationSnapshotDto } from '../v4-portals/v4ApiClient'
import { deriveStationStates, WORKFLOW_STATIONS, type StationId, type StationState } from './agenticEventMapper'
import type { CityCase, OperationsEvent } from './operations/operationsApi'

type Steps = Partial<Record<StationId, StationState>>
type States = ReturnType<typeof deriveStationStates>

const OVER = ['RESOLVED', 'CLOSED', 'REJECTED']
const UNDER_WAY: StationState[] = ['processing', 'waiting', 'review_required', 'failed', 'escalated']

/** What the case's own contractor and evidence records say. */
function recordedSteps({ contractor: c, evidence }: CityCase): Steps {
  const steps: Steps = {}
  if (c && c.name !== 'Not assigned') {
    steps.contractor_discovery = 'completed'
    if (c.response === 'PENDING_CONFIRMATION') steps.acceptance = 'waiting'
    else if (['REJECTED', 'EXPIRED'].includes(c.response)) steps.acceptance = 'failed'
    else if (['ACCEPTED', 'IN_PROGRESS', 'COMPLETION_SUBMITTED', 'COMPLETED'].includes(c.response)) steps.acceptance = 'completed'
    if (['COMPLETION_SUBMITTED', 'COMPLETED'].includes(c.response) || c.work_order_status === 'COMPLETED') steps.field_ops = 'completed'
    else if (c.response === 'IN_PROGRESS' || c.work_order_status === 'IN_PROGRESS') steps.field_ops = 'processing'
  }
  if (evidence.completion_items) steps.evidence_verification = 'completed'
  if (evidence.pending_review) steps.officer_approval = 'review_required'
  else if (evidence.approved) steps.officer_approval = 'completed'
  return steps
}

/** What the V4 case workflow says. Its messages and work orders are not in the operations timeline. */
function v4Steps(snap: V4CoordinationSnapshotDto): Steps {
  const steps: Steps = {}
  const cursor = snap.checkpointCursor ?? ''
  const order = snap.workOrderStatus ?? ''
  const draft = snap.drafts[0]?.sendStatus
  const sent = snap.dispatches[0]?.sendStatus
  const replies = snap.communications.filter((m) => m.direction === 'inbound' && !m.quarantineReason && !m.senderAuthFailed)
  const evidence = snap.evidenceItems ?? []
  const hasEvidence = evidence.length > 0 || Boolean(snap.proofSummary?.evidenceCount)
  const working = ['ACKNOWLEDGED', 'IN_PROGRESS', 'DELAYED', 'COMPLETED'].includes(order)
  const answered = replies.length > 0 || cursor === 'a07:FIELD_TEAM_ACKNOWLEDGED' || working

  if (sent || draft || answered) steps.contractor_discovery = 'completed'
  else if (['PLANNED', 'READY', 'REWORK_REQUIRED'].includes(order)) steps.contractor_discovery = 'review_required'
  else if (order === 'APPROVED_FOR_DISPATCH') steps.contractor_discovery = 'waiting'

  // A reply proves that the message arrived.
  if (answered) steps.contractor_comms = 'completed'
  else if (sent) steps.contractor_comms = /FAIL|BLOCK/.test(sent) ? 'failed' : 'processing'
  else if (draft) steps.contractor_comms = draft === 'FAILED' ? 'failed' : ['DRAFT', 'PENDING_APPROVAL'].includes(draft) ? 'review_required' : 'processing'

  if (cursor === 'a07:REPLY_NEEDS_OFFICER_ACTION') steps.acceptance = 'review_required'
  else if (answered) steps.acceptance = 'completed'
  else if (sent && steps.contractor_comms !== 'failed') steps.acceptance = 'waiting'

  if (hasEvidence || order.startsWith('COMPLETED') || replies.some((m) => m.claimsCompletion)) steps.field_ops = 'completed'
  else if (cursor === 'a07:FIELD_TEAM_ACKNOWLEDGED' || order === 'IN_PROGRESS') steps.field_ops = 'processing'
  else if (order === 'DELAYED') steps.field_ops = 'waiting'

  if (hasEvidence) steps.evidence_verification = 'completed'
  else if (cursor === 'a07:REPLY_CLAIMS_COMPLETION_NO_PROOF') steps.evidence_verification = 'waiting'

  if (evidence.some((e) => e.verificationStatus.toLowerCase() === 'verified')) steps.officer_approval = 'completed'
  else if (hasEvidence) steps.officer_approval = 'review_required'

  if (cursor === 'a08:OFFICER_RESOLVED') steps.citizen_notification = 'completed'
  else if (snap.consultationSummary?.status === 'ACTIVE') steps.citizen_notification = 'processing'
  return steps
}

/**
 * The nine stages of a case as it stands now. A recorded event always decides its own stage. The
 * case's records fill the stages without one. If nothing is under way, the next stage is waiting.
 */
export function caseStations(events: OperationsEvent[], record: CityCase, snap: V4CoordinationSnapshotDto | null): States {
  const states = deriveStationStates(events, record.status)
  for (const steps of [recordedSteps(record), snap ? v4Steps(snap) : {}]) {
    for (const [id, state] of Object.entries(steps) as [StationId, StationState][]) {
      if (states[id].state !== 'idle') continue
      states[id].state = state
      states[id].lastSummary = 'From the case record.'
    }
  }
  if (OVER.includes(record.status) || WORKFLOW_STATIONS.some(({ id }) => UNDER_WAY.includes(states[id].state))) return states
  const last = WORKFLOW_STATIONS.filter(({ id }) => states[id].state === 'completed').at(-1)
  const next = WORKFLOW_STATIONS[last ? WORKFLOW_STATIONS.indexOf(last) + 1 : 0]
  if (next) {
    states[next.id].state = record.pending_approvals ? 'review_required' : 'waiting'
    states[next.id].lastSummary = record.next_permitted_action
  }
  return states
}

/** The stage that needs attention, else the last completed one. */
export function currentStation(states: States): StationId | null {
  const newest = (wanted: StationState[]) => WORKFLOW_STATIONS.filter(({ id }) => wanted.includes(states[id].state)).at(-1)?.id
  return newest(UNDER_WAY) ?? newest(['completed']) ?? null
}

/** In words, what the case waits for. Null when it is over. */
export function nextStep(record: CityCase, snap: V4CoordinationSnapshotDto | null): string | null {
  if (OVER.includes(record.status)) return null
  return (!record.pending_approvals && snap?.threadStatus && snap.nextRequiredAction) || record.next_permitted_action
}
