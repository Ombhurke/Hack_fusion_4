export type V4DisputePolicyProfile = 'municipality' | 'contest';

export type V4ReopenOutcomeKind =
  | 'REOPENED_NEW_EPOCH'
  | 'ROUTED_TO_SUPERVISOR_REVIEW'
  | 'REJECTED_STALE_OR_DUPLICATE'
  | 'ESCALATED_UNSTAFFED_QUEUE';

export interface V4RosterExclusionView {
  officerId: string;
  reason: string;
}

export interface V4ReopenAssignmentView {
  caseId: string;
  policyProfile: V4DisputePolicyProfile;
  outcome: V4ReopenOutcomeKind;
  priorEpoch: number;
  newEpoch: number;
  preservedOriginalCreatedAt: string;
  preservedAttemptCount: number;
  assignedOwnerId: string | null;
  priorOwnerId: string | null;
  priorOwnerExcluded: boolean;
  escalatedSupervisorQueue: string | null;
  cancelledTimerIds: string[];
  cancelledWorkOrderIds: string[];
  freshConsultationPossible: boolean;
  requiresIndependentReview: boolean;
  rationale: string;
  excludedCandidates: V4RosterExclusionView[];
}
