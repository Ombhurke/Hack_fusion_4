'use client'
import React from 'react';
import type { V4TelemetrySummaryView, V4TracePanelView } from './types';

export interface V4TraceAndTelemetryPanelProps {
  trace: V4TracePanelView;
  metrics: V4TelemetrySummaryView;
  onExportSyntheticTrace?: (caseId: string) => void;
  onDrainRetryQueue?: () => void;
}

export const V4TraceAndTelemetryPanel: React.FC<V4TraceAndTelemetryPanelProps> = ({
  trace,
  metrics,
  onExportSyntheticTrace,
  onDrainRetryQueue,
}) => {
  const canExport = trace.isSynthetic && trace.approvedForExternalExport;
  const coverageLabel =
    trace.evidenceCoverageRatio === null
      ? 'Not measured'
      : `${Math.round(trace.evidenceCoverageRatio * 100)}%`;

  return (
    <section
      aria-label="Unified Execution Trace and Telemetry"
      className="space-y-4 rounded-lg border border-slate-200 bg-white p-4 shadow-sm"
    >
      <div className="flex flex-wrap items-start justify-between gap-2 border-b border-slate-100 pb-3">
        <div>
          <h2 className="text-base font-semibold text-slate-900">
            Trace {trace.correlation.runId} (Epoch {trace.correlation.epoch})
          </h2>
          <p className="text-xs text-slate-600">
            Case: {trace.correlation.caseId} • Incident: {trace.correlation.incidentId ?? 'None'} •
            Workflow: {trace.correlation.workflowId}
          </p>
        </div>
        <span className="rounded border border-slate-300 bg-slate-100 px-2 py-0.5 text-xs font-semibold text-slate-900">
          {trace.contestProofStatus}
        </span>
      </div>

      <div className="grid gap-2 text-xs text-slate-700 sm:grid-cols-3">
        <div>Active execution: {trace.activeDurationMs} ms</div>
        <div>Waiting duration: {trace.waitingDurationMs} ms</div>
        <div>Evidence coverage: {coverageLabel}</div>
        <div>Events linked: {trace.correlation.eventIds.length}</div>
        <div>Actions linked: {trace.correlation.actionIds.length}</div>
        <div>External trace ID: {trace.externalTraceId ?? 'Local audit only'}</div>
      </div>

      {trace.skippedSteps.length > 0 && (
        <div className="text-xs text-slate-700">
          Skipped steps: {trace.skippedSteps.join(', ')}
        </div>
      )}

      {trace.recoveryEvents.length > 0 && (
        <div className="text-xs text-slate-700">
          Recovery steps: {trace.recoveryEvents.join(', ')}
        </div>
      )}

      {trace.sourceLimitations.length > 0 && (
        <div role="status" className="rounded border border-amber-200 bg-amber-50 p-2 text-xs">
          Limitations: {trace.sourceLimitations.join('; ')}
        </div>
      )}

      <div
        role="region"
        aria-label="Measured Telemetry Summary"
        className="grid gap-2 rounded border border-slate-200 bg-slate-50 p-3 text-xs text-slate-800 sm:grid-cols-3"
      >
        <div>Attempts / Retries: {metrics.totalAttempts} / {metrics.totalRetries}</div>
        <div>Tokens: {metrics.totalPromptTokens + metrics.totalCompletionTokens}</div>
        <div>Measured Cost: ${metrics.totalCostUsd.toFixed(4)}</div>
        <div>p50 Action: {metrics.p50ActionMs === null ? 'Unmeasured' : `${metrics.p50ActionMs} ms`}</div>
        <div>p95 Action: {metrics.p95ActionMs === null ? 'Unmeasured' : `${metrics.p95ActionMs} ms`}</div>
        <div>
          Leases (OK/Stale): {metrics.healthyLeaseCount} / {metrics.staleLeaseCount}
        </div>
      </div>

      {metrics.budgetExhaustedManualFallbackCases.length > 0 && (
        <div role="alert" className="rounded border border-rose-200 bg-rose-50 p-2.5 text-xs">
          Budget fallback to manual queue:{' '}
          {metrics.budgetExhaustedManualFallbackCases.join(', ')}
        </div>
      )}

      <div className="flex flex-wrap gap-2">
        {onExportSyntheticTrace && (
          <button
            type="button"
            disabled={!canExport}
            onClick={() => onExportSyntheticTrace(trace.correlation.caseId)}
            className="rounded border border-slate-900 bg-slate-900 px-3 py-1.5 text-xs font-medium text-white disabled:cursor-not-allowed disabled:border-slate-200 disabled:bg-slate-200 disabled:text-slate-500"
          >
            Export Synthetic Trace
          </button>
        )}
        {trace.contestProofStatus === 'PENDING_CONTEST_PROOF' && onDrainRetryQueue && (
          <button
            type="button"
            onClick={onDrainRetryQueue}
            className="rounded border border-amber-400 bg-amber-50 px-3 py-1.5 text-xs font-medium text-amber-900"
          >
            Retry Pending Trace Export
          </button>
        )}
      </div>
    </section>
  );
};
