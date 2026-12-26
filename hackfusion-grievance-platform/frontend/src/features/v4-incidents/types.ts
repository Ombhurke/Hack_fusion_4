export type V4IncidentProjectionState =
  | 'INVESTIGATION'
  | 'ACTIVE_WORK'
  | 'RESTORATION_REPORTED'
  | 'VERIFYING'
  | 'PARTIAL'
  | 'VERIFIED'
  | 'FAILED'
  | 'UNCERTAIN'
  | 'RECURRENCE';

export interface V4TaskStatusSummary {
  taskId: string;
  departmentCode: string;
  status: string;
  affectedSegment?: string | null;
}

export interface V4IncidentMapFeature {
  incidentId: string;
  scopeRevision: number;
  title: string;
  departmentCode: string;
  leadOwnerId: string;
  projectionState: V4IncidentProjectionState;
  lat?: number | null;
  lon?: number | null;
  coordinatesVisible: boolean;
  mergeRationale: string;
  affectedScopeLabel: string;
  linkedCaseCount: number;
  failedSegments: string[];
  perTaskStatuses: V4TaskStatusSummary[];
  authorizedActions: string[];
  suppressedFromPublic: boolean;
}

export interface V4MapAndListProjection {
  viewerRole: string;
  viewerDepartmentCode?: string | null;
  mapFeatures: V4IncidentMapFeature[];
  listItems: V4IncidentMapFeature[];
  suppressedGroupsCount: number;
  suppressionNotice?: string | null;
}
