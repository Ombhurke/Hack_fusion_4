export type V4DecisionRuleId =
  | 'R00'
  | 'R01'
  | 'R02'
  | 'R03'
  | 'R04'
  | 'R05'
  | 'R06'
  | 'R07'
  | 'R08'
  | 'R09'
  | 'R10'
  | 'R99';

export type V4DecisionOutcomeState =
  | 'RESOLVED'
  | 'HELD'
  | 'NEEDS_REVIEW'
  | 'ESCALATED'
  | 'REJECTED_STALE';

export interface V4DecisionBlockerView {
  ruleId: V4DecisionRuleId;
  blockerCode: string;
  explanation: string;
  requiredFact: string;
  wayOut: string;
}

export interface V4DecisionPreviewView {
  caseId: string;
  epoch: number;
  packetId: string;
  packetVersion: number;
  packetDigest: string;
  controllingRuleId: V4DecisionRuleId;
  recommendedStatus: V4DecisionOutcomeState;
  canAutoResolveDigital: boolean;
  canCommitPhysical: boolean;
  blockers: V4DecisionBlockerView[];
  evidenceRefs: string[];
  retainedTimeoutReceipt?: string | null;
  r07EvidenceVersion?: number | null;
}

export interface V4DecisionCommitPayload {
  packetId: string;
  packetVersion: number;
  packetDigest: string;
  explicitHumanApproval: boolean;
  rationale: string;
}
