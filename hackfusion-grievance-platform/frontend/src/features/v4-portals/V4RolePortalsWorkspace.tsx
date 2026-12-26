/**
 * B09 unified role portal host composing all 7 signed Developer A panels
 * alongside all 8 Developer B panels without duplicating A's policy engine.
 */

import { useState } from 'react'
import { V4DecisionPanel } from '../v4-decision'
import { V4DirectoryReviewAndEligibilityPanel } from '../v4-directory'
import { V4DispatchAndReplyPanel } from '../v4-dispatch'
import { V4IncidentMapAndGroupsPanel } from '../v4-incidents'
import { V4ReopenAndReassignmentPanel } from '../v4-reopen'
import { V4TraceAndTelemetryPanel } from '../v4-trace'
import { V4WorkOrdersPanel } from '../v4-work-orders'
import { ProofAssessmentChecklist } from '../v4-assessment'
import { CitizenConsultationCard, type ConsultationLocale } from '../v4-consultation'
import { CoverageAndLocalFailurePanel } from '../v4-coverage'
import { MilestoneNoticeWidget } from '../v4-notices'
import { ProofPackageViewer } from '../v4-proof'
import { RecurrenceWatchPanel } from '../v4-recurrence'
import { IndependentReviewDeskPanel } from '../v4-review'
import { EmployeePolicyStudioPanel } from '../v4-studio'

export type V4PortalRole = 'citizen' | 'officer' | 'supervisor' | 'admin'

export interface V4RolePortalsWorkspaceProps {
  initialRole?: V4PortalRole
  locale?: ConsultationLocale
  isSimulationMode?: boolean
  canPublishPolicy?: boolean
}

