import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { V4TraceAndTelemetryPanel } from './V4TraceAndTelemetryPanel';

describe('V4TraceAndTelemetryPanel', () => {
  it('blocks external export for non-synthetic traces and displays measured telemetry honestly', () => {
    const onExport = vi.fn();
    render(
      <V4TraceAndTelemetryPanel
        trace={{
          correlation: {
            caseId: 'case-real-1',
            incidentId: null,
            epoch: 1,
            workflowId: 'wf-classification',
            runId: 'run-real-1',
            eventIds: ['ev-1'],
            actionIds: [],
          },
          isSynthetic: false,
          approvedForExternalExport: false,
          contestProofStatus: 'BLOCKED_NON_SYNTHETIC',
          activeDurationMs: 120,
          waitingDurationMs: 40,
          skippedSteps: [],
          recoveryEvents: [],
          sourceLimitations: ['Private grievance payload excluded.'],
          evidenceCoverageRatio: null,
        }}
        metrics={{
          totalAttempts: 0,
          totalRetries: 0,
          totalPromptTokens: 0,
          totalCompletionTokens: 0,
          totalCostUsd: 0,
          queueMaxAgeSeconds: null,
          healthyLeaseCount: 0,
          staleLeaseCount: 0,
          p50ActionMs: null,
          p95ActionMs: null,
          disputedOutcomesCount: 0,
          localizedFailuresCount: 0,
          budgetExhaustedManualFallbackCases: [],
        }}
        onExportSyntheticTrace={onExport}
      />,
    );

    expect(screen.getByText('BLOCKED_NON_SYNTHETIC')).toBeInTheDocument();
    expect(screen.getByText(/p50 Action: Unmeasured/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Export Synthetic Trace' })).toBeDisabled();
  });

  it('allows approved synthetic export and offline retry queue drain', () => {
    const onExport = vi.fn();
    const onRetry = vi.fn();
    render(
      <V4TraceAndTelemetryPanel
        trace={{
          correlation: {
            caseId: 'case-synth-2',
            incidentId: 'inc-synth-2',
            epoch: 2,
            workflowId: 'wf-decision',
            runId: 'run-synth-2',
            eventIds: ['ev-1', 'ev-2'],
            actionIds: ['act-1'],
          },
          isSynthetic: true,
          approvedForExternalExport: true,
          contestProofStatus: 'PENDING_CONTEST_PROOF',
          activeDurationMs: 250,
          waitingDurationMs: 800,
          skippedSteps: ['notification_sms:na'],
          recoveryEvents: ['retry:lease_reclaimed'],
          sourceLimitations: [],
          evidenceCoverageRatio: 0.8,
        }}
        metrics={{
          totalAttempts: 4,
          totalRetries: 1,
          totalPromptTokens: 400,
          totalCompletionTokens: 150,
          totalCostUsd: 0.0125,
          queueMaxAgeSeconds: 18,
          healthyLeaseCount: 3,
          staleLeaseCount: 1,
          p50ActionMs: 210,
          p95ActionMs: 420,
          disputedOutcomesCount: 1,
          localizedFailuresCount: 0,
          budgetExhaustedManualFallbackCases: ['case-budget-9'],
        }}
        onExportSyntheticTrace={onExport}
        onDrainRetryQueue={onRetry}
      />,
    );

    expect(screen.getByRole('alert')).toHaveTextContent('case-budget-9');
    fireEvent.click(screen.getByRole('button', { name: 'Export Synthetic Trace' }));
    expect(onExport).toHaveBeenCalledWith('case-synth-2');
    fireEvent.click(screen.getByRole('button', { name: 'Retry Pending Trace Export' }));
    expect(onRetry).toHaveBeenCalled();
  });
});
