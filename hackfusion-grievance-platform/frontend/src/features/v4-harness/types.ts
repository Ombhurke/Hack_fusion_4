/**
 * Isolated B01/v4-harness view states and C1-C7 consumer adapter contracts.
 * Kept strictly outside production bundles; never used to fabricate live backend state.
 */

export type V4RoleKey = 'citizen' | 'officer' | 'supervisor' | 'admin'

export type V4UiLoadState =
  | 'loading'
  | 'empty'
  | 'forbidden'
  | 'failed'
  | 'stale'
  | 'partial'
  | 'waiting'
  | 'committed'

export interface V4VirtualClockSnapshot {
  nowIso: string
  timezone: 'Asia/Kolkata'
  isSimulated: true
}

export interface V4HarnessCaseFixture {
  id: string
  trackingRef: string
  scenarioKind:
    | 'separate_pothole'
    | 'shared_road_repair'
    | 'no_photo_water_outage'
    | 'sensitive_identity_protected'
    | 'digital_correction'
    | 'connector_outage'
    | 'missing_reviewer'
  departmentCode: 'D001' | 'D002' | 'D003' | 'D005'
  departmentName: string
  wardCode: string
  title: string
  officialStatus:
    | 'DRAFT'
    | 'SUBMITTED'
    | 'TRIAGE_PENDING'
    | 'NEEDS_CLARIFICATION'
    | 'ASSIGNED'
    | 'IN_PROGRESS'
    | 'RESOLUTION_PENDING_REVIEW'
    | 'RESOLVED'
    | 'REOPENED'
    | 'CLOSED'
  epoch: number
  revision: number
  ownerLabel: string | null
  blockerLabel: string | null
  nextActionLabel: string
  slaDueIso: string
  requiresPhoto: boolean
  hasPhoto: boolean
  sensitive: boolean
  identityHidden: boolean
  connectorAvailable: boolean
  reviewerAvailable: boolean
  incidentId?: string | null
  eligibleCohortCount?: number
  participantOutcomes?: Array<{
    caseId: string
    outcome: 'confirm' | 'partial' | 'unresolved' | 'unsure' | 'timed_out' | 'unreachable'
    segmentHint: string
  }>
  isSimulationFixture: true
}

export interface V4RoleSurfaceDescriptor {
  role: V4RoleKey
  route: string
  label: string
  hasWorkingWrite: boolean
  readOnlyNotes: string
}

export interface V4ConsumerAdapterState<T> {
  status: V4UiLoadState
  data: T | null
  errorMessage: string | null
  correlationId: string | null
  isSimulationFixture: boolean
  fetchedAtIso: string | null
  requestEpoch: number
}
