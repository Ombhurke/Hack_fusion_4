import { describe, expect, it } from 'vitest'
import type { V4CoordinationSnapshotDto } from '../v4-portals/v4ApiClient'
import { deriveOfficerWorkflowStage } from './officerWorkflowStage'

function makeSnap(overrides: Partial<V4CoordinationSnapshotDto> = {}): V4CoordinationSnapshotDto {
  return {
    caseId: 'case-1',
    trackingRef: 'LS-2026-TEST0001',
    officialStatus: 'ASSIGNED',
    departmentCode: 'D002',
    departmentId: 'dept-1',
    workOrderRevision: 1,
    epoch: 1,
    threadStatus: 'WAITING',
    checkpointCursor: 'a06:AWAITING_OFFICER_APPROVAL',
    contactMatchStatus: 'matched',
    contactMatchNote: 'Matched.',
    contractStatusLabel: 'Coordination contact only',
    contacts: [],
    mailbox: {
      connected: true,
      status: 'connected',
      deliveryMode: 'live',
      deliveryNotice: 'live',
      canSendLive: true,
    },
    citizenAttachments: [],
    drafts: [],
    dispatches: [],
    communications: [],
    timers: {
      reminderCount: 0,
      maxReminders: 2,
      ackOverdue: false,
      commitmentOverdue: false,
    },
    nextRequiredAction: 'Approve work order.',
    ...overrides,
  }
}

describe('deriveOfficerWorkflowStage', () => {
  it('never displays legacy AI work complete while V4 thread is active or waiting', () => {
    const completedLegacyRun = {
      id: 'run-1',
      status: 'completed' as const,
      published_revision_number: 1,
      model_provider: 'gemini',
      model_name: 'gemini-3.5-flash-lite',
      steps_used: 2,
      tool_calls_used: 3,
      duration_ms: 1200,
      tool_summary: [],
      resumable: false,
      created_at: '2026-12-26T20:00:00Z',
    } as never

    const stage = deriveOfficerWorkflowStage({
      canonicalStatus: 'RESOLUTION_PENDING_REVIEW',
      snap: makeSnap({
        officialStatus: 'RESOLUTION_PENDING_REVIEW',
        checkpointCursor: 'b05:CITIZEN_UNCERTAIN_OR_LATE_REVIEW',
        consultationSummary: {
          cycleId: 'cyc-1',
          status: 'ACTIVE',
          evidenceVersion: 1,
          citizenDueIso: '2026-12-29T21:11:33Z',
          officialSlaDueIso: '2026-12-31T18:30:00Z',
          replyCount: 1,
          latestOutcome: 'unsure',
          waitActive: false,
        },
      }),
      latestRun: completedLegacyRun,
    })

    expect(stage.label).toBe('Action required')
    expect(stage.label).not.toBe('AI work complete')
    expect(stage.blocker).toContain('unsure')
    expect(stage.source).toBe('v4')
  })

  it('distinguishes AI working, waiting external, awaiting citizen, and failed cleanly', () => {
    expect(
      deriveOfficerWorkflowStage({
        canonicalStatus: 'ASSIGNED',
        snap: makeSnap({ threadStatus: 'RUNNING', checkpointCursor: 'a03:INVESTIGATING' }),
      }).label,
    ).toBe('AI working')

    expect(
      deriveOfficerWorkflowStage({
        canonicalStatus: 'IN_PROGRESS',
        snap: makeSnap({
          officialStatus: 'IN_PROGRESS',
          checkpointCursor: 'a07:AWAITING_FIELD_RESPONSE',
          dispatches: [
            {
              dispatchId: 'd-1',
              workOrderId: 'wo-1',
              responsiblePartyId: 'WS-002',
              recipientEmail: 'coord@example.org',
              contactVersion: 'v1',
              sendMode: 'live',
              sendStatus: 'SENT',
              rfc822MessageId: '<m1>',
              createdAtIso: '2026-12-26T20:00:00Z',
            },
          ],
        }),
      }).label,
    ).toBe('Waiting for external reply')

    expect(
      deriveOfficerWorkflowStage({
        canonicalStatus: 'RESOLUTION_PENDING_REVIEW',
        snap: makeSnap({
          officialStatus: 'RESOLUTION_PENDING_REVIEW',
          checkpointCursor: 'b05:AWAITING_CITIZEN_VERIFICATION',
          consultationSummary: {
            cycleId: 'cyc-1',
            status: 'ACTIVE',
            evidenceVersion: 1,
            citizenDueIso: '2026-12-29T21:11:33Z',
            officialSlaDueIso: '2026-12-31T18:30:00Z',
            replyCount: 0,
            waitActive: true,
          },
        }),
      }).label,
    ).toBe('Awaiting citizen')

    expect(
      deriveOfficerWorkflowStage({
        canonicalStatus: 'ASSIGNED',
        snap: makeSnap({ threadStatus: 'FAILED', checkpointCursor: 'a07:ERROR' }),
      }).label,
    ).toBe('Failed')
  })
})
