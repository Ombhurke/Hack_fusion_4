import type { BadgeTone } from '../../components/ui'
import type { DepartmentAiRunRecord } from '../department-ai/types'
import { deriveOfficerAiStatusMeta } from '../department-ai/aiStatus'
import type { V4CoordinationSnapshotDto } from '../v4-portals/v4ApiClient'

export const awaitsWorkOrderDecision = (
  snapshot: Pick<V4CoordinationSnapshotDto, 'workOrderTaskId' | 'workOrderStatus'> | null,
) => Boolean(snapshot?.workOrderTaskId && ['PLANNED', 'REWORK_REQUIRED'].includes(snapshot.workOrderStatus ?? ''))

export type OfficerStageKey =
  | 'ai_working'
  | 'waiting_external'
  | 'awaiting_citizen'
  | 'failed'
  | 'action_required'
  | 'resolved'
  | 'idle'

export interface OfficerWorkflowStageMeta {
  key: OfficerStageKey
  label: string
  tone: BadgeTone
  actor: string
  blocker: string | null
  nextAction: string
  source: 'v4' | 'legacy'
}

/**
 * Derive a single truthful operational stage for the sticky case header.
 * Never reports legacy "AI work complete" while a V4 workflow thread is active/waiting/failed.
 */
export function deriveOfficerWorkflowStage(params: {
  canonicalStatus: string
  snap?: V4CoordinationSnapshotDto | null
  latestRun?: DepartmentAiRunRecord | null
  aiLoadError?: string | null
}): OfficerWorkflowStageMeta {
  const { canonicalStatus, snap, latestRun, aiLoadError } = params
  const statusUpper = (canonicalStatus || '').toUpperCase()

  if (statusUpper === 'RESOLVED' || statusUpper === 'CLOSED') {
    return {
      key: 'resolved',
      label: statusUpper === 'CLOSED' ? 'Closed' : 'Resolved',
      tone: 'success',
      actor: 'Closed record',
      blocker: null,
      nextAction: 'No further action required unless reopened.',
      source: snap?.threadStatus ? 'v4' : 'legacy',
    }
  }

  // Authoritative V4 lifecycle takes precedence whenever a V4 thread or active work order exists
  if (snap && (snap.threadStatus || snap.workOrderTaskId || snap.consultationSummary)) {
    const tStatus = (snap.threadStatus || '').toUpperCase()
    const cursor = snap.checkpointCursor || ''
    const hasOpenDraft = snap.drafts.some(
      (d) => d.sendStatus === 'DRAFT' || d.sendStatus === 'PENDING_APPROVAL',
    )
    const hasFailedDraft = snap.drafts.some((d) => d.sendStatus === 'FAILED')
    const hasInbound = snap.communications.some((c) => c.direction === 'inbound')
    const activeCycle =
      snap.consultationSummary?.status === 'ACTIVE' ? snap.consultationSummary : null

    if (tStatus === 'FAILED' || tStatus === 'DEAD_LETTER') {
      return {
        key: 'failed',
        label: 'Failed',
        tone: 'danger',
        actor: 'Officer review needed',
        blocker: 'An automatic step stopped.',
        nextAction: 'Continue by hand: decide below, or escalate. Details are in Work Orders & Timeline.',
        source: 'v4',
      }
    }

    if (cursor === 'a07:DISPATCH_BLOCKED') {
      return {
        key: 'action_required', label: 'Dispatch paused', tone: 'warning', actor: 'Officer',
        blocker: null, nextAction: snap.nextRequiredAction || 'Review delivery settings and field contacts.',
        source: 'v4',
      }
    }

    if (cursor === 'a06:WORK_ORDER_APPROVED' || cursor === 'a07:DISPATCH_PENDING_ACCEPTANCE') {
      return {
        key: 'ai_working', label: 'Inspection approved', tone: 'info', actor: 'Department AI employee',
        blocker: null, nextAction: cursor === 'a06:WORK_ORDER_APPROVED'
          ? 'The inspection is queued. The agent will select a worker and send the request when eligible.'
          : 'Waiting for the provider to accept the message.',
        source: 'v4',
      }
    }

    if (tStatus === 'RUNNING' || latestRun?.status === 'running') {
      return {
        key: 'ai_working',
        label: 'AI working',
        tone: 'info',
        actor: 'Department AI employee',
        blocker: null,
        nextAction: 'Wait for investigation turn to finish before taking action.',
        source: 'v4',
      }
    }

    if (cursor === 'a06:AWAITING_OFFICER_APPROVAL' || snap.workOrderStatus === 'PLANNED') {
      return {
        key: 'action_required',
        label: 'Action required',
        tone: 'warning',
        actor: 'Assigned officer',
        blocker: !snap.workOrderOwningOfficerId
          ? 'No officer assigned.'
          : 'Work order awaiting approval.',
        nextAction: 'Approve the inspection or request changes.',
        source: 'v4',
      }
    }

    if (hasFailedDraft) {
      return {
        key: 'failed',
        label: 'Failed',
        tone: 'danger',
        actor: 'Assigned officer',
        blocker: 'Outbound email failed to send.',
        nextAction: 'Check Conversation tab and retry or choose another contact.',
        source: 'v4',
      }
    }

    if (
      cursor === 'b05:AWAITING_CITIZEN_VERIFICATION' &&
      activeCycle &&
      activeCycle.replyCount === 0
    ) {
      return {
        key: 'awaiting_citizen',
        label: 'Awaiting citizen',
        tone: 'info',
        actor: 'Citizen',
        blocker: null,
        nextAction: 'Wait for citizen response (silence never closes this case).',
        source: 'v4',
      }
    }

    if (
      cursor === 'b05:CITIZEN_UNCERTAIN_OR_LATE_REVIEW' ||
      activeCycle?.latestOutcome === 'unsure'
    ) {
      return {
        key: 'action_required',
        label: 'Action required',
        tone: 'warning',
        actor: 'Assigned officer',
        blocker:
          activeCycle?.latestOutcome === 'unsure'
            ? "Citizen replied 'unsure' without verified proof."
            : 'Citizen reply was uncertain or late.',
        nextAction: 'Verify evidence, request rework, or escalate in Final Review.',
        source: 'v4',
      }
    }

    if (
      cursor === 'b05:CITIZEN_DISPUTED_ACTION_REQUIRED' ||
      activeCycle?.latestOutcome === 'partial' ||
      activeCycle?.latestOutcome === 'unresolved'
    ) {
      return {
        key: 'action_required',
        label: 'Action required',
        tone: 'danger',
        actor: 'Officer review',
        blocker: `Citizen reported '${activeCycle?.latestOutcome ?? 'dispute'}'.`,
        nextAction: 'Request rework or escalate for independent review.',
        source: 'v4',
      }
    }

    if (cursor === 'b05:CITIZEN_TIMEOUT_ESCALATED_REVIEW') {
      return {
        key: 'action_required',
        label: 'Action required',
        tone: 'warning',
        actor: 'Officer review',
        blocker: 'Citizen verification timed out without reply.',
        nextAction: 'Complete independent review (no auto-closure on silence).',
        source: 'v4',
      }
    }

    if (cursor === 'b05:CITIZEN_CONFIRMED_READY_FOR_OFFICER_FINAL') {
      const blocked = Boolean(snap.resolutionGate && !snap.resolutionGate.canResolve)
      return {
        key: 'action_required',
        label: 'Action required',
        tone: blocked ? 'warning' : 'info',
        actor: 'Assigned officer',
        blocker: blocked ? snap.resolutionGate?.blockingReasons[0] ?? 'Evidence required.' : null,
        nextAction: blocked
          ? 'Satisfy policy evidence requirements in Evidence & Verification.'
          : 'Review and record final decision in Final Review.',
        source: 'v4',
      }
    }

    if (
      cursor === 'a07:AWAITING_FIELD_RESPONSE' ||
      (snap.dispatches.length > 0 && !hasInbound && !snap.proofSummary)
    ) {
      return {
        key: 'waiting_external',
        label: 'Waiting for external reply',
        tone: 'warning',
        actor: 'Field team / Gmail',
        blocker: snap.timers.ackOverdue ? 'Acknowledgement overdue.' : null,
        nextAction: 'The inspection request was sent. Waiting for the field team to reply.',
        source: 'v4',
      }
    }

    if (hasOpenDraft) {
      return {
        key: 'action_required',
        label: 'Action required',
        tone: 'warning',
        actor: 'Assigned officer',
        blocker: snap.mailbox.canSendLive
          ? 'Draft not yet sent.'
          : snap.mailbox.disabledReason ?? 'Department mailbox disconnected.',
        nextAction: 'Review draft and approve send in Conversation.',
        source: 'v4',
      }
    }

    if (tStatus === 'WAITING') {
      return {
        key: 'action_required',
        label: 'Action required',
        tone: 'warning',
        actor: 'Assigned officer',
        blocker: snap.resolutionGate && !snap.resolutionGate.canResolve
          ? snap.resolutionGate.blockingReasons[0] ?? null
          : null,
        nextAction: snap.nextRequiredAction,
        source: 'v4',
      }
    }

    if (tStatus === 'COMPLETED') {
      return {
        key: 'action_required',
        label: 'Action required',
        tone: 'info',
        actor: 'Assigned officer',
        blocker: snap.resolutionGate && !snap.resolutionGate.canResolve
          ? 'Verified evidence or citizen confirmation still required.'
          : null,
        nextAction: snap.nextRequiredAction || 'Coordinate field work or review evidence.',
        source: 'v4',
      }
    }
  }

  // Legacy fallback strictly when no V4 workflow thread exists
  if (aiLoadError) {
    return {
      key: 'idle',
      label: 'Manual handling',
      tone: 'neutral',
      actor: 'Assigned officer',
      blocker: 'AI status unavailable.',
      nextAction: 'Proceed with manual case review.',
      source: 'legacy',
    }
  }

  if (latestRun) {
    const mapped =
      latestRun.status === 'running'
        ? 'RUNNING'
        : latestRun.status === 'waiting_for_input'
          ? 'WAITING_FOR_REVIEW'
          : latestRun.status === 'failed'
            ? 'FAILED'
            : latestRun.status === 'completed'
              ? 'COMPLETED'
              : null
    const meta = deriveOfficerAiStatusMeta(mapped, { grievanceStatus: canonicalStatus })
    const key: OfficerStageKey =
      mapped === 'RUNNING'
        ? 'ai_working'
        : mapped === 'FAILED'
          ? 'failed'
          : mapped === 'WAITING_FOR_REVIEW'
            ? 'action_required'
            : 'action_required'
    return {
      key,
      label: mapped === 'COMPLETED' ? 'Briefing ready' : meta.label,
      tone: meta.tone,
      actor: mapped === 'RUNNING' ? 'Department AI' : 'Assigned officer',
      blocker: mapped === 'FAILED' ? 'AI run failed.' : null,
      nextAction: meta.description,
      source: 'legacy',
    }
  }

  return {
    key: 'idle',
    label: 'Ready for triage',
    tone: 'neutral',
    actor: 'Assigned officer',
    blocker: null,
    nextAction: 'Review case details and assign or start coordination.',
    source: 'legacy',
  }
}
