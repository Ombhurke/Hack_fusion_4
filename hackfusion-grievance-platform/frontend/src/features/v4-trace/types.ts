export type V4ContestProofStatus =
  | 'PENDING_CONTEST_PROOF'
  | 'VERIFIED'
  | 'BLOCKED_NON_SYNTHETIC';

export interface V4TraceCorrelationView {
  caseId: string;
  incidentId?: string | null;
  epoch: number;
  workflowId: string;
  runId: string;
  eventIds: string[];
  actionIds: string[];
}

export interface V4TelemetrySummaryView {
  totalAttempts: number;
  totalRetries: number;
  totalPromptTokens: number;
  totalCompletionTokens: number;
  totalCostUsd: number;
  queueMaxAgeSeconds: number | null;
  healthyLeaseCount: number;
  staleLeaseCount: number;
  p50ActionMs: number | null;
  p95ActionMs: number | null;
  disputedOutcomesCount: number;
  localizedFailuresCount: number;
  budgetExhaustedManualFallbackCases: string[];
}

export interface V4TracePanelView {
  correlation: V4TraceCorrelationView;
  isSynthetic: boolean;
  approvedForExternalExport: boolean;
  contestProofStatus: V4ContestProofStatus;
  activeDurationMs: number;
  waitingDurationMs: number;
  skippedSteps: string[];
  recoveryEvents: string[];
  sourceLimitations: string[];
  evidenceCoverageRatio: number | null;
  externalTraceId?: string | null;
}
