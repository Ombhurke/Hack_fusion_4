import React, { useMemo, useState } from 'react';
import type { V4IncidentMapFeature, V4MapAndListProjection } from './types';

export interface V4IncidentMapAndGroupsPanelProps {
  projection: V4MapAndListProjection;
  onLinkCase?: (incidentId: string) => void;
  onSplitCase?: (incidentId: string) => void;
  onReviewMatch?: (incidentId: string) => void;
}

type ViewMode = 'both' | 'map' | 'list';

const STATE_BADGE_CLASS: Record<string, string> = {
  INVESTIGATION: 'bg-[var(--ls-surface-subtle)] text-[var(--ls-ink)] border-[var(--ls-border-strong)]',
  ACTIVE_WORK: 'bg-[var(--ls-state-warning-bg)] text-[var(--ls-state-warning-fg)] border-[var(--ls-state-warning-border)]',
  RESTORATION_REPORTED: 'bg-[var(--ls-state-info-bg)] text-[var(--ls-state-info-fg)] border-[var(--ls-state-info-border)]',
  VERIFYING: 'bg-[var(--ls-state-info-bg)] text-[var(--ls-state-info-fg)] border-[var(--ls-state-info-border)]',
  PARTIAL: 'bg-orange-100 text-orange-900 border-orange-300',
  VERIFIED: 'bg-[var(--ls-state-success-bg)] text-[var(--ls-state-success-fg)] border-[var(--ls-state-success-border)]',
  FAILED: 'bg-[var(--ls-state-danger-bg)] text-[var(--ls-state-danger-fg)] border-[var(--ls-state-danger-border)]',
  UNCERTAIN: 'bg-yellow-100 text-yellow-900 border-yellow-300',
  RECURRENCE: 'bg-[var(--ls-state-danger-bg)] text-[var(--ls-state-danger-fg)] border-[var(--ls-state-danger-border)]',
};

function projectPinPosition(
  feature: V4IncidentMapFeature,
  bounds: { minLat: number; maxLat: number; minLon: number; maxLon: number },
): { xPct: number; yPct: number } {
  const lat = feature.lat ?? (bounds.minLat + bounds.maxLat) / 2;
  const lon = feature.lon ?? (bounds.minLon + bounds.maxLon) / 2;
  const latSpan = Math.max(0.005, bounds.maxLat - bounds.minLat);
  const lonSpan = Math.max(0.005, bounds.maxLon - bounds.minLon);
  const xPct = Math.min(90, Math.max(10, ((lon - bounds.minLon) / lonSpan) * 80 + 10));
  const yPct = Math.min(90, Math.max(10, (1 - (lat - bounds.minLat) / latSpan) * 80 + 10));
  return { xPct, yPct };
}

