export interface V4DirectoryVersionDiff {
  additions: string[];
  coverageChanges: string[];
  contactChanges: string[];
  missingRows: string[];
  expiringSoon: string[];
  requiresMissingRowDecision: boolean;
}

export interface V4StagedBatchSummary {
  directoryVersion: string;
  departmentScope: string;
  environmentScope: 'demo' | 'staging' | 'production';
  status: 'STAGED' | 'REVIEWED' | 'PUBLISHED' | 'ROLLED_BACK' | 'REJECTED';
  rowCount: number;
  validCount: number;
  errorCount: number;
  sharedEmailWarnings: string[];
  diff: V4DirectoryVersionDiff;
}

export interface V4EligibleContractorCard {
  contractorId: string;
  contractId: string;
  fullName: string;
  designation: string;
  fieldTeam: string;
  equipment: string;
  ownerId: string;
  authorityRef: string;
  contactVersion: string;
  directoryVersion: string;
  validTo: string;
  availability: 'AVAILABLE' | 'UNAVAILABLE' | 'UNKNOWN';
  spareCapacity?: number | null;
  workloadAsOf: string;
  maskedEmail: string;
  isInternalCrew: boolean;
  rankingTieBreakNote: string;
}

export interface V4ExclusionReasonItem {
  contractorId: string;
  contractId: string;
  directoryVersion: string;
  reasonCodes: string[];
}

export interface V4ManualRoutingNotice {
  taskId: string;
  reasonCode: string;
  reasonDetail: string;
}
