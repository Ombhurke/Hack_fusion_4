export interface V4TaskMilestones {
  receiptAt?: string | null;
  acceptedAt?: string | null;
  promisedCompletionAt?: string | null;
  actualCompletedAt?: string | null;
}

export interface V4TaskHistoryItem {
  eventKind: string;
  actorId: string;
  note: string;
  occurredAt: string;
}

export interface V4WorkOrderTaskView {
  workOrderId: string;
  taskId: string;
  title: string;
  workCode: string;
  owningOfficerId: string;
  responsiblePartyId?: string | null;
  rubricId: string;
  dueAt: string;
  taskRevision: number;
  dependsOnTaskIds: string[];
  status: string;
  milestones: V4TaskMilestones;
  officerReviewed: boolean;
  reviewedMessageVersion?: string | null;
  dispatchDedupKey?: string | null;
  blockerReasons: string[];
  evidenceRefs: string[];
  history: V4TaskHistoryItem[];
}