export const V4IncidentMapAndGroupsPanel: React.FC<V4IncidentMapAndGroupsPanelProps> = ({
  projection,
  onLinkCase,
  onSplitCase,
  onReviewMatch,
}) => {
  const [viewMode, setViewMode] = useState<ViewMode>('both');
  const [selectedIncidentId, setSelectedIncidentId] = useState<string | null>(
    projection.listItems[0]?.incidentId ?? null,
  );

  const visibleFeatures = projection.mapFeatures;
  const visibleList = projection.listItems;

  const coordFeatures = useMemo(
    () => visibleFeatures.filter((f) => f.coordinatesVisible && f.lat != null && f.lon != null),
    [visibleFeatures],
  );

  const bounds = useMemo(() => {
    if (coordFeatures.length === 0) {
      return { minLat: 19.14, maxLat: 19.19, minLon: 77.29, maxLon: 77.35 };
    }
    const lats = coordFeatures.map((f) => f.lat as number);
    const lons = coordFeatures.map((f) => f.lon as number);
    return {
      minLat: Math.min(...lats),
      maxLat: Math.max(...lats),
      minLon: Math.min(...lons),
      maxLon: Math.max(...lons),
    };
  }, [coordFeatures]);

  const selectedItem =
    visibleList.find((item) => item.incidentId === selectedIncidentId) ?? visibleList[0] ?? null;

  return (
    <section
      aria-label="Shared Incident Map and Groups"
      className="rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface)] p-4 shadow-sm"
    >
      <div className="mb-3 flex flex-wrap items-center justify-between gap-2 border-b border-[var(--ls-divider)] pb-3">
        <div>
          <h2 className="text-base font-semibold text-[var(--ls-heading)]">
            Shared Incident Coordination
          </h2>
          <p className="text-xs text-[var(--ls-ink-secondary)]">
            Viewer role: <span className="font-medium">{projection.viewerRole}</span>
            {projection.viewerDepartmentCode ? ` (${projection.viewerDepartmentCode})` : ''}
          </p>
        </div>

        <div role="group" aria-label="Incident View Mode" className="inline-flex rounded-md border border-[var(--ls-border)]">
          {(['both', 'map', 'list'] as const).map((mode) => (
            <button
              key={mode}
              type="button"
              aria-pressed={viewMode === mode}
              onClick={() => setViewMode(mode)}
              className={`px-3 py-1.5 text-xs font-medium capitalize focus:outline-none focus:ring-2 focus:ring-sky-600 ${
                viewMode === mode
                  ? 'bg-[var(--ls-brand)] text-[var(--ls-on-brand)]'
                  : 'bg-[var(--ls-surface)] text-[var(--ls-ink-secondary)] hover:bg-[var(--ls-surface-subtle)]'
              }`}
            >
              {mode === 'both' ? 'Map & List' : mode}
            </button>
          ))}
        </div>
      </div>

      {projection.suppressedGroupsCount > 0 && (
        <div
          role="status"
          className="mb-3 rounded-md border border-[var(--ls-state-warning-border)] bg-[var(--ls-state-warning-bg)] px-3 py-2 text-xs text-[var(--ls-state-warning-fg)]"
        >
          {projection.suppressionNotice ??
            `${projection.suppressedGroupsCount} sensitive or small identifying group(s) suppressed.`}
        </div>
      )}

      {visibleList.length === 0 ? (
        <p className="rounded-md bg-[var(--ls-surface-subtle)] p-4 text-sm text-[var(--ls-ink-secondary)]">
          No incident groups visible for the current scope.
        </p>
      ) : (
        <div className="grid gap-4 lg:grid-cols-2">
          {(viewMode === 'both' || viewMode === 'map') && (
            <div
              role="region"
              aria-label="Incident Coordinate Map"
              className="rounded-md border border-[var(--ls-border)] bg-[var(--ls-surface-subtle)] p-3"
            >
              <div className="mb-2 flex items-center justify-between">
                <span className="text-xs font-semibold uppercase tracking-wide text-[var(--ls-ink-secondary)]">
                  Spatial Incident Projection
                </span>
                <span className="text-xs text-[var(--ls-muted)]">
                  {coordFeatures.length} georeferenced marker(s)
                </span>
              </div>

              {coordFeatures.length === 0 ? (
                <div className="flex h-48 items-center justify-center rounded border border-dashed border-[var(--ls-border-strong)] bg-[var(--ls-surface)] p-4 text-center text-xs text-[var(--ls-ink-secondary)]">
                  Exact map pins hidden or unavailable for privacy/scope. Use the accessible list
                  view for incident groups and task state.
                </div>
              ) : (
                <div className="relative h-56 w-full overflow-hidden rounded border border-[var(--ls-border-strong)] bg-[var(--ls-surface)]">
                  <svg
                    viewBox="0 0 100 100"
                    className="h-full w-full"
                    aria-hidden="true"
                  >
                    <line x1="0" y1="50" x2="100" y2="50" stroke="#e2e8f0" strokeWidth="0.6" />
                    <line x1="50" y1="0" x2="50" y2="100" stroke="#e2e8f0" strokeWidth="0.6" />
                  </svg>
                  {coordFeatures.map((feat) => {
                    const pos = projectPinPosition(feat, bounds);
                    const isSelected = feat.incidentId === selectedItem?.incidentId;
                    return (
                      <button
                        key={feat.incidentId}
                        type="button"
                        aria-label={`Map pin ${feat.incidentId} ${feat.projectionState}`}
                        aria-pressed={isSelected}
                        onClick={() => setSelectedIncidentId(feat.incidentId)}
                        style={{ left: `${pos.xPct}%`, top: `${pos.yPct}%` }}
                        className={`-translate-x-1/2 -translate-y-1/2 absolute rounded-full border px-2 py-0.5 text-[11px] font-semibold shadow-sm focus:outline-none focus:ring-2 focus:ring-sky-600 ${
                          isSelected
                            ? 'border-sky-800 bg-sky-700 text-white'
                            : 'border-slate-700 bg-[var(--ls-surface)] text-[var(--ls-heading)] hover:bg-[var(--ls-surface-subtle)]'
                        }`}
                      >
                        {feat.linkedCaseCount} cases
                      </button>
                    );
                  })}
                </div>
              )}
            </div>
          )}

          {(viewMode === 'both' || viewMode === 'list') && (
            <div
              role="region"
              aria-label="Incident Groups List"
              className="space-y-3"
            >
              {visibleList.map((item) => {
                const isSelected = item.incidentId === selectedItem?.incidentId;
                const badgeCls =
                  STATE_BADGE_CLASS[item.projectionState] ??
                  'bg-[var(--ls-surface-subtle)] text-[var(--ls-ink)] border-[var(--ls-border-strong)]';
                return (
                  <article
                    key={item.incidentId}
                    className={`rounded-md border p-3 transition-colors ${
                      isSelected ? 'border-sky-600 bg-[var(--ls-state-info-bg)]' : 'border-[var(--ls-border)] bg-[var(--ls-surface)]'
                    }`}
                  >
                    <div className="flex flex-wrap items-start justify-between gap-2">
                      <button
                        type="button"
                        onClick={() => setSelectedIncidentId(item.incidentId)}
                        className="text-left text-sm font-semibold text-[var(--ls-heading)] underline-offset-2 hover:underline focus:outline-none focus:ring-2 focus:ring-sky-600"
                      >
                        {item.incidentId} (rev {item.scopeRevision})
                      </button>
                      <span className={`rounded border px-2 py-0.5 text-[11px] font-semibold ${badgeCls}`}>
                        {item.projectionState}
                      </span>
                    </div>

                    <p className="mt-1 text-xs text-[var(--ls-ink-secondary)]">{item.mergeRationale}</p>
                    <p className="mt-1 text-xs text-[var(--ls-ink-secondary)]">
                      <span className="font-medium">Scope:</span> {item.affectedScopeLabel} •{' '}
                      <span className="font-medium">Lead:</span> {item.departmentCode} (
                      {item.leadOwnerId}) •{' '}
                      <span className="font-medium">Linked cases:</span> {item.linkedCaseCount}
                    </p>

                    {item.failedSegments.length > 0 && (
                      <p className="mt-1 text-xs font-medium text-[var(--ls-state-danger-fg)]">
                        Failed segments: {item.failedSegments.join(', ')}
                      </p>
                    )}

                    <div className="mt-2 flex flex-wrap gap-1.5" aria-label="Departmental task statuses">
                      {item.perTaskStatuses.map((task) => (
                        <span
                          key={task.taskId}
                          className="rounded border border-[var(--ls-border)] bg-[var(--ls-surface-subtle)] px-2 py-0.5 text-[11px] text-[var(--ls-ink-secondary)]"
                        >
                          {task.departmentCode}: {task.status}
                          {task.affectedSegment ? ` (${task.affectedSegment})` : ''}
                        </span>
                      ))}
                    </div>

                    <div className="mt-3 flex flex-wrap gap-2">
                      {item.authorizedActions.includes('link_case') && onLinkCase && (
                        <button
                          type="button"
                          onClick={() => onLinkCase(item.incidentId)}
                          className="rounded border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-2.5 py-1 text-xs font-medium text-[var(--ls-ink)] hover:bg-[var(--ls-surface-subtle)] focus:outline-none focus:ring-2 focus:ring-sky-600"
                        >
                          Link Case
                        </button>
                      )}
                      {item.authorizedActions.includes('split_case') && onSplitCase && (
                        <button
                          type="button"
                          onClick={() => onSplitCase(item.incidentId)}
                          className="rounded border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-2.5 py-1 text-xs font-medium text-[var(--ls-ink)] hover:bg-[var(--ls-surface-subtle)] focus:outline-none focus:ring-2 focus:ring-sky-600"
                        >
                          Split / Unlink
                        </button>
                      )}
                      {item.authorizedActions.includes('review_ambiguous_match') && onReviewMatch && (
                        <button
                          type="button"
                          onClick={() => onReviewMatch(item.incidentId)}
                          className="rounded border border-[var(--ls-state-warning-border)] bg-[var(--ls-state-warning-bg)] px-2.5 py-1 text-xs font-medium text-[var(--ls-state-warning-fg)] hover:bg-[var(--ls-state-warning-bg)] focus:outline-none focus:ring-2 focus:ring-amber-600"
                        >
                          Review Match
                        </button>
                      )}
                    </div>
                  </article>
                );
              })}
            </div>
          )}
        </div>
      )}
    </section>
  );
};
