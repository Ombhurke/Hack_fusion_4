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
  EvidenceSignedUrlResponse,
  GrievanceAttachmentItem,
  OfficerResolutionContextResponse,
} from '../../types/citizen'
import type { OfficerQueueCaseCardItem } from '../../types/officer'
import { AssignmentControlPanel } from '../assignments'
import { fetchDepartmentStaff } from '../assignments/api'
import { TriageRoutingReviewCard } from '../department-ai/components/TriageRoutingReviewCard'
import type { DepartmentAiRunRecord, ExecutionEventItem } from '../department-ai/types'
import { fetchOperationalTimeline } from '../event-replay/api'
import type { OperationalReplayResponse } from '../event-replay/types'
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
  createInboundAttachmentSignedLink,
  fetchCaseCoordination,
  refreshSignedProofLink,
  reviewCaseEvidenceItem,
  type CoordinationEvidenceItemDto,
  type V4CoordinationSnapshotDto,
} from '../v4-portals/v4ApiClient'
import { V4CoordinationPanel } from '../v4-portals/V4CoordinationPanel'
import { AiProposalsCard } from './AiProposalsCard'
import { AuditComparisonSection } from './AuditComparisonPanel'
import { ContractorEvidenceReviewSection } from './ContractorEvidenceReviewSection'
import { isOverdue } from './caseDates'
import { type B6OperationalEvent } from './b6OperationalEvents'
import { humanize } from './operations/format'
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
import { OperationalPolicySummaryCard } from './OperationalPolicySummaryCard'
import { deriveOfficerWorkflowStage } from './officerWorkflowStage'
import { PriorityIntelligenceCard } from './PriorityIntelligenceCard'
import { SupportGroupSummaryCard } from './SupportGroupSummaryCard'
import { fetchGrievanceEscalationHistory, type EscalationHistoryItem } from './group2Api'
import { useCaseAiActivity } from './useCaseAiActivity'
import { awaitsWorkOrderDecision, WorkOrderDecisionCard } from './WorkOrderDecisionCard'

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
  canonical_status?: string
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
}) => {
  const { t, tDynamic, formatDateTime, language } = useLocale()
  const staffScope = useContext(StaffScopeContext)
  const isAdmin = Boolean(staffScope?.isAdmin)
  const v4Role: 'officer' | 'admin' = isAdmin ? 'admin' : 'officer'

  const hasParentAiEvents = aiExecutionEvents.length > 0
  const liveAi = useCaseAiActivity(item.tracking_ref, { enabled: !hasParentAiEvents })
  const effectiveAiEvents = hasParentAiEvents ? aiExecutionEvents : liveAi.aiExecutionEvents
  const effectiveAiRuns = aiRuns.length > 0 ? aiRuns : liveAi.aiRuns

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

  // Citizen-Department thread
  const [messagesPage, setMessagesPage] = useState<ConversationPageResponse | null>(null)
  const [replyText, setReplyText] = useState('')
  const [replyBusy, setReplyBusy] = useState(false)
  const [replyError, setReplyError] = useState<string | null>(null)

  // Evidence previews (citizen + contractor proof)
  const [caseAttachments, setCaseAttachments] = useState<GrievanceAttachmentItem[]>([])
  const [previewMap, setPreviewMap] = useState<
    Record<string, { url: string; mimeType: string; filename: string }>
  >({})
  const [previewBusyKey, setPreviewBusyKey] = useState<string | null>(null)
  const [evidenceError, setEvidenceError] = useState<string | null>(null)
  const [reviewingEvidence, setReviewingEvidence] = useState<{
    key: string
    decision: 'verified' | 'rejected'
    note: string
  } | null>(null)
  const [reviewBusy, setReviewBusy] = useState(false)
  const [contractorEvidenceCount, setContractorEvidenceCount] = useState(0)

  // Read-only work timeline
  const [replayTimeline, setReplayTimeline] = useState<OperationalReplayResponse | null>(null)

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

  // Clear stale case metadata & evidence previews when switching grievances.
  useEffect(() => {
    setCaseDetailMeta(null)
    setPreviewMap({})
    setCaseAttachments([])
    setReviewingEvidence(null)
    setContractorEvidenceCount(0)
  }, [item.tracking_ref])

  // Refresh case version/status whenever the officer returns to this browser tab.
  useEffect(() => {
    const handleFocus = () => setV4RefreshTick((t) => t + 1)
    window.addEventListener('focus', handleFocus)
    return () => window.removeEventListener('focus', handleFocus)
  }, [])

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
    void featureAuthFetch(`/officer/grievances/${encodeURIComponent(item.tracking_ref)}/internal-notes`)
      .then(async (r) => (r.ok ? ((await r.json()) as { items?: unknown[] }) : null))
      .then((res) => {
        if (active && res && Array.isArray(res.items)) setNotesCount(res.items.length)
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
              : 'Evidence unavailable.',
          )
        })
    } else if (activeTab === 'work_orders') {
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
  }, [activeTab, commChannel, item.id, item.tracking_ref])

  const handleToggleCitizenPreview = async (att: GrievanceAttachmentItem) => {
    const key = `citizen:${att.id}`
    if (previewMap[key]) {
      setPreviewMap((prev) => {
        const next = { ...prev }
        delete next[key]
        return next
      })
      return
    }
    setPreviewBusyKey(key)
    setEvidenceError(null)
    try {
      const res = await featureAuthFetch(
        `/officer/grievances/${encodeURIComponent(item.tracking_ref)}/attachments/${encodeURIComponent(att.id)}/signed-url`,
        { method: 'POST' },
      )
      if (!res.ok) {
        const err = await res.json().catch(() => ({}))
        throw new Error(err.detail || `Unable to open preview (${res.status})`)
      }
      const data = (await res.json()) as EvidenceSignedUrlResponse
      setPreviewMap((prev) => ({
        ...prev,
        [key]: {
          url: data.signed_url,
          mimeType: data.verified_mime_type,
          filename: data.filename,
        },
      }))
    } catch (err) {
      setEvidenceError(err instanceof Error ? err.message : String(err))
    } finally {
      setPreviewBusyKey(null)
    }
  }

  const handleToggleProofPreview = async (ei: CoordinationEvidenceItemDto) => {
    const key = `${ei.sourceKind}:${ei.sourceRefId}`
    if (previewMap[key]) {
      setPreviewMap((prev) => {
        const next = { ...prev }
        delete next[key]
        return next
      })
      return
    }
    if (!v4Auth?.token) return
    setPreviewBusyKey(key)
    setEvidenceError(null)
    try {
      if (ei.sourceKind === 'v4_proof_evidence') {
        const res = await refreshSignedProofLink({
          evidenceId: ei.sourceRefId,
          authToken: v4Auth.token,
        })
        if (!res.ok) throw new Error(res.message)
        setPreviewMap((prev) => ({
          ...prev,
          [key]: {
            url: res.data.signed_url,
            mimeType: ei.mimeType,
            filename: ei.filename,
          },
        }))
      } else {
        const res = await createInboundAttachmentSignedLink({
          role: v4Role,
          caseId: item.id,
          attachmentId: ei.sourceRefId,
          authToken: v4Auth.token,
        })
        if (!res.ok) throw new Error(res.message)
        setPreviewMap((prev) => ({
          ...prev,
          [key]: {
            url: res.data.signed_url,
            mimeType: res.data.mime_type || ei.mimeType,
            filename: res.data.filename || ei.filename,
          },
        }))
      }
    } catch (err) {
      setEvidenceError(err instanceof Error ? err.message : String(err))
    } finally {
      setPreviewBusyKey(null)
    }
  }

  const handleCommitEvidenceReview = async (ei: CoordinationEvidenceItemDto) => {
    if (!v4Auth?.token || !v4Snapshot || !reviewingEvidence) return
    const rationale = reviewingEvidence.note.trim()
    if (rationale.length < 5) {
      setEvidenceError('Add a short note (min 5 chars).')
      return
    }
    setReviewBusy(true)
    setEvidenceError(null)
    const res = await reviewCaseEvidenceItem({
      role: v4Role,
      caseId: item.id,
      sourceKind: ei.sourceKind,
      sourceRefId: ei.sourceRefId,
      decision: reviewingEvidence.decision,
      relevanceStatus: reviewingEvidence.decision === 'verified' ? 'relevant' : 'irrelevant',
      rationale,
      expectedEpoch: v4Snapshot.epoch,
      expectedPackageVersion: ei.packageVersion ?? null,
      expectedReviewRevision: ei.reviewRevision,
      expectedContentSha256: ei.contentSha256 || null,
      authToken: v4Auth.token,
    })
    setReviewBusy(false)
    if (!res.ok) {
      setEvidenceError(res.message)
      return
    }
    setReviewingEvidence(null)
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

  const stage = deriveOfficerWorkflowStage({
    canonicalStatus: v4Snapshot?.officialStatus ?? item.canonical_status,
    snap: v4Snapshot,
    latestRun: effectiveAiRuns[0] ?? null,
    aiLoadError: liveAi.error,
  })
  const nextStepKey = getNextStepKeyFromStage(stage.key)

  const status = v4Snapshot?.officialStatus ?? caseDetailMeta?.canonical_status ?? item.canonical_status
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
    ['work_orders', 'Work Orders & Timeline'],
    ['final_review', 'Final Review'],
  ]

  const fullComplaint =
    caseDetailMeta?.raw_complaint_text?.trim() ||
    item.public_summary?.trim() ||
    'No description was given.'
  const aiSummaryTrimmed = caseDetailMeta?.ai_summary?.trim() || ''
  const isLongComplaint = Boolean(aiSummaryTrimmed) || fullComplaint.length > 220
  const locationDisplay = formatCompactLocation(item.locality, item.taluka_name)
  const readableReviewReason = humanizePolicyReason(caseDetailMeta?.policy_review_reason)
  const latestAiRun = effectiveAiRuns[0] ?? null

  const combinedWorkTimeline = React.useMemo(() => {
    const entries: Array<{
      id: string
      timestamp: string
      badge: string
      actor: string
      summary: string
      status?: string | null
    }> = []

    for (const ev of replayTimeline?.events ?? []) {
      entries.push({
        id: `replay:${ev.event_id}`,
        timestamp: ev.timestamp,
        badge: humanize(ev.event_type),
        actor: humanize(ev.actor_kind),
        summary: ev.summary,
        status: typeof ev.payload?.to_status === 'string' ? ev.payload.to_status : null,
      })
    }

    for (const ev of effectiveAiEvents) {
      const payload = ev.safe_payload ?? {}
      const payloadSummary =
        typeof payload.summary === 'string'
          ? payload.summary
          : typeof payload.message === 'string'
            ? payload.message
            : humanize(ev.event_type)
      const payloadStatus = typeof payload.status === 'string' ? payload.status : null
      entries.push({
        id: `ai:${ev.seq_id}`,
        timestamp: ev.occurred_at,
        badge: 'Agent',
        actor: typeof payload.agent_name === 'string' ? payload.agent_name : 'AI Agent',
        summary: payloadSummary,
        status: payloadStatus,
      })
    }

    return entries.sort(
      (a, b) => new Date(a.timestamp).getTime() - new Date(b.timestamp).getTime(),
    )
  }, [effectiveAiEvents, replayTimeline?.events])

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
                    {showRoutingPanel ? 'Hide routing & policy' : 'View routing & policy'}
                  </button>
                </section>

                <section className="pt-5">
                  <h2 className="text-sm font-semibold text-[var(--ls-ink)]">Internal notes</h2>
                  <p className="mt-1.5 text-sm text-[var(--ls-muted)]">
                    {notesCount === null
                      ? 'Staff only'
                      : notesCount === 0
                        ? 'No notes yet'
                        : `${notesCount} note${notesCount === 1 ? '' : 's'}`}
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
                      ? `${caseAttachments.length} attachment${caseAttachments.length === 1 ? '' : 's'}`
                      : 'No attachments yet'}
                    {caseDetailMeta?.related_grievances && caseDetailMeta.related_grievances.length > 0
                      ? ` · ${caseDetailMeta.related_grievances.length} related`
                      : ''}
                  </p>
                  <div className="mt-2.5 flex flex-wrap items-center gap-4">
                    <button
                      type="button"
                      onClick={() => setActiveTab('evidence')}
                      className="text-sm font-medium text-[var(--ls-brand)] hover:underline"
                    >
                      Open evidence
                    </button>
                    <button
                      type="button"
                      aria-expanded={showRelatedPanel}
                      onClick={() => setShowRelatedPanel((v) => !v)}
                      className="text-sm font-medium text-[var(--ls-brand)] hover:underline"
                    >
                      {showRelatedPanel ? 'Hide related' : 'Related reports'}
                    </button>
                  </div>
                </section>

                <section className="py-5">
                  <h2 className="text-sm font-semibold text-[var(--ls-ink)]">Responsible officer</h2>
                  <p className="mt-1.5 text-sm text-[var(--ls-ink-secondary)]">
                    {item.assigned_officer_id ? officerLabel : 'Unassigned'}
                  </p>
                  <button
                    type="button"
                    aria-expanded={showAssignmentPanel}
                    onClick={() => setShowAssignmentPanel((v) => !v)}
                    className="mt-2.5 text-xs font-medium text-[var(--ls-muted)] hover:text-[var(--ls-ink)] hover:underline"
                  >
                    {showAssignmentPanel ? 'Hide override' : 'Manual override'}
                  </button>
                </section>

                <section className="pt-5">
                  <h2 className="text-sm font-semibold text-[var(--ls-ink)]">AI activity</h2>
                  <p className="mt-1.5 text-sm text-[var(--ls-muted)]">
                    {latestAiRun
                      ? `Latest run: ${humanize(latestAiRun.status)}`
                      : aiSummaryTrimmed
                        ? 'Summary available'
                        : 'No runs yet'}
                  </p>
                  <button
                    type="button"
                    onClick={() => setActiveTab('work_orders')}
                    className="mt-2.5 text-sm font-medium text-[var(--ls-brand)] hover:underline"
                  >
                    Open timeline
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
                <div className="rounded-lg border border-[var(--ls-state-warning-border)] bg-[var(--ls-state-warning-bg)]/70 px-3.5 py-2 text-xs text-[var(--ls-state-warning-fg)]">
                  Manual override — all changes are audited.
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
          <div className="space-y-4">
            {v4Snapshot?.workOrderTaskId ? (
              <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-[var(--ls-divider)] bg-[var(--ls-canvas)] px-4 py-3 text-sm">
                <div className="min-w-0">
                  <h3 className="truncate font-semibold text-[var(--ls-ink)]">
                    {v4Snapshot.workOrderTitle || 'Work order'}
                  </h3>
                  <p className="font-mono text-xs text-[var(--ls-muted)]">
                    Rev {v4Snapshot.workOrderRevision}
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
            ) : null}

            {awaitsWorkOrderDecision(v4Snapshot) ? (
              <button type="button" onClick={() => setActiveTab('final_review')} className="text-sm font-semibold text-[var(--ls-brand)] underline">
                Pending work order decision — Open Final Review
              </button>
            ) : null}

            {combinedWorkTimeline.length === 0 ? (
              <p className="rounded-xl border border-[var(--ls-divider)] bg-[var(--ls-canvas)] px-4 py-6 text-center text-sm text-[var(--ls-muted)]">
                No work timeline entries yet.
              </p>
            ) : (
              <ol className="relative ml-2 space-y-4 border-l border-[var(--ls-divider)] pl-5">
                {combinedWorkTimeline.map((entry) => (
                  <li key={entry.id} className="relative">
                    <span
                      aria-hidden="true"
                      className="absolute -left-[25px] top-1.5 h-2.5 w-2.5 rounded-full border-2 border-[var(--ls-surface)] bg-[var(--ls-brand)]"
                    />
                    <div className="rounded-lg border border-[var(--ls-divider)] bg-[var(--ls-surface)] px-3.5 py-2.5">
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <div className="flex flex-wrap items-center gap-1.5">
                          <span className="rounded bg-[var(--ls-surface-subtle)] px-1.5 py-0.5 text-[10px] font-semibold uppercase tracking-wide text-[var(--ls-brand)]">
                            {entry.badge}
                          </span>
                          <span className="text-xs text-[var(--ls-muted)]">{entry.actor}</span>
                          {entry.status ? (
                            <StatusBadge size="sm" label={humanize(entry.status)} tone={statusTone(entry.status)} />
                          ) : null}
                        </div>
                        <time className="font-mono text-[11px] tabular-nums text-[var(--ls-muted)]">
                          {formatDateTime(entry.timestamp)}
                        </time>
                      </div>
                      <p className="mt-1 text-sm text-[var(--ls-ink)]">{entry.summary}</p>
                    </div>
                  </li>
                ))}
              </ol>
            )}
          </div>
        )}

        {activeTab === 'conversation' && (
          <div className="space-y-4">
            <div
              role="tablist"
              aria-label="Conversation channel"
              className="inline-flex flex-wrap gap-1 rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface-subtle)] p-1"
            >
              {(
                [
                  ['email', 'Email'],
                  ['whatsapp', 'WhatsApp'],
                  ['citizen', 'Citizen'],
                  ['internal', 'Notes'],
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
                      ? 'bg-[var(--ls-surface)] text-[var(--ls-heading)] shadow-xs'
                      : 'text-[var(--ls-ink-secondary)] hover:text-[var(--ls-heading)]'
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
              <p className="rounded border border-[var(--ls-border)] bg-[var(--ls-surface-subtle)] p-3 text-xs text-[var(--ls-ink-secondary)]">
                Sign in with an active officer session to access Gmail coordination.
              </p>
            ) : null}

            {commChannel === 'whatsapp' ? (
              <WhatsAppChannelStatusPanel caseId={item.id} />
            ) : null}

            {commChannel === 'internal' ? (
              <section className="space-y-2 rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface)] p-4">
                <div className="flex items-center justify-between gap-2">
                  <h3 className="text-xs font-medium text-[var(--ls-heading)]">Internal notes</h3>
                  <StatusBadge label="Staff only" tone="neutral" />
                </div>
                <InternalOfficerNotesPanel grievanceRefOrId={item.tracking_ref} />
              </section>
            ) : null}

            {commChannel === 'citizen' ? (
              <section className="space-y-3 rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface)] p-4">
                <div className="flex items-center justify-between gap-2">
                  <h3 className="text-xs font-medium text-[var(--ls-heading)]">Citizen thread</h3>
                  <StatusBadge label="Citizen-visible" tone="info" />
                </div>
                {replyError ? (
                  <div role="alert" className="rounded border border-[var(--ls-state-danger-border)] bg-[var(--ls-state-danger-bg)] p-2 text-xs text-[var(--ls-state-danger-fg)]">
                    {replyError}
                  </div>
                ) : null}
                <div className="max-h-72 space-y-2 overflow-y-auto rounded border border-[var(--ls-border)] bg-[var(--ls-surface-subtle)] p-3 text-xs">
                  {!messagesPage || !Array.isArray(messagesPage.items) || messagesPage.items.length === 0 ? (
                    <p className="text-[var(--ls-muted)]">No messages recorded on this thread yet.</p>
                  ) : (
                    messagesPage.items.map((msg) => (
                      <div key={msg.id} className="rounded border border-[var(--ls-border)] bg-[var(--ls-surface)] p-2.5">
                        <div className="flex justify-between gap-2 text-[11px] text-[var(--ls-ink-secondary)]">
                          <span className="font-medium">{msg.sender_label || msg.sender_type}</span>
                          <span className="font-mono tabular-nums">{formatDateTime(msg.created_at)}</span>
                        </div>
                        <p className="mt-1 whitespace-pre-wrap text-[var(--ls-ink)]">{msg.message_body}</p>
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
                    className="w-full rounded border border-[var(--ls-border-strong)] p-2 text-xs focus:border-[var(--ls-focus-ring)] focus:outline-none focus:ring-1 focus:ring-[var(--ls-focus-ring)]"
                  />
                  <button
                    type="submit"
                    disabled={replyBusy || !replyText.trim()}
                    className="rounded bg-[var(--ls-brand)] px-3.5 py-1.5 text-xs font-medium text-[var(--ls-on-brand)] disabled:opacity-50"
                  >
                    {replyBusy ? 'Sending...' : 'Send reply'}
                  </button>
                </form>
              </section>
            ) : null}
          </div>
        )}

        {activeTab === 'evidence' && (
          <div className="space-y-5">
            {evidenceError ? (
              <div role="alert" className="rounded-lg border border-[var(--ls-state-danger-border)] bg-[var(--ls-state-danger-bg)] px-3 py-2 text-xs text-[var(--ls-state-danger-fg)]">
                {evidenceError}
              </div>
            ) : null}

            {/* Citizen Evidence */}
            <section className="space-y-2.5">
              <div className="flex items-center justify-between gap-2">
                <h3 className="text-sm font-semibold text-[var(--ls-ink)]">Citizen evidence</h3>
                <StatusBadge size="sm" label="Citizen" tone="info" />
              </div>
              {caseAttachments.length === 0 ? (
                <p className="rounded-lg border border-[var(--ls-divider)] bg-[var(--ls-canvas)] px-3.5 py-3 text-xs text-[var(--ls-muted)]">
                  No files
                </p>
              ) : (
                <ul className="space-y-2">
                  {caseAttachments.map((att) => {
                    const key = `citizen:${att.id}`
                    const preview = previewMap[key]
                    return (
                      <li key={att.id} className="rounded-lg border border-[var(--ls-divider)] bg-[var(--ls-canvas)] p-3 text-xs">
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <div className="min-w-0">
                            <p translate="no" className="notranslate truncate font-medium text-[var(--ls-ink)]">
                              {att.original_filename}
                            </p>
                            <p className="font-mono text-[11px] text-[var(--ls-muted)]">
                              {Math.max(1, Math.round(att.file_size_bytes / 1024))} KB
                            </p>
                          </div>
                          <button
                            type="button"
                            disabled={previewBusyKey === key}
                            onClick={() => void handleToggleCitizenPreview(att)}
                            className="rounded-md border border-[var(--ls-divider)] bg-[var(--ls-surface)] px-3 py-1 text-xs font-medium text-[var(--ls-ink)] hover:bg-[var(--ls-hover)] disabled:opacity-50"
                          >
                            {previewBusyKey === key ? 'Loading…' : preview ? 'Hide' : 'View'}
                          </button>
                        </div>
                        {preview ? (
                          <div className="mt-2.5 rounded border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-2">
                            {preview.mimeType.startsWith('image/') ? (
                              <img src={preview.url} alt={preview.filename} className="max-h-72 w-auto rounded object-contain" />
                            ) : preview.mimeType.startsWith('video/') ? (
                              <video controls preload="metadata" src={preview.url} className="max-h-72 w-full rounded bg-[var(--ls-neutral-950)]" />
                            ) : (
                              <a href={preview.url} target="_blank" rel="noopener noreferrer" className="font-medium text-[var(--ls-brand)] underline">
                                Open {preview.filename}
                              </a>
                            )}
                          </div>
                        ) : null}
                      </li>
                    )
                  })}
                </ul>
              )}
            </section>

            {/* Contractor Proof of Solution */}
            <section className="space-y-2.5">
              <div className="flex items-center justify-between gap-2">
                <h3 className="text-sm font-semibold text-[var(--ls-ink)]">Contractor proof of solution</h3>
                <StatusBadge size="sm" label="Contractor" tone="success" />
              </div>

              <ContractorEvidenceReviewSection
                trackingRef={item.tracking_ref}
                grievanceId={item.id}
                refreshToken={v4RefreshTick}
                onMutated={handleMutated}
                onCountChange={setContractorEvidenceCount}
              />

              {(v4Snapshot?.evidenceItems ?? []).length > 0 ? (
                <ul className="space-y-2">
                  {(v4Snapshot?.evidenceItems ?? []).map((ei) => {
                    const key = `${ei.sourceKind}:${ei.sourceRefId}`
                    const preview = previewMap[key]
                    return (
                      <li key={key} className="rounded-lg border border-[var(--ls-divider)] bg-[var(--ls-canvas)] p-3 text-xs">
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <div className="min-w-0 space-y-0.5">
                            <div className="flex flex-wrap items-center gap-2">
                              <p translate="no" className="notranslate truncate font-medium text-[var(--ls-ink)]">
                                {ei.filename}
                              </p>
                              <StatusBadge
                                size="sm"
                                label={
                                  ei.verificationStatus === 'verified'
                                    ? 'Verified'
                                    : ei.verificationStatus === 'rejected'
                                      ? 'Rejected'
                                      : 'Pending'
                                }
                                tone={
                                  ei.verificationStatus === 'verified'
                                    ? 'success'
                                    : ei.verificationStatus === 'rejected'
                                      ? 'danger'
                                      : 'warning'
                                }
                              />
                            </div>
                            <p className="font-mono text-[11px] text-[var(--ls-muted)]">
                              {ei.sourceRole === 'contractor_email' ? 'Contractor' : humanize(ei.sourceRole)} · {formatDateTime(ei.receivedAtIso)}
                            </p>
                          </div>
                          <div className="flex shrink-0 items-center gap-1.5">
                            {ei.canSignLink ? (
                              <button
                                type="button"
                                disabled={previewBusyKey === key}
                                onClick={() => void handleToggleProofPreview(ei)}
                                className="rounded-md border border-[var(--ls-divider)] bg-[var(--ls-surface)] px-3 py-1 text-xs font-medium text-[var(--ls-ink)] hover:bg-[var(--ls-hover)] disabled:opacity-50"
                              >
                                {previewBusyKey === key ? 'Loading…' : preview ? 'Hide' : 'View'}
                              </button>
                            ) : null}
                            {ei.canReview && ei.verificationStatus !== 'verified' ? (
                              <>
                                <button
                                  type="button"
                                  disabled={reviewBusy}
                                  onClick={() =>
                                    setReviewingEvidence({
                                      key,
                                      decision: 'verified',
                                      note: '',
                                    })
                                  }
                                  className="rounded-md bg-[var(--ls-brand)] px-2.5 py-1 text-xs font-medium text-[var(--ls-on-brand)] hover:bg-[var(--ls-brand-hover)] disabled:opacity-50"
                                >
                                  Verify
                                </button>
                                <button
                                  type="button"
                                  disabled={reviewBusy}
                                  onClick={() =>
                                    setReviewingEvidence({
                                      key,
                                      decision: 'rejected',
                                      note: '',
                                    })
                                  }
                                  className="rounded-md border border-[var(--ls-state-danger-border)] bg-[var(--ls-surface)] px-2.5 py-1 text-xs font-medium text-[var(--ls-state-danger-fg)] hover:bg-[var(--ls-state-danger-bg)] disabled:opacity-50"
                                >
                                  Reject
                                </button>
                              </>
                            ) : null}
                          </div>
                        </div>
                        {reviewingEvidence?.key === key ? (
                          <div className="mt-2 flex flex-wrap items-center gap-2 border-t border-[var(--ls-divider)] pt-2">
                            <input
                              type="text"
                              value={reviewingEvidence.note}
                              onChange={(e) =>
                                setReviewingEvidence((prev) =>
                                  prev ? { ...prev, note: e.target.value } : null,
                                )
                              }
                              placeholder={
                                reviewingEvidence.decision === 'verified'
                                  ? 'Verification note (min 5 chars)...'
                                  : 'Rejection reason (min 5 chars)...'
                              }
                              className="min-w-48 flex-1 rounded-md border border-[var(--ls-divider)] bg-[var(--ls-surface)] px-2.5 py-1 text-xs text-[var(--ls-ink)] focus:border-[var(--ls-focus-ring)] focus:outline-none"
                            />
                            <button
                              type="button"
                              disabled={reviewBusy}
                              onClick={() => void handleCommitEvidenceReview(ei)}
                              className={`rounded-md px-2.5 py-1 text-xs font-medium disabled:opacity-50 ${
                                reviewingEvidence.decision === 'verified'
                                  ? 'bg-[var(--ls-brand)] text-[var(--ls-on-brand)] hover:bg-[var(--ls-brand-hover)]'
                                  : 'bg-[var(--ls-red-700)] text-white hover:opacity-90'
                              }`}
                            >
                              {reviewBusy ? 'Saving…' : reviewingEvidence.decision === 'verified' ? 'Confirm' : 'Confirm reject'}
                            </button>
                            <button
                              type="button"
                              disabled={reviewBusy}
                              onClick={() => setReviewingEvidence(null)}
                              className="rounded-md border border-[var(--ls-divider)] bg-[var(--ls-surface)] px-2.5 py-1 text-xs text-[var(--ls-ink)] hover:bg-[var(--ls-hover)]"
                            >
                              Cancel
                            </button>
                          </div>
                        ) : null}
                        {preview ? (
                          <div className="mt-2.5 rounded border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-2">
                            {preview.mimeType.startsWith('image/') ? (
                              <img src={preview.url} alt={preview.filename} className="max-h-72 w-auto rounded object-contain" />
                            ) : preview.mimeType.startsWith('video/') ? (
                              <video controls preload="metadata" src={preview.url} className="max-h-72 w-full rounded bg-[var(--ls-neutral-950)]" />
                            ) : (
                              <a href={preview.url} target="_blank" rel="noopener noreferrer" className="font-medium text-[var(--ls-brand)] underline">
                                Open {preview.filename}
                              </a>
                            )}
                          </div>
                        ) : null}
                      </li>
                    )
                  })}
                </ul>
              ) : null}

              {!resolutionCtxError && (resolutionCtx?.attempts ?? []).flatMap((a) => a.evidence ?? []).length > 0 ? (
                <LifecycleEvidenceGallery
                  items={(resolutionCtx?.attempts ?? []).flatMap((a) => a.evidence ?? [])}
                  onRequestSignedUrl={(evidenceId) =>
                    requestStaffLifecycleSignedUrl(item.tracking_ref, evidenceId)
                  }
                />
              ) : null}

              {contractorEvidenceCount === 0 &&
              (v4Snapshot?.evidenceItems ?? []).length === 0 &&
              (resolutionCtx?.attempts ?? []).flatMap((a) => a.evidence ?? []).length === 0 ? (
                <p className="rounded-lg border border-[var(--ls-divider)] bg-[var(--ls-canvas)] px-3.5 py-3 text-xs text-[var(--ls-muted)]">
                  No files
                </p>
              ) : null}
            </section>

            {/* Citizen dispute evidence (only when present) */}
            {!resolutionCtxError && (resolutionCtx?.dispute_evidence ?? []).length > 0 ? (
              <section className="space-y-2.5">
                <div className="flex items-center justify-between gap-2">
                  <h3 className="text-sm font-semibold text-[var(--ls-ink)]">Citizen dispute evidence</h3>
                  <StatusBadge size="sm" label="Dispute" tone="warning" />
                </div>
                <LifecycleEvidenceGallery
                  items={resolutionCtx?.dispute_evidence ?? []}
                  onRequestSignedUrl={(evidenceId) =>
                    requestStaffLifecycleSignedUrl(item.tracking_ref, evidenceId)
                  }
                />
              </section>
            ) : null}
          </div>
        )}

        {activeTab === 'final_review' && (
          <div className="space-y-4">
            {v4Auth && v4Snapshot ? (
              <WorkOrderDecisionCard
                key={item.id}
                caseId={item.id}
                role={v4Role}
                authToken={v4Auth.token}
                snapshot={v4Snapshot}
                hasOfficer={Boolean(item.assigned_officer_id)}
                onDecided={handleMutated}
              />
            ) : null}
            <AiProposalsCard key={`proposals-${item.id}`} grievanceId={item.id} refreshToken={v4RefreshTick} onDecided={handleMutated} />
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
              <p className="rounded border border-[var(--ls-border)] bg-[var(--ls-surface-subtle)] p-3 text-xs text-[var(--ls-ink-secondary)]">
                Sign in with an active officer session to evaluate the final resolution gate.
              </p>
            )}

            <details className="rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface)] px-4 py-3">
              <summary className="cursor-pointer text-sm font-semibold text-[var(--ls-heading)]">
                Audit history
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
        onConflictRefreshed={handleMutated}
      />
    </section>
  )
}