export function V4RolePortalsWorkspace({
  initialRole = 'officer',
  locale = 'en',
  isSimulationMode = true,
  canPublishPolicy = false,
}: V4RolePortalsWorkspaceProps) {
  const [role, setRole] = useState<V4PortalRole>(initialRole)
  const roles: V4PortalRole[] = ['citizen', 'officer', 'supervisor', 'admin']

  return (
    <div className="mx-auto w-full max-w-6xl space-y-4 p-4 text-slate-900">
      {isSimulationMode ? (
        <div
          role="status"
          className="rounded-lg border border-amber-300 bg-amber-50 px-3 py-2 text-xs font-medium text-amber-950"
        >
          Simulation / integration preview — live write actions remain gated behind registered backend adapters.
        </div>
      ) : null}

      <header className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-200 pb-3">
        <div>
          <h1 className="text-lg font-semibold text-slate-900">LokSuno v4 Workspace</h1>
          <p className="text-xs text-slate-600">
            Role-scoped verification, fieldwork, policy decisions, and audit traces
          </p>
        </div>
        <nav aria-label="Portal role view" className="flex flex-wrap gap-2">
          {roles.map((r) => (
            <button
              key={r}
              type="button"
              aria-pressed={role === r}
              onClick={() => setRole(r)}
              className={`rounded-lg border px-3 py-1.5 text-xs font-medium capitalize focus:outline-none focus:ring-2 focus:ring-[#24586D] ${
                role === r
                  ? 'border-[#24586D] bg-[#24586D] text-white'
                  : 'border-slate-300 bg-white text-slate-800 hover:bg-slate-50'
              }`}
            >
              {r}
            </button>
          ))}
        </nav>
      </header>

      {role === 'citizen' ? (
        <div className="space-y-4">
          <CitizenConsultationCard
            trackingRef="LS-SIM-W02Z"
            cycleId="cyc-sim-1"
            evidenceVersion={1}
            locale={locale}
            officialSlaDueIso="2026-12-28T18:00:00+05:30"
            acknowledgementDueIso="2026-12-26T09:00:00+05:30"
            committedCompletionIso="2026-12-27T18:00:00+05:30"
            citizenDueIso="2027-01-01T09:00:00+05:30"
          />
          <ProofPackageViewer
            packageId="pkg-sim-w02"
            version={1}
            caseId="LS-SIM-W02Z"
            consultationDueIso="2027-01-01T09:00:00+05:30"
            items={[]}
            readOnly
          />
          <MilestoneNoticeWidget
            receipts={[
              {
                actionId: 'act-sim-1',
                channel: 'in_app',
                receiptStatus: 'delivered',
                templateRevision: 'v4-notice-tpl-1.0.0',
                recordedAtIso: '2026-12-25T09:00:00+05:30',
                deliveredAtIso: '2026-12-25T09:00:00+05:30',
                previewMessage: 'Repair reported • please verify for case LS-SIM-W02Z.',
              },
            ]}
          />
        </div>
      ) : null}

      {role === 'officer' ? (
        <div className="space-y-4">
          <V4DecisionPanel
            preview={{
              packetId: 'pkt-sim-1',
              packetVersion: 1,
              packetDigest: 'a'.repeat(64),
              caseId: 'LS-SIM-R01A',
              epoch: 1,
              controllingRuleId: 'R03',
              recommendedStatus: 'HELD',
              canAutoResolveDigital: false,
              canCommitPhysical: false,
              blockers: [
                {
                  ruleId: 'R03',
                  blockerCode: 'MISSING_REQUIRED_PROOF',
                  explanation: 'After-repair road photo required before consultation.',
                  requiredFact: 'Verified after-repair image',
                  wayOut: 'Upload fresh uncropped road photo matching reported segment.',
                },
              ],
              evidenceRefs: [],
            }}
          />
          <ProofPackageViewer
            packageId="pkg-sim-r01"
            version={1}
            caseId="LS-SIM-R01A"
            items={[]}
          />
          <ProofAssessmentChecklist
            verdict="insufficient"
            rubricVersion="roads-rubric-v1.0.0"
            promptVersion="proof-compare-prompt-v1.0.0"
            supportedFacts={[]}
            missingFacts={['After-repair road photograph missing.']}
            disputedFacts={[]}
            requiredNextCheck="Upload after-repair photograph matching reported road segment."
          />
          <V4WorkOrdersPanel
            planId="plan-sim-1"
            planRevision={1}
            viewerRole="officer"
            tasks={[]}
          />
          <V4DispatchAndReplyPanel
            dispatch={{
              dispatchId: 'dsp-sim-1',
              workOrderId: 'wo-sim-1',
              taskId: 'task-sim-1',
              responsiblePartyId: 'party-sim-1',
              sendMode: 'MANUAL_COPY',
              sendStatus: 'NOT_CONFIGURED',
              recipientEmail: 'duty@example.invalid',
              contactVersion: 'rev-1',
              messageVersion: 'msg-v1',
              messageDigest: 'b'.repeat(64),
              reminderCount: 0,
              maxReminders: 3,
              statusNote: 'Mail connector disabled; manual dispatch available.',
            }}
            replies={[]}
            escalations={[]}
          />
          <V4IncidentMapAndGroupsPanel
            projection={{
              viewerRole: 'officer',
              mapFeatures: [],
              listItems: [],
              suppressedGroupsCount: 0,
            }}
          />
        </div>
      ) : null}

      {role === 'supervisor' ? (
        <div className="space-y-4">
          <CoverageAndLocalFailurePanel
            cycleId="cyc-sim-w02"
            evidenceVersion={1}
            eligibleCount={5}
            respondedCount={4}
            confirmedCount={3}
            partialCount={0}
            deniedCount={1}
            unsureCount={0}
            timedOutCount={1}
            unreachableCount={0}
            unresolvedSegments={['branch-b']}
            followupProposals={[
              "Targeted follow-up inspection recommended for segment 'branch-b'.",
            ]}
          />
          <IndependentReviewDeskPanel
            packetId="pkt-sim-rev"
            packetVersion={1}
            packetDigest={'c'.repeat(64)}
            status="HOLD_NO_REVIEWER"
            blockers={['NO_ELIGIBLE_REVIEWER']}
            priorFailedRepairs={2}
            canSubmit={false}
          />
          <V4ReopenAndReassignmentPanel
            assignment={{
              caseId: 'LS-SIM-R01A',
              policyProfile: 'contest',
              priorEpoch: 1,
              newEpoch: 2,
              outcome: 'ESCALATED_UNSTAFFED_QUEUE',
              preservedOriginalCreatedAt: '2026-12-20T09:00:00+05:30',
              preservedAttemptCount: 2,
              assignedOwnerId: null,
              priorOwnerExcluded: true,
              priorOwnerId: 'officer-1',
              escalatedSupervisorQueue: 'supervisor-d001-queue',
              cancelledTimerIds: [],
              cancelledWorkOrderIds: [],
              freshConsultationPossible: true,
              requiresIndependentReview: true,
              rationale: 'No alternate active officer in scope; escalated to supervisor queue.',
              excludedCandidates: [],
            }}
          />
          <RecurrenceWatchPanel
            watchId="wtc-sim-1"
            assetOrSegmentId="SEG-W01-MKT"
            expiresAtIso="2027-01-24T09:00:00+05:30"
            active
            candidates={[]}
          />
        </div>
      ) : null}

      {role === 'admin' ? (
        <div className="space-y-4">
          <EmployeePolicyStudioPanel canPublish={canPublishPolicy} />
          <V4DirectoryReviewAndEligibilityPanel
            eligibleCards={[]}
            exclusions={[]}
            canPublishDirectory={false}
            canSelectContractor={false}
          />
          <V4TraceAndTelemetryPanel
            trace={{
              correlation: {
                caseId: 'LS-SIM-R01A',
                incidentId: null,
                workflowId: 'wf-sim-1',
                runId: 'run-sim-1',
                epoch: 1,
                eventIds: [],
                actionIds: [],
              },
              contestProofStatus: 'PENDING_CONTEST_PROOF',
              isSynthetic: true,
              approvedForExternalExport: false,
              activeDurationMs: 0,
              waitingDurationMs: 0,
              evidenceCoverageRatio: null,
              skippedSteps: [],
              recoveryEvents: [],
              sourceLimitations: ['Synthetic preview only; remote trace link pending staging.'],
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
          />
        </div>
      ) : null}
    </div>
  )
}
