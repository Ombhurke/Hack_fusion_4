export interface V4DispatchView {
  dispatchId: string;
  workOrderId: string;
  taskId: string;
  responsiblePartyId: string;
  recipientEmail: string;
  contactVersion: string;
  messageVersion: string;
  messageDigest: string;
  sendMode: 'MANUAL_COPY' | 'MANUAL_LOGGED' | 'SANDBOX' | 'GMAIL_OAUTH';
  sendStatus: string;
  ackDueAt?: string | null;
  commitmentDueAt?: string | null;
  reminderCount: number;
  maxReminders: number;
  statusNote?: string | null;
}

export interface V4ReplyView {
  correlationStatus: 'MATCHED' | 'QUARANTINED' | 'DUPLICATE_IGNORED';
  quarantineReason?: string | null;
  replyCategory?: 'accepted' | 'declined' | 'blocked' | 'completed' | 'unclear' | 'unrelated' | null;
  sanitizedSummary: string;
  proofVerified: boolean;
  completionRequiresProof: boolean;
}

export interface V4EscalationView {
  escalationId: string;
  reasonCode: string;
  ownerId: string;
  dueAt: string;
  status: string;
}
