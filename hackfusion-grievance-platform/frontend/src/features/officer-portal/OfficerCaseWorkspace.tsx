import React, { useCallback, useContext, useEffect, useState } from 'react'
import { LifecycleEvidenceGallery } from '../../components/LifecycleEvidenceGallery'
import { StatusBadge } from '../../components/ui'
import { translateCanonicalStatus, translatePriorityLevel } from '../../i18n/i18n'
import { useLocale } from '../../i18n/localeContextState'
import {
  getCurrentAccessToken,
  getCurrentCitizenSession,
} from '../../services/authService'
import { StaffScopeContext } from '../../services/staffScopeContext'
import type {
  ConversationPageResponse,
  GrievanceAttachmentItem,
  OfficerResolutionContextResponse,
} from '../../types/citizen'
import type { OfficerQueueCaseCardItem } from '../../types/officer'
import {
  EvidenceAnalysisCard,
  generateOfficerCopilotBrief,
  OfficerCopilotPanel,
  type EvidenceAnalysisResult,
  type OfficerCopilotBrief,
} from '../ai-case'
import { AssignmentControlPanel } from '../assignments'
import { fetchDepartmentStaff } from '../assignments/api'
import { FieldWorkTasksPanel } from '../department-ai/components/FieldWorkTasksPanel'
import { RelatedIncidentsReviewPanel } from '../department-ai/components/RelatedIncidentsReviewPanel'
import { RunActivityPanel } from '../department-ai/components/RunActivityPanel'
import { TriageRoutingReviewCard } from '../department-ai/components/TriageRoutingReviewCard'
import type { DepartmentAiRunRecord, ExecutionEventItem } from '../department-ai/types'
import { fetchOperationalTimeline } from '../event-replay/api'
import { OperationalReplayStudio } from '../event-replay/OperationalReplayStudio'
import type { OperationalReplayResponse } from '../event-replay/types'
import { validateAndDeriveEvidence } from '../evidence-derivatives/api'
import { EvidenceDerivativeGallery } from '../evidence-derivatives/EvidenceDerivativeGallery'
import type { EvidenceValidationResponse } from '../evidence-derivatives/types'
import { RedactionEditor } from '../evidence-redaction/RedactionEditor'
import { fetchAnonymisedGrievance } from '../identity-anonymisation/api'
import { AnonymisationInspector } from '../identity-anonymisation/AnonymisationInspector'
import type { AnonymisedGrievanceProjection, DisclosureAudience } from '../identity-anonymisation/types'
import { InternalOfficerNotesPanel } from '../internal-notes'
import { ReassignmentPanel, type OfficerOption } from '../reassignment'
import { featureAuthFetch } from '../sharedAuthFetch'
import { SlaBreakdownCard } from '../sla-monitoring'
import { WhatsAppChannelStatusPanel } from '../agent-operations/WhatsAppChannelStatusPanel'
import { StatusTransitionPanel } from '../status-transitions'
import {
  fetchOfficerResolutionContext,
  requestStaffLifecycleSignedUrl,
} from '../status-transitions/api'
import {
  fetchCaseCoordination,
  submitWorkOrderDecision,
  type V4CoordinationSnapshotDto,
  type WorkOrderDecisionKind,
} from '../v4-portals/v4ApiClient'
import { V4CoordinationPanel } from '../v4-portals/V4CoordinationPanel'
import { AuditComparisonSection } from './AuditComparisonPanel'
import { B6EventFeedPanel } from './B6EventFeedPanel'
import { isOverdue } from './caseDates'
import { adaptExecutionEventsToB6, type B6OperationalEvent } from './b6OperationalEvents'
import { deriveOfficerWorkflowStage } from './officerWorkflowStage'
import { humanize } from './operations/format'
import { OperationalPolicySummaryCard } from './OperationalPolicySummaryCard'
import { ContractorAutomationPanel } from '../contractor-portal/ContractorAutomationPanel'
import {
  formatCompactLocation,
  getNextStepKeyFromStage,
  getPriorityDotClass,
  getStageBannerHeadline,
  getWorkflowLabel,
  humanizePolicyReason,
  splitCaseDateParts,
} from './officerQueueHelpers'
import {
  IconChevronLeft,
  IconClipboardCheck,
  IconClock,
  IconMapPin,
  IconSparkles,
  IconUser,
  NextStepBadge,
} from './officerQueueVisuals'
import { OfficerReviewDecisionBar } from './OfficerReviewDecisionBar'
import { OfficerSchedulingPanel } from './OfficerSchedulingPanel'
import { PriorityIntelligenceCard } from './PriorityIntelligenceCard'
import { SupportGroupSummaryCard } from './SupportGroupSummaryCard'
import { fetchGrievanceEscalationHistory, type EscalationHistoryItem } from './group2Api'
import { useCaseAiActivity } from './useCaseAiActivity'
import { OfficerVoiceFollowUpPanel } from '../voice/VoicePortalWidgets'

export interface OfficerCaseWorkspaceProps {
  item: OfficerQueueCaseCardItem
  onClose: () => void
  /** Text of the button that leaves the case. */
  backLabel?: string
  onCaseUpdated?: () => void
  /** Optional D1 run trace stream embedded directly into Activity Timeline tab. */
  aiRuns?: DepartmentAiRunRecord[]
  aiExecutionEvents?: ExecutionEventItem[]
  /** Optional pre-adapted B6 events from parent. */
  b6Events?: B6OperationalEvent[]
  onRefreshAiRuns?: () => void
}

interface OfficerCaseDetailMetadata {
  version?: number
  raw_complaint_text?: string | null
  incident_date?: string | null
  incident_duration?: string | null
  reference_number?: string | null
  desired_outcome?: string | null
  identity_hiding?: boolean
  sla_risk_level?: string | null
  sla_risk_basis?: string | null
  sla_risk_explanation?: string | null
  policy_outcome?: string | null
  policy_rule_code?: string | null
  policy_review_reason?: string | null
  accountable_queue?: string | null
  has_active_dispute?: boolean | null
  ai_confidence?: number | null
  ai_sentiment?: string | null
  ai_summary?: string | null
  related_grievances?: Array<{
    grievance_id: string
    tracking_ref: string
    title: string
    canonical_status: string
    priority?: string | null
    link_reason: string
    updated_at?: string | null
  }>
}

type WorkspaceTab =
  | 'overview'
  | 'conversation'
  | 'evidence'
  | 'work_orders'
  | 'activity'
  | 'final_review'

function statusTone(canonicalStatus: string): 'success' | 'danger' | 'info' | 'warning' | 'neutral' {
  const s = canonicalStatus.toUpperCase()
  if (s === 'RESOLVED' || s === 'CLOSED') return 'success'
  if (s === 'ESCALATED' || s === 'REOPENED' || s === 'DISPUTED') return 'danger'
  if (s === 'IN_PROGRESS' || s === 'RESOLUTION_PENDING_REVIEW' || s === 'PENDING_REVIEW') return 'info'
  return 'neutral'
}

