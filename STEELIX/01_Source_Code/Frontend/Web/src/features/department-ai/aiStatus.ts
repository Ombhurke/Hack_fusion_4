import type { BadgeTone } from '../../components/ui'

export type OfficerAiStatusLabel =
  | 'Queued'
  | 'Investigating'
  | 'Waiting for officer'
  | 'Waiting for supervisor approval'
  | 'AI work complete'
  | 'Blocked'
  | 'Failed'

export interface OfficerAiStatusMeta {
  label: OfficerAiStatusLabel
  tone: BadgeTone
  humanActionNeeded: boolean
  description: string
}

export function deriveOfficerAiStatusMeta(
  workItemStatus?: string | null,
  options?: {
    hasPendingApproval?: boolean
    grievanceStatus?: string | null
    explicitLabel?: string | null
    actorHint?: string | null
  },
): OfficerAiStatusMeta {
  if (options?.hasPendingApproval || options?.explicitLabel === 'Waiting for supervisor approval') {
    return {
      label: 'Waiting for supervisor approval',
      tone: 'warning',
      humanActionNeeded: true,
      description: options?.actorHint || 'Supervisor approval required before execution continues',
    }
  }
  const key = (workItemStatus ?? '').trim().toUpperCase()
  const resolved = ['RESOLVED', 'CLOSED'].includes((options?.grievanceStatus ?? '').trim().toUpperCase())
  if (key === 'QUEUED_FOR_EMPLOYEE') {
    return {
      label: 'Queued',
      tone: 'neutral',
      humanActionNeeded: false,
      description: options?.actorHint || 'Waiting for department AI worker slot',
    }
  }
  if (key === 'RUNNING') {
    return {
      label: 'Investigating',
      tone: 'info',
      humanActionNeeded: false,
      description: options?.actorHint || 'Department AI employee is investigating this case',
    }
  }
  if (key === 'WAITING_FOR_REVIEW' || key === 'ACKNOWLEDGED_BY_STAFF') {
    return {
      label: 'Waiting for officer',
      tone: 'warning',
      humanActionNeeded: true,
      description: options?.actorHint || 'Officer review or follow-up action needed',
    }
  }
  if (key === 'COMPLETED' || key === 'HANDLED') {
    return {
      label: 'AI work complete',
      tone: 'success',
      humanActionNeeded: !resolved,
      description:
        options?.actorHint ||
        (resolved
          ? 'AI briefing complete and grievance is resolved'
          : 'AI briefing complete — awaiting officer resolution'),
    }
  }
  if (key === 'BLOCKED_EMPLOYEE_UNAVAILABLE') {
    return {
      label: 'Blocked',
      tone: 'danger',
      humanActionNeeded: true,
      description:
        options?.actorHint || 'Department AI employee is paused, unpublished, missing, or out of scope',
    }
  }
  if (key === 'FAILED') {
    return {
      label: 'Failed',
      tone: 'danger',
      humanActionNeeded: true,
      description: options?.actorHint || 'AI execution failed; manual handling remains available',
    }
  }
  return {
    label: 'Queued',
    tone: 'neutral',
    humanActionNeeded: false,
    description: options?.actorHint || 'Awaiting AI status update',
  }
}