export const OfficerCaseWorkspace: React.FC<OfficerCaseWorkspaceProps> = ({
  item,
  onClose,
  backLabel,
  onCaseUpdated,
  aiRuns = [],
  aiExecutionEvents = [],
  b6Events,
  onRefreshAiRuns,
}) => {
  const { t, tDynamic, formatDateTime, language } = useLocale()
  const staffScope = useContext(StaffScopeContext)
  const isAdmin = Boolean(staffScope?.isAdmin)
  const v4Role: 'officer' | 'admin' = isAdmin ? 'admin' : 'officer'

  const hasParentAiEvents =
    aiExecutionEvents.length > 0 || (b6Events !== undefined && b6Events.length > 0)
  const liveAi = useCaseAiActivity(item.tracking_ref, { enabled: !hasParentAiEvents })
  const effectiveAiEvents = hasParentAiEvents ? aiExecutionEvents : liveAi.aiExecutionEvents
  const effectiveAiRuns = aiRuns.length > 0 ? aiRuns : liveAi.aiRuns
  const handleRefreshAi = () => {
    if (onRefreshAiRuns) onRefreshAiRuns()
    liveAi.refresh()
  }

  const [activeTab, setActiveTab] = useState<WorkspaceTab>('overview')
  const [commChannel, setCommChannel] = useState<'email' | 'whatsapp' | 'citizen' | 'internal'>('email')
  const [showRoutingPanel, setShowRoutingPanel] = useState(false)
  const [showAssignmentPanel, setShowAssignmentPanel] = useState(false)
  const [showRelatedPanel, setShowRelatedPanel] = useState(false)
  const [showFullComplaint, setShowFullComplaint] = useState(false)
  const [notesCount, setNotesCount] = useState<number | null>(null)
  const [staffOptions, setStaffOptions] = useState<OfficerOption[]>([])
  const [caseDetailMeta, setCaseDetailMeta] = useState<OfficerCaseDetailMetadata | null>(null)
  const [escalationHistory, setEscalationHistory] = useState<EscalationHistoryItem[]>([])
  const [resolutionCtx, setResolutionCtx] = useState<OfficerResolutionContextResponse | null>(null)
  const [resolutionCtxError, setResolutionCtxError] = useState<string | null>(null)

  const [v4Auth, setV4Auth] = useState<{ userId: string; token: string } | null>(null)
  const [v4Snapshot, setV4Snapshot] = useState<V4CoordinationSnapshotDto | null>(null)
  const [v4RefreshTick, setV4RefreshTick] = useState(0)
  const coordSeqRef = React.useRef(0)
  const [woBusy, setWoBusy] = useState(false)
  const [woRationale, setWoRationale] = useState('')
  const [woMessage, setWoMessage] = useState<{ kind: 'ok' | 'error'; text: string } | null>(null)

  // Citizen-Department thread
  const [messagesPage, setMessagesPage] = useState<ConversationPageResponse | null>(null)
  const [replyText, setReplyText] = useState('')
  const [replyBusy, setReplyBusy] = useState(false)
  const [replyError, setReplyError] = useState<string | null>(null)

  // Evidence & Privacy
  const [audience, setAudience] = useState<DisclosureAudience>('PUBLIC')
  const [projection, setProjection] = useState<AnonymisedGrievanceProjection | null>(null)
  const [caseAttachments, setCaseAttachments] = useState<GrievanceAttachmentItem[]>([])
  const [evidenceAnalysis, setEvidenceAnalysis] = useState<EvidenceAnalysisResult | null>(null)
  const [evidenceBusyId, setEvidenceBusyId] = useState<string | null>(null)
  const [evidenceError, setEvidenceError] = useState<string | null>(null)
  const [attachmentIdInput, setAttachmentIdInput] = useState('')
  const [derivativeFile, setDerivativeFile] = useState<File | null>(null)
  const [derivativeRes, setDerivativeRes] = useState<EvidenceValidationResponse | null>(null)
  const [showRedactor, setShowRedactor] = useState(false)

  // Replay & Copilot
  const [replayTimeline, setReplayTimeline] = useState<OperationalReplayResponse | null>(null)
  const [copilotBrief, setCopilotBrief] = useState<OfficerCopilotBrief | null>(null)
  const [copilotBusy, setCopilotBusy] = useState(false)

  useEffect(() => {
    let cancelled = false
    void Promise.all([getCurrentCitizenSession(), getCurrentAccessToken()])
      .then(([sess, token]) => {
        if (!cancelled && sess?.userId && token) {
          setV4Auth({ userId: sess.userId, token })
        } else if (!cancelled) {
          setV4Auth(null)
        }
      })
      .catch(() => {
        if (!cancelled) setV4Auth(null)
      })
    return () => {
      cancelled = true
    }
  }, [item.id])

  // Load authoritative V4 snapshot once per case/refresh with sequence fencing
  useEffect(() => {
    if (!v4Auth?.token) return
    const controller = new AbortController()
    const seq = ++coordSeqRef.current
    const targetCaseId = item.id
    let active = true
    void fetchCaseCoordination({
      role: v4Role,
      caseId: targetCaseId,
      authToken: v4Auth.token,
      signal: controller.signal,
    }).then((res) => {
      if (!active || controller.signal.aborted || seq !== coordSeqRef.current) return
      if (res.ok) {
        setV4Snapshot(res.data)
      } else if (res.kind !== 'unavailable') {
        setV4Snapshot(null)
      }
    })
    return () => {
      active = false
      controller.abort()
    }
  }, [item.id, v4Auth?.token, v4RefreshTick, v4Role])

  const handleSnapshotLoaded = useCallback((snap: V4CoordinationSnapshotDto) => {
    setV4Snapshot(snap)
  }, [])

  const handleMutated = useCallback(() => {
    setV4RefreshTick((t) => t + 1)
    onCaseUpdated?.()
  }, [onCaseUpdated])

  useEffect(() => {
    let active = true
    void fetchDepartmentStaff(item.department_id, item.jurisdiction_id)
      .then((res) => {
        if (!active) return
        setStaffOptions(
          res.staff.map((s) => ({
            userId: s.user_id,
            label: s.display_name || s.role,
          })),
        )
      })
      .catch(() => {
        if (active) setStaffOptions([])
      })
    return () => {
      active = false
    }
  }, [item.department_id, item.jurisdiction_id])

  useEffect(() => {
    let active = true
    void featureAuthFetch(`/officer/grievances/${encodeURIComponent(item.tracking_ref)}`)
      .then(async (r) => (r.ok ? ((await r.json()) as OfficerCaseDetailMetadata) : null))
      .then((detail) => {
        if (active && detail) setCaseDetailMeta(detail)
      })
      .catch(() => undefined)
    void fetchGrievanceEscalationHistory(item.tracking_ref)
      .then((res) => {
        if (active) setEscalationHistory(res.items ?? [])
      })
      .catch(() => undefined)
    void featureAuthFetch(`/officer/grievances/${encodeURIComponent(item.tracking_ref)}/notes`)
      .then(async (r) => (r.ok ? ((await r.json()) as { notes?: unknown[] }) : null))
      .then((res) => {
        if (active && res && Array.isArray(res.notes)) setNotesCount(res.notes.length)
      })
      .catch(() => undefined)
    return () => {
      active = false
    }
  }, [item.tracking_ref, v4RefreshTick])

  useEffect(() => {
    let active = true
    if (activeTab === 'conversation' && commChannel === 'citizen') {
      void featureAuthFetch(`/officer/grievances/${encodeURIComponent(item.tracking_ref)}/messages`)
        .then(async (r) => (r.ok ? ((await r.json()) as ConversationPageResponse) : null))
        .then((data) => {
          if (active) setMessagesPage(data)
        })
        .catch(() => {
          if (active) setMessagesPage(null)
        })
    } else if (activeTab === 'evidence') {
      void fetchAnonymisedGrievance(item.tracking_ref, audience)
        .then((proj) => {
          if (active) setProjection(proj)
        })
        .catch(() => {
          if (active) setProjection(null)
        })
      void featureAuthFetch(`/officer/grievances/${encodeURIComponent(item.tracking_ref)}/attachments`)
        .then(async (r) => (r.ok ? ((await r.json()) as GrievanceAttachmentItem[]) : []))
        .then((atts) => {
          if (active) setCaseAttachments(Array.isArray(atts) ? atts : [])
        })
        .catch(() => {
          if (active) setCaseAttachments([])
        })
      void fetchOfficerResolutionContext(item.tracking_ref)
        .then((ctx) => {
          if (!active) return
          setResolutionCtx(ctx)
          setResolutionCtxError(null)
        })
        .catch((err) => {
          if (!active) return
          setResolutionCtx(null)
          setResolutionCtxError(
            err instanceof Error
              ? err.message
              : 'Lifecycle evidence view is restricted or unavailable.',
          )
        })
    } else if (activeTab === 'activity') {
      void fetchOperationalTimeline(item.id)
        .then((tl) => {
          if (active) setReplayTimeline(tl)
        })
        .catch(() => {
          if (active) setReplayTimeline(null)
        })
    }
    return () => {
      active = false
    }
  }, [activeTab, audience, commChannel, item.id, item.tracking_ref])

  const handleWorkOrderDecision = async (decision: WorkOrderDecisionKind) => {
    if (!v4Auth?.token || !v4Snapshot?.workOrderTaskId) return
    const rationale =
      woRationale.trim() ||
      (decision === 'APPROVE'
        ? 'Approved internal inspection plan.'
        : decision === 'REQUEST_CHANGES'
          ? 'Requested revision before dispatch.'
          : 'Cancelled work order task.')
    if (rationale.length < 3) return
    setWoBusy(true)
    setWoMessage(null)
    const res = await submitWorkOrderDecision({
      role: v4Role,
      caseId: item.id,
      taskId: v4Snapshot.workOrderTaskId,
      expectedTaskRevision: v4Snapshot.workOrderRevision,
      expectedEpoch: v4Snapshot.epoch,
      decision,
      rationale,
      authToken: v4Auth.token,
    })
    setWoBusy(false)
    if (!res.ok) {
      setWoMessage({ kind: 'error', text: res.message })
      return
    }
    setWoRationale('')
    setV4Snapshot((prev) =>
      prev && prev.caseId === item.id
        ? {
            ...prev,
            workOrderStatus: res.data.status,
            workOrderRevision: res.data.taskRevision,
            workOrderOfficerReviewed: res.data.officerReviewed,
            workOrderOwningOfficerId: res.data.owningOfficerId,
            threadStatus: res.data.threadStatus,
            checkpointCursor: res.data.checkpointCursor,
          }
        : prev,
    )
    setWoMessage({
      kind: 'ok',
      text: `Work order updated to ${res.data.status}.`,
    })
    handleMutated()
  }

  const handleSendOfficerReply = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!replyText.trim()) return
    setReplyBusy(true)
    setReplyError(null)
    try {
      const res = await featureAuthFetch(
        `/officer/grievances/${encodeURIComponent(item.tracking_ref)}/messages`,
        {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ message_body: replyText.trim(), message_kind: 'REPLY' }),
        },
      )
      if (!res.ok) {
        const err = await res.json().catch(() => ({}))
        throw new Error(err.detail || `Failed to send reply (${res.status})`)
      }
      setReplyText('')
      const refreshed = await featureAuthFetch(
        `/officer/grievances/${encodeURIComponent(item.tracking_ref)}/messages`,
      )
      if (refreshed.ok) {
        setMessagesPage((await refreshed.json()) as ConversationPageResponse)
      }
    } catch (err) {
      setReplyError(err instanceof Error ? err.message : String(err))
    } finally {
      setReplyBusy(false)
    }
  }

  const handleRunCopilot = async () => {
    setCopilotBusy(true)
    try {
      const brief = await generateOfficerCopilotBrief({
        grievance_id: item.id,
        department_code: item.department_name || 'DEPT-ROADS',
        title: item.title,
        description: item.public_summary,
      })
      setCopilotBrief(brief)
    } finally {
      setCopilotBusy(false)
    }
  }

  const handleInspectAttachment = async (attachmentId: string) => {
    setAttachmentIdInput(attachmentId)
    setEvidenceBusyId(attachmentId)
    setEvidenceError(null)
    try {
      const res = await featureAuthFetch(
        `/officer/grievances/${encodeURIComponent(item.tracking_ref)}/attachments/${encodeURIComponent(attachmentId)}/analyse`,
        { method: 'POST' },
      )
      if (!res.ok) {
        const err = await res.json().catch(() => ({}))
        throw new Error(err.detail || `Server-side evidence inspection failed (${res.status})`)
      }
      setEvidenceAnalysis((await res.json()) as EvidenceAnalysisResult)
    } catch (err) {
      setEvidenceError(err instanceof Error ? err.message : String(err))
    } finally {
      setEvidenceBusyId(null)
    }
  }

  const handleValidateSampleDerivative = async () => {
    if (!derivativeFile) return
    try {
      const contentBase64 = await new Promise<string>((resolve, reject) => {
        const reader = new FileReader()
        reader.onload = () => {
          const raw = typeof reader.result === 'string' ? reader.result : ''
          resolve(raw.includes(',') ? raw.split(',')[1] : raw)
        }
        reader.onerror = () => reject(new Error('Failed to read selected file'))
        reader.readAsDataURL(derivativeFile)
      })
      const res = await validateAndDeriveEvidence({
        attachment_id: attachmentIdInput.trim() || null,
        filename: derivativeFile.name,
        declared_mime_type: derivativeFile.type || 'image/jpeg',
        content_base64: contentBase64,
      })
      setDerivativeRes(res)
    } catch {
      setDerivativeRes(null)
    }
  }

  const stage = deriveOfficerWorkflowStage({
    canonicalStatus: v4Snapshot?.officialStatus ?? item.canonical_status,
    snap: v4Snapshot,
    latestRun: effectiveAiRuns[0] ?? null,
    aiLoadError: liveAi.error,
  })
  const nextStepKey = getNextStepKeyFromStage(stage.key)

  const status = v4Snapshot?.officialStatus ?? item.canonical_status
  const overdue = isOverdue({ ...item, canonical_status: status })
  const dueParts = item.sla_due_at ? splitCaseDateParts(item.sla_due_at, language) : null

  const officerLabel = item.is_assigned_to_me
    ? 'Assigned to you'
    : item.assigned_officer_id
      ? 'Assigned'
      : 'Unassigned'

  const tabs: Array<[WorkspaceTab, string]> = [
    ['overview', 'Overview'],
    ['conversation', 'Communication'],
    ['evidence', 'Evidence & Verification'],
    ['work_orders', 'Work Orders'],
    ['activity', 'Activity Timeline'],
    ['final_review', 'Final Review'],
  ]

  const canApproveWorkOrder =
    v4Snapshot?.workOrderTaskId &&
    ['PLANNED', 'REWORK_REQUIRED'].includes(v4Snapshot.workOrderStatus ?? '')

  const fullComplaint =
    caseDetailMeta?.raw_complaint_text?.trim() ||
    item.public_summary?.trim() ||
    'No description was given.'
  const aiSummaryTrimmed = caseDetailMeta?.ai_summary?.trim() || ''
  const isLongComplaint = Boolean(aiSummaryTrimmed) || fullComplaint.length > 220
  const locationDisplay = formatCompactLocation(item.locality, item.taluka_name)
  const readableReviewReason = humanizePolicyReason(caseDetailMeta?.policy_review_reason)
  const latestAiRun = effectiveAiRuns[0] ?? null
  const workOrderCard = v4Snapshot?.workOrderTaskId ? (
    <div className="space-y-2.5 rounded-xl border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-4 text-xs">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h3 className="text-sm font-semibold text-[var(--ls-ink)]">
            {v4Snapshot.workOrderTitle || 'Internal work order'}
          </h3>
          <p className="font-mono text-[11px] text-[var(--ls-muted)]">
            Revision {v4Snapshot.workOrderRevision} ·{' '}
            {v4Snapshot.workOrderOfficerReviewed ? 'Officer reviewed' : 'Pending review'}
          </p>
        </div>
        <StatusBadge
          label={v4Snapshot.workOrderStatus ?? 'UNKNOWN'}
          tone={
            v4Snapshot.workOrderStatus === 'COMPLETED'
              ? 'success'
              : v4Snapshot.workOrderStatus === 'PLANNED' ||
                  v4Snapshot.workOrderStatus === 'REWORK_REQUIRED'
                ? 'warning'
                : 'info'
          }
        />
      </div>
      {v4Snapshot.workOrderBlockerReasons && v4Snapshot.workOrderBlockerReasons.length > 0 ? (
        <ul className="list-disc space-y-0.5 pl-4 text-[11px] text-amber-900">
          {v4Snapshot.workOrderBlockerReasons.map((b, i) => (
            <li key={i}>{b}</li>
          ))}
        </ul>
      ) : null}
      {woMessage ? (
        <p
          role={woMessage.kind === 'error' ? 'alert' : 'status'}
          className={`rounded border px-2.5 py-1.5 text-[11px] ${
            woMessage.kind === 'error'
              ? 'border-red-200 bg-red-50 text-red-900'
              : 'border-[var(--ls-divider)] bg-[var(--ls-canvas)] text-[var(--ls-ink)]'
          }`}
        >
          {woMessage.text}
        </p>
      ) : null}
      {canApproveWorkOrder ? (
        <div className="space-y-2 border-t border-[var(--ls-divider)] pt-2.5">
          <input
            type="text"
            value={woRationale}
            onChange={(e) => setWoRationale(e.target.value)}
            disabled={woBusy}
            placeholder="Optional approval or revision note"
            className="w-full rounded-md border border-[var(--ls-divider)] bg-[var(--ls-surface)] px-2.5 py-1.5 text-xs text-[var(--ls-ink)] focus:border-[var(--ls-brand)] focus:outline-none focus:ring-1 focus:ring-[var(--ls-brand)]"
          />
          <div className="flex flex-wrap gap-2">
            <button
              type="button"
              disabled={woBusy || !v4Snapshot.workOrderOwningOfficerId}
              onClick={() => void handleWorkOrderDecision('APPROVE')}
              className="rounded-md bg-[var(--ls-brand)] px-3 py-1.5 text-xs font-medium text-[var(--ls-on-brand)] hover:bg-[var(--ls-brand-hover)] disabled:opacity-50"
            >
              Approve work order
            </button>
            <button
              type="button"
              disabled={woBusy}
              onClick={() => void handleWorkOrderDecision('REQUEST_CHANGES')}
              className="rounded-md border border-[var(--ls-divider)] bg-[var(--ls-surface)] px-3 py-1.5 text-xs font-medium text-[var(--ls-ink)] hover:bg-[var(--ls-hover)] disabled:opacity-50"
            >
              Request changes
            </button>
            <button
              type="button"
              disabled={woBusy}
              onClick={() => void handleWorkOrderDecision('CANCEL')}
              className="rounded-md border border-red-200 bg-[var(--ls-surface)] px-3 py-1.5 text-xs font-medium text-red-800 hover:bg-red-50 disabled:opacity-50"
            >
              Cancel task
            </button>
          </div>
          {!v4Snapshot.workOrderOwningOfficerId ? (
            <p className="text-[11px] text-amber-900">
              Assign an officer before approving this work order.
            </p>
          ) : null}
        </div>
      ) : null}
    </div>
  ) : null

  return (
    <section
      aria-label={t('officerQueue.casePreviewHeading')}
      className="ls-readable flex min-h-full min-w-0 flex-col rounded-xl border border-[var(--ls-divider)] bg-[var(--ls-surface)]"
    >
      {/* Top Header matching img2 */}
      <header className="space-y-3 px-5 pb-4 pt-5 sm:px-6">
        <button
          type="button"
          onClick={onClose}
          className="inline-flex items-center gap-1 text-sm font-medium text-[var(--ls-brand)] hover:underline"
        >
          <IconChevronLeft className="h-4 w-4" />
          <span>{backLabel ?? 'Back to grievances'}</span>
        </button>

        <div className="flex flex-wrap items-start justify-between gap-3">
          <h1
            translate="no"
            data-private-content="true"
            className="notranslate min-w-0 break-words text-[26px] font-bold leading-tight tracking-tight text-[var(--ls-ink)] sm:text-[28px]"
          >
            {item.title}
          </h1>
          <a
            href={`/officer/ai?trackingRef=${encodeURIComponent(item.tracking_ref)}`}
            className="inline-flex min-h-10 shrink-0 items-center gap-1.5 rounded-lg border border-[var(--ls-divider)] bg-[var(--ls-surface)] px-3.5 py-2 text-sm font-medium text-[var(--ls-ink)] transition-colors hover:bg-[var(--ls-hover)]"
          >
            <IconSparkles className="h-4 w-4 text-[var(--ls-muted)]" />
            <span>Ask AI Companion</span>
          </a>
        </div>

        <div className="flex flex-wrap items-center gap-x-3 gap-y-2 text-sm text-[var(--ls-muted)]">
          <span translate="no" className="notranslate font-mono font-semibold text-[var(--ls-ink)]">
            {item.tracking_ref}
          </span>
          <span className="inline-flex items-center gap-1">
            <IconMapPin className="h-4 w-4 shrink-0" />
            <span>{locationDisplay.inline}</span>
          </span>
          <span className="inline-flex items-center rounded-md border border-[var(--ls-state-info-border)] bg-[var(--ls-selected)]/70 px-2.5 py-0.5 text-xs font-semibold text-[var(--ls-brand)]">
            {getWorkflowLabel(status, translateCanonicalStatus(tDynamic, status, humanize(status)))}
          </span>
          {item.priority ? (
            <>
              <span aria-hidden="true" className="text-[var(--ls-divider)]">|</span>
              <span className="inline-flex items-center gap-1.5 text-[var(--ls-ink-secondary)]">
                <span aria-hidden="true" className={`h-2 w-2 rounded-full ${getPriorityDotClass(item.priority)}`} />
                <span>{translatePriorityLevel(tDynamic, item.priority)} priority</span>
              </span>
            </>
          ) : null}
          <span aria-hidden="true" className="text-[var(--ls-divider)]">|</span>
          <span className="inline-flex items-center gap-1.5 text-[var(--ls-ink-secondary)]">
            <IconUser className="h-4 w-4 shrink-0 text-[var(--ls-muted)]" />
            <span>{officerLabel}</span>
          </span>
          {dueParts ? (
            <>
              <span aria-hidden="true" className="text-[var(--ls-divider)]">|</span>
              <span className={`inline-flex items-center gap-1.5 tabular-nums ${overdue ? 'font-semibold text-[var(--ls-state-danger-fg)]' : 'text-[var(--ls-ink-secondary)]'}`}>
                <IconClock className="h-4 w-4 shrink-0" />
                <span>
                  {overdue ? 'Overdue since' : 'SLA due'} {dueParts.date} · {dueParts.time}
                </span>
              </span>
            </>
          ) : null}
          {item.is_sensitive ? <StatusBadge size="sm" label="Sensitive: human decision required" tone="danger" /> : null}
          {caseDetailMeta?.identity_hiding ? <StatusBadge size="sm" label="Identity hidden" tone="danger" /> : null}
          {caseDetailMeta?.has_active_dispute ? <StatusBadge size="sm" label="Citizen dispute active" tone="warning" /> : null}
        </div>
      </header>

      {/* Action Callout Banner matching img2 */}
      <div className="px-5 pb-4 sm:px-6">
        <div
          title={stage.source === 'v4' && v4Snapshot ? `Workflow epoch ${v4Snapshot.epoch}` : undefined}
          className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-[var(--ls-state-info-border)] bg-[var(--ls-canvas)] px-4 py-3.5"
        >
          <div className="flex min-w-0 items-start gap-3.5">
            <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-lg bg-[var(--ls-selected)] text-[var(--ls-brand)]">
              <IconClipboardCheck className="h-5 w-5" />
            </div>
            <div className="min-w-0">
              <p className="text-sm font-semibold text-[var(--ls-ink)]">
                {getStageBannerHeadline(stage.key, status)}
              </p>
              <p className="mt-0.5 text-sm text-[var(--ls-muted)]">
                {stage.blocker ? <span className="font-medium text-[var(--ls-ink-secondary)]">{stage.blocker} </span> : null}
                {stage.nextAction}
              </p>
            </div>
          </div>
          <NextStepBadge stepKey={nextStepKey} />
        </div>
      </div>

      {/* Underline Tab Bar matching img2 */}
      <nav
        role="tablist"
        aria-label="Case workspace sections"
        className="sticky top-0 z-20 flex gap-6 overflow-x-auto border-b border-[var(--ls-divider)] bg-[var(--ls-surface)] px-5 sm:px-6"
      >
        {tabs.map(([tabKey, label]) => {
          const active = activeTab === tabKey
          return (
            <button
              key={tabKey}
              type="button"
              role="tab"
              aria-selected={active}
              onClick={() => setActiveTab(tabKey)}
              className={`relative shrink-0 whitespace-nowrap py-3 text-sm font-medium transition-colors focus:outline-none ${
                active
                  ? 'text-[var(--ls-brand)]'
                  : 'text-[var(--ls-ink-secondary)] hover:text-[var(--ls-ink)]'
              }`}
            >
              <span>{label}</span>
              {active ? (
                <span
                  aria-hidden="true"
                  className="absolute inset-x-0 bottom-0 h-[2.5px] rounded-full bg-[var(--ls-brand)]"
                />
              ) : null}
            </button>
          )
        })}
      </nav>

      {/* Active Tab Body */}
      <div className="flex-1 px-5 py-6 sm:px-6">
        {activeTab === 'overview' && (
          <div className="space-y-6">
            {/* Editorial 2-Column Ruled Layout matching img2 */}
            <div className="grid grid-cols-1 lg:grid-cols-2 lg:divide-x lg:divide-[var(--ls-divider)]">
              {/* Left Column */}
              <div className="divide-y divide-[var(--ls-divider)] lg:pr-8">
                <section className="pb-5">
                  <h2 className="text-sm font-semibold text-[var(--ls-ink)]">
                    Reported issue{aiSummaryTrimmed ? ' (AI summary)' : ''}
                  </h2>
                  <p
                    translate="no"
                    data-private-content="true"
                    className={`notranslate mt-2 max-w-[68ch] text-sm leading-relaxed text-[var(--ls-ink-secondary)] ${!aiSummaryTrimmed && isLongComplaint && !showFullComplaint ? 'line-clamp-3' : ''}`}
                  >
                    {aiSummaryTrimmed || fullComplaint}
                  </p>
                  {aiSummaryTrimmed && showFullComplaint ? (
                    <p
                      translate="no"
                      data-private-content="true"
                      className="notranslate mt-3 max-w-[68ch] whitespace-pre-wrap border-l-2 border-[var(--ls-divider)] pl-3 text-sm leading-relaxed text-[var(--ls-ink-secondary)]"
                    >
                      {fullComplaint}
                    </p>
                  ) : null}
                  {isLongComplaint ? (
                    <button
                      type="button"
                      aria-expanded={showFullComplaint}
                      onClick={() => setShowFullComplaint((v) => !v)}
                      className="mt-2 text-sm font-medium text-[var(--ls-brand)] hover:underline"
                    >
                      {showFullComplaint ? 'Show less' : 'Show the full complaint'}
                    </button>
                  ) : null}
                  {caseDetailMeta?.desired_outcome ? (
                    <p className="mt-2 text-xs text-[var(--ls-muted)]">
                      <span className="font-semibold text-[var(--ls-ink-secondary)]">Goal:</span>{' '}
                      {caseDetailMeta.desired_outcome}
                    </p>
                  ) : null}
                  {readableReviewReason ? (
                    <p className="mt-2.5 rounded-lg border border-[var(--ls-state-warning-border)] bg-[var(--ls-state-warning-bg)] px-3 py-1.5 text-xs text-[var(--ls-state-warning-fg)]">
                      <span className="font-semibold">Human review:</span> {readableReviewReason}
                    </p>
                  ) : null}
                </section>

                <section className="py-5">
                  <h2 className="text-sm font-semibold text-[var(--ls-ink)]">Category &amp; routing</h2>
                  <p className="mt-1.5 text-sm text-[var(--ls-ink-secondary)]">
                    {[item.category_name, item.department_name].filter(Boolean).join(' · ')}
                  </p>
                  {item.subcategory ? (
                    <p className="mt-0.5 text-xs text-[var(--ls-muted)]">{item.subcategory}</p>
                  ) : null}
                  <button
                    type="button"
                    aria-expanded={showRoutingPanel}
                    onClick={() => setShowRoutingPanel((v) => !v)}
                    className="mt-2.5 text-sm font-medium text-[var(--ls-brand)] hover:underline"
                  >
                    {showRoutingPanel ? 'Hide routing and policy' : 'Inspect routing and policy'}
                  </button>
                </section>

                <section className="pt-5">
                  <h2 className="text-sm font-semibold text-[var(--ls-ink)]">Internal notes</h2>
                  <p className="mt-1.5 text-sm text-[var(--ls-muted)]">
                    {notesCount === null
                      ? 'Staff-only notes.'
                      : notesCount === 0
                        ? 'No notes yet.'
                        : `${notesCount} note${notesCount === 1 ? '' : 's'} saved.`}
                  </p>
                  <button
                    type="button"
                    onClick={() => {
                      setCommChannel('internal')
                      setActiveTab('conversation')
                    }}
                    className="mt-2.5 text-sm font-medium text-[var(--ls-brand)] hover:underline"
                  >
                    Add note
                  </button>
                </section>
              </div>

              {/* Right Column */}
              <div className="mt-6 divide-y divide-[var(--ls-divider)] border-t border-[var(--ls-divider)] lg:mt-0 lg:border-t-0 lg:pl-8">
                <section className="pb-5 pt-5 lg:pt-0">
                  <h2 className="text-sm font-semibold text-[var(--ls-ink)]">Evidence &amp; related reports</h2>
                  <p className="mt-1.5 text-sm text-[var(--ls-muted)]">
                    {caseAttachments.length > 0
                      ? `${caseAttachments.length} attachment${caseAttachments.length === 1 ? '' : 's'} loaded for inspection.`
                      : 'Open evidence to inspect citizen files and submitted field proofs.'}
                    {caseDetailMeta?.related_grievances && caseDetailMeta.related_grievances.length > 0
                      ? ` ${caseDetailMeta.related_grievances.length} related report${caseDetailMeta.related_grievances.length === 1 ? '' : 's'} found.`
                      : ''}
                  </p>
                  <div className="mt-2.5 flex flex-wrap items-center gap-4">
                    <button
                      type="button"
                      onClick={() => setActiveTab('evidence')}
                      className="text-sm font-medium text-[var(--ls-brand)] hover:underline"
                    >
                      Inspect evidence
                    </button>
                    <button
                      type="button"
                      aria-expanded={showRelatedPanel}
                      onClick={() => setShowRelatedPanel((v) => !v)}
                      className="text-sm font-medium text-[var(--ls-brand)] hover:underline"
                    >
                      {showRelatedPanel ? 'Hide related reports' : 'Related reports'}
                    </button>
                  </div>
                </section>

                <section className="py-5">
                  <h2 className="text-sm font-semibold text-[var(--ls-ink)]">Responsible officer</h2>
                  <p className="mt-1.5 text-sm text-[var(--ls-ink-secondary)]">
                    {item.assigned_officer_id
                      ? officerLabel
                      : 'Unassigned — AI employee checks eligibility and proposes assignment.'}
                  </p>
                  <p className="mt-1 text-xs text-[var(--ls-muted)]">
                    Routine routing, officer selection, and status progression are owned by the AI
                    Employee. Officers review, approve, and resolve exceptions.
                  </p>
                  <button
                    type="button"
                    aria-expanded={showAssignmentPanel}
                    onClick={() => setShowAssignmentPanel((v) => !v)}
                    className="mt-2.5 text-xs font-medium text-[var(--ls-muted)] hover:text-[var(--ls-ink)] hover:underline"
                  >
                    {showAssignmentPanel
                      ? 'Hide exception controls'
                      : 'Exception / manual override'}
                  </button>
                </section>

                <section className="pt-5">
                  <h2 className="text-sm font-semibold text-[var(--ls-ink)]">AI activity</h2>
                  <p className="mt-1.5 text-sm text-[var(--ls-muted)]">
                    {latestAiRun
                      ? `Latest run status: ${humanize(latestAiRun.status)} (model-generated advisory output).`
                      : aiSummaryTrimmed
                        ? 'Model-generated summary available on this report.'
                        : 'No verified recommendation shown yet.'}
                  </p>
                  <button
                    type="button"
                    onClick={() => setActiveTab('activity')}
                    className="mt-2.5 text-sm font-medium text-[var(--ls-brand)] hover:underline"
                  >
                    Open activity timeline
                  </button>
                </section>
              </div>
            </div>

            {/* Expandable real backend panels triggered cleanly from Overview links */}
            {showRoutingPanel ? (
              <div className="space-y-4 border-t border-[var(--ls-divider)] pt-5">
                <div className="grid items-start gap-4 xl:grid-cols-2">
                  <div className="space-y-4">
                    <PriorityIntelligenceCard
                      grievanceRefOrId={item.tracking_ref}
                      caseVersion={caseDetailMeta?.version}
                      onPriorityUpdated={handleMutated}
                    />
                    <SlaBreakdownCard grievanceRefOrId={item.tracking_ref} />
                    <SupportGroupSummaryCard grievanceRefOrId={item.tracking_ref} />
                  </div>
                  <div className="space-y-4">
                    <OperationalPolicySummaryCard
                      data={{
                        policyOutcome: caseDetailMeta?.policy_outcome,
                        policyRuleCode: caseDetailMeta?.policy_rule_code,
                        policyReviewReason: caseDetailMeta?.policy_review_reason,
                        accountableQueue: caseDetailMeta?.accountable_queue,
                        isSensitive: Boolean(item.is_sensitive),
                        identityHiding: Boolean(caseDetailMeta?.identity_hiding),
                        assignedOfficerId: item.assigned_officer_id,
                        slaRiskLevel: caseDetailMeta?.sla_risk_level,
                        slaRiskBasis: caseDetailMeta?.sla_risk_basis,
                        slaRiskExplanation: caseDetailMeta?.sla_risk_explanation,
                        hasActiveDispute: caseDetailMeta?.has_active_dispute,
                        aiConfidence: caseDetailMeta?.ai_confidence,
                        aiSentiment: caseDetailMeta?.ai_sentiment,
                      }}
                    />
                    <TriageRoutingReviewCard
                      grievanceRefOrId={item.tracking_ref}
                      onRoutingUpdated={handleMutated}
                    />
                    {escalationHistory.length > 0 ? (
                      <section className="rounded-xl border border-[var(--ls-divider)] bg-[var(--ls-canvas)] p-4">
                        <h3 className="text-sm font-semibold text-[var(--ls-ink)]">
                          Escalation history ({escalationHistory.length})
                        </h3>
                        <ul className="mt-2 space-y-1.5 text-xs">
                          {escalationHistory.map((eh) => (
                            <li key={eh.id} className="rounded-lg bg-[var(--ls-surface)] px-3 py-2">
                              <span className="font-semibold">{eh.escalation_tier}</span> ({eh.trigger_kind})
                              {eh.escalation_reason ? ` — ${eh.escalation_reason}` : ''} ·{' '}
                              <span className="font-mono text-[11px] text-[var(--ls-muted)]">
                                {formatDateTime(eh.created_at)}
                              </span>
                            </li>
                          ))}
                        </ul>
                      </section>
                    ) : null}
                  </div>
                </div>
              </div>
            ) : null}

            {showAssignmentPanel ? (
              <div className="space-y-4 border-t border-[var(--ls-divider)] pt-5">
                <div className="rounded-lg border border-amber-200 bg-amber-50/70 px-4 py-2.5 text-xs text-amber-900">
                  <span className="font-semibold">Exception / manual override:</span> Routine officer
                  assignment and status progression are managed by the department AI Employee. Use
                  these controls only for verified exceptions or corrections — every action is
                  permanently audited and version-fenced.
                </div>
                <div className="grid items-start gap-4 xl:grid-cols-2">
                  <div className="space-y-4 rounded-xl border border-[var(--ls-divider)] bg-[var(--ls-canvas)] p-4">
                    <h3 className="text-sm font-semibold text-[var(--ls-ink)]">
                      Manual assignment override
                    </h3>
                    <AssignmentControlPanel
                      grievanceRefOrId={item.tracking_ref}
                      departmentId={item.department_id}
                      jurisdictionId={item.jurisdiction_id}
                      currentAssigneeId={item.assigned_officer_id}
                      onAssigned={handleMutated}
                    />
                    <ReassignmentPanel
                      grievanceRefOrId={item.tracking_ref}
                      officerOptions={staffOptions}
                      onReassigned={handleMutated}
                    />
                  </div>
                  <div className="space-y-4 rounded-xl border border-[var(--ls-divider)] bg-[var(--ls-canvas)] p-4">
                    <h3 className="text-sm font-semibold text-[var(--ls-ink)]">
                      Manual status correction
                    </h3>
                    <StatusTransitionPanel
                      grievanceRefOrId={item.tracking_ref}
                      onTransitioned={handleMutated}
                      onConflictRefreshed={handleMutated}
                    />
                  </div>
                </div>
              </div>
            ) : null}

            {showRelatedPanel ? (
              <div className="space-y-3 border-t border-[var(--ls-divider)] pt-5">
                <h3 className="text-sm font-semibold text-[var(--ls-ink)]">Related reports</h3>
                {caseDetailMeta?.related_grievances && caseDetailMeta.related_grievances.length > 0 ? (
                  <ul className="space-y-2">
                    {caseDetailMeta.related_grievances.map((rel) => (
                      <li
                        key={rel.grievance_id}
                        className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-[var(--ls-divider)] bg-[var(--ls-canvas)] px-3.5 py-2.5 text-sm"
                      >
                        <span>
                          <span className="font-mono font-semibold text-[var(--ls-brand)]">{rel.tracking_ref}</span>{' '}
                          · {rel.title} <span className="text-xs text-[var(--ls-muted)]">({rel.link_reason})</span>
                        </span>
                        <StatusBadge label={rel.canonical_status} tone={statusTone(rel.canonical_status)} />
                      </li>
                    ))}
                  </ul>
                ) : (
                  <p className="text-sm text-[var(--ls-muted)]">No linked related complaints found yet.</p>
                )}
              </div>
            ) : null}
          </div>
        )}

        {activeTab === 'work_orders' && (
          <div className="space-y-5">
            {workOrderCard}
            <ContractorAutomationPanel
              departmentId={item.department_id}
              grievanceRefOrId={item.tracking_ref}
              allowCreate={true}
              onMutated={handleMutated}
            />
            <div className="grid items-start gap-4 xl:grid-cols-2">
              <OfficerSchedulingPanel
                departmentId={item.department_id}
                grievanceId={item.id}
                defaultTrackingRef={item.tracking_ref}
                onScheduleChanged={handleMutated}
              />
              <FieldWorkTasksPanel
                grievanceId={item.id}
                departmentId={item.department_id}
                trackingRef={item.tracking_ref}
                onCaseUpdated={handleMutated}
              />
            </div>
          </div>
        )}

        {activeTab === 'conversation' && (
          <div className="space-y-4">
            <div
              role="tablist"
              aria-label="Conversation channel"
              className="inline-flex flex-wrap gap-1 rounded-lg border border-slate-200 bg-slate-50 p-1"
            >
              {(
                [
                  ['email', 'Field Email Thread'],
                  ['whatsapp', 'WhatsApp'],
                  ['citizen', 'Citizen Thread'],
                  ['internal', 'Internal Notes'],
                ] as Array<['email' | 'whatsapp' | 'citizen' | 'internal', string]>
              ).map(([ch, label]) => (
                <button
                  key={ch}
                  type="button"
                  role="tab"
                  aria-selected={commChannel === ch}
                  onClick={() => setCommChannel(ch)}
                  className={`rounded-md px-3 py-1.5 text-xs font-medium transition-colors ${
                    commChannel === ch
                      ? 'bg-white text-slate-900 shadow-xs'
                      : 'text-slate-600 hover:text-slate-900'
                  }`}
                >
                  {label}
                </button>
              ))}
            </div>

            {commChannel === 'email' && v4Auth ? (
              <V4CoordinationPanel
                caseId={item.id}
                role={v4Role}
                authToken={v4Auth.token}
                refreshToken={v4RefreshTick}
                onMutated={handleMutated}
                onSnapshotLoaded={handleSnapshotLoaded}
                section="conversation"
              />
            ) : commChannel === 'email' ? (
              <p className="rounded border border-slate-200 bg-slate-50 p-3 text-xs text-slate-600">
                Sign in with an active officer session to access Gmail coordination.
              </p>
            ) : null}

            {commChannel === 'whatsapp' ? (
              <WhatsAppChannelStatusPanel caseId={item.id} />
            ) : null}

            {commChannel === 'internal' ? (
              <section className="space-y-2 rounded-lg border border-slate-200 bg-white p-4">
                <div className="flex items-center justify-between gap-2">
                  <h3 className="text-xs font-medium text-slate-900">Internal staff notes</h3>
                  <StatusBadge label="Staff only" tone="neutral" />
                </div>
                <p className="text-[11px] text-slate-500">
                  Private notes are never shown to citizens.
                </p>
                <InternalOfficerNotesPanel grievanceRefOrId={item.tracking_ref} />
              </section>
            ) : null}

            {commChannel === 'citizen' ? (
              <section className="space-y-3 rounded-lg border border-slate-200 bg-white p-4">
                <div className="flex items-center justify-between gap-2">
                  <h3 className="text-xs font-medium text-slate-900">Citizen thread</h3>
                  <StatusBadge label="Visible to complainant" tone="info" />
                </div>
                {replyError ? (
                  <div role="alert" className="rounded border border-red-200 bg-red-50 p-2 text-xs text-red-900">
                    {replyError}
                  </div>
                ) : null}
                <div className="max-h-72 space-y-2 overflow-y-auto rounded border border-slate-200 bg-slate-50 p-3 text-xs">
                  {!messagesPage || !Array.isArray(messagesPage.items) || messagesPage.items.length === 0 ? (
                    <p className="text-slate-500">No messages recorded on this thread yet.</p>
                  ) : (
                    messagesPage.items.map((msg) => (
                      <div key={msg.id} className="rounded border border-slate-200 bg-white p-2.5">
                        <div className="flex justify-between gap-2 text-[11px] text-slate-600">
                          <span className="font-medium">{msg.sender_label || msg.sender_type}</span>
                          <span className="font-mono tabular-nums">{formatDateTime(msg.created_at)}</span>
                        </div>
                        <p className="mt-1 whitespace-pre-wrap text-slate-800">{msg.message_body}</p>
                      </div>
                    ))
                  )}
                </div>
                <form onSubmit={(e) => void handleSendOfficerReply(e)} className="space-y-2">
                  <textarea
                    rows={2}
                    value={replyText}
                    onChange={(e) => setReplyText(e.target.value)}
                    placeholder="Write a citizen-visible update or clarification request"
                    className="w-full rounded border border-slate-300 p-2 text-xs focus:border-[#24586D] focus:outline-none focus:ring-1 focus:ring-[#24586D]"
                  />
                  <button
                    type="submit"
                    disabled={replyBusy || !replyText.trim()}
                    className="rounded bg-[#24586D] px-3.5 py-1.5 text-xs font-medium text-white disabled:opacity-50"
                  >
                    {replyBusy ? 'Sending...' : 'Send reply'}
                  </button>
                </form>
              </section>
            ) : null}
          </div>
        )}

        {activeTab === 'evidence' && (
          <div className="space-y-4">
            {v4Auth ? (
              <V4CoordinationPanel
                caseId={item.id}
                role={v4Role}
                authToken={v4Auth.token}
                refreshToken={v4RefreshTick}
                onMutated={handleMutated}
                onSnapshotLoaded={handleSnapshotLoaded}
                section="evidence"
              />
            ) : null}

            <div className="space-y-3 rounded-lg border border-slate-200 bg-white p-4">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <h3 className="text-xs font-medium text-slate-900">
                    Uploaded citizen attachments
                  </h3>
                  <p className="text-[11px] text-slate-500">
                    Server-side visual inspection runs strictly for authorized officers.
                  </p>
                </div>
                <span className="font-mono text-[11px] text-slate-600">
                  {caseAttachments.length} file{caseAttachments.length === 1 ? '' : 's'}
                </span>
              </div>

              {caseAttachments.length === 0 ? (
                <p className="text-xs text-slate-500">No citizen attachments uploaded.</p>
              ) : (
                <ul className="divide-y divide-slate-100 rounded border border-slate-200 bg-slate-50/50">
                  {caseAttachments.map((att) => (
                    <li
                      key={att.id}
                      className="flex flex-wrap items-center justify-between gap-3 px-3 py-2.5 text-xs"
                    >
                      <div className="min-w-0">
                        <p translate="no" className="notranslate truncate font-medium text-slate-900">
                          {att.original_filename}
                        </p>
                        <p className="font-mono text-[11px] text-slate-500">
                          {att.verified_mime_type} · {Math.max(1, Math.round(att.file_size_bytes / 1024))} KB
                        </p>
                      </div>
                      <div className="flex flex-wrap items-center gap-2">
                        <button
                          type="button"
                          disabled={evidenceBusyId === att.id}
                          onClick={() => void handleInspectAttachment(att.id)}
                          className="rounded bg-[#24586D] px-3 py-1.5 text-xs font-medium text-white disabled:opacity-50"
                        >
                          {evidenceBusyId === att.id ? 'Inspecting…' : 'Inspect'}
                        </button>
                        {(att.verified_mime_type || '').startsWith('image/') ? (
                          <button
                            type="button"
                            onClick={() => {
                              setAttachmentIdInput(att.id)
                              setShowRedactor(true)
                            }}
                            className="rounded border border-slate-300 bg-white px-2.5 py-1.5 text-xs font-medium text-slate-800 hover:bg-slate-50"
                          >
                            Redact
                          </button>
                        ) : null}
                      </div>
                    </li>
                  ))}
                </ul>
              )}

              {(evidenceBusyId !== null || evidenceError !== null || evidenceAnalysis !== null) && (
                <EvidenceAnalysisCard
                  analysis={evidenceAnalysis}
                  isLoading={evidenceBusyId !== null}
                  error={evidenceError}
                />
              )}
            </div>

            <section className="space-y-3 rounded-lg border border-slate-200 bg-white p-4">
              <h3 className="text-xs font-medium text-slate-900">
                Proof &amp; dispute evidence provenance
              </h3>
              {resolutionCtxError ? (
                <div role="alert" className="rounded border border-amber-200 bg-amber-50 p-2.5 text-xs text-amber-950">
                  {resolutionCtxError}
                </div>
              ) : (
                <>
                  <LifecycleEvidenceGallery
                    title="Submitted resolution proof"
                    items={(resolutionCtx?.attempts ?? []).flatMap((a) => a.evidence ?? [])}
                    emptyText="No finalized resolution evidence uploaded yet."
                    onRequestSignedUrl={(evidenceId) =>
                      requestStaffLifecycleSignedUrl(item.tracking_ref, evidenceId)
                    }
                  />
                  <LifecycleEvidenceGallery
                    title="Finalized citizen dispute evidence"
                    items={resolutionCtx?.dispute_evidence ?? []}
                    emptyText="No finalized dispute counter-evidence attached."
                    onRequestSignedUrl={(evidenceId) =>
                      requestStaffLifecycleSignedUrl(item.tracking_ref, evidenceId)
                    }
                  />
                </>
              )}
            </section>

            <details className="rounded-lg border border-slate-200 bg-white p-3">
              <summary className="cursor-pointer text-base font-semibold text-slate-900">
                Privacy projection &amp; redaction tools
              </summary>
              <div className="mt-3 space-y-4">
                <AnonymisationInspector
                  projection={projection}
                  onAudienceChange={(nextAud) => setAudience(nextAud)}
                />
                {showRedactor && (attachmentIdInput.trim() || caseAttachments[0]?.id) ? (
                  <RedactionEditor
                    attachmentId={attachmentIdInput.trim() || caseAttachments[0]?.id || ''}
                    onClose={() => setShowRedactor(false)}
                  />
                ) : null}
                <div className="flex flex-wrap items-center gap-2">
                  <input
                    type="file"
                    accept="image/jpeg,image/png,image/webp"
                    aria-label="Select image file for derivative generation"
                    onChange={(e) => setDerivativeFile(e.target.files?.[0] ?? null)}
                    className="text-xs text-slate-700"
                  />
                  <button
                    type="button"
                    disabled={!derivativeFile}
                    onClick={() => void handleValidateSampleDerivative()}
                    className="rounded border border-slate-300 bg-white px-3 py-1 text-xs font-medium text-slate-800 disabled:opacity-50"
                  >
                    Check safe derivatives
                  </button>
                </div>
                {derivativeRes ? <EvidenceDerivativeGallery validationResult={derivativeRes} /> : null}
              </div>
            </details>
          </div>
        )}

        {activeTab === 'activity' && (
          <div className="space-y-4">
            {liveAi.error ? (
              <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-900">
                <span>{liveAi.error}</span>
                <button type="button" onClick={handleRefreshAi} className="font-medium underline">
                  Retry
                </button>
              </div>
            ) : null}

            <RunActivityPanel
              runs={effectiveAiRuns}
              executionEvents={effectiveAiEvents}
              refreshing={liveAi.loading}
              onRefresh={handleRefreshAi}
            />

            <B6EventFeedPanel
              events={b6Events ?? adaptExecutionEventsToB6(effectiveAiEvents)}
              canViewRestricted={isAdmin}
            />

            <OfficerVoiceFollowUpPanel
              caseRef={item.tracking_ref}
              departmentId={item.department_id}
            />

            <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-slate-200 bg-slate-50 p-3">
              <div>
                <h3 className="text-xs font-medium text-slate-900">Officer investigation copilot</h3>
                <p className="text-[11px] text-slate-600">
                  Generate an SOP-grounded investigation checklist and draft reply.
                </p>
              </div>
              <button
                type="button"
                disabled={copilotBusy}
                onClick={() => void handleRunCopilot()}
                className="rounded bg-[#24586D] px-3 py-1.5 text-xs font-medium text-white disabled:opacity-50"
              >
                {copilotBusy ? 'Generating…' : 'Run copilot'}
              </button>
            </div>
            <OfficerCopilotPanel brief={copilotBrief} isLoading={copilotBusy} />

            <details className="rounded-lg border border-slate-200 bg-white p-3">
              <summary className="cursor-pointer text-base font-semibold text-slate-900">
                Related incidents &amp; operational replay
              </summary>
              <div className="mt-3 space-y-4">
                <RelatedIncidentsReviewPanel
                  initialGrievanceRef={item.tracking_ref}
                  grievanceId={item.id}
                  departmentId={item.department_id}
                />
                <OperationalReplayStudio timeline={replayTimeline} />
              </div>
            </details>
          </div>
        )}

        {activeTab === 'final_review' && (
          <div className="space-y-4">
            {v4Auth ? (
              <V4CoordinationPanel
                caseId={item.id}
                role={v4Role}
                authToken={v4Auth.token}
                refreshToken={v4RefreshTick}
                onMutated={handleMutated}
                onSnapshotLoaded={handleSnapshotLoaded}
                section="final_review"
              />
            ) : (
              <p className="rounded border border-slate-200 bg-slate-50 p-3 text-xs text-slate-600">
                Sign in with an active officer session to evaluate the final resolution gate.
              </p>
            )}

            <details className="rounded-lg border border-slate-200 bg-white p-3">
              <summary className="cursor-pointer text-base font-semibold text-slate-900">
                Audit history &amp; field diffs
              </summary>
              <div className="mt-3">
                <AuditComparisonSection initialRefOrId={item.tracking_ref} embedded />
              </div>
            </details>
          </div>
        )}
      </div>

      {/* Sticky Bottom Decision Bar matching img2 */}
      <OfficerReviewDecisionBar
        grievanceRefOrId={item.tracking_ref}
        canonicalStatus={status}
        departmentId={item.department_id}
        caseVersion={caseDetailMeta?.version}
        variant="footer"
        onDecisionCommitted={handleMutated}
      />
    </section>
  )
}
