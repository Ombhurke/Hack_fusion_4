/**
 * B09 real case-scoped v4 portal host for authenticated Citizen/Officer/Admin hosts.
 *
 * Security & craft invariants:
 * - Zero hardcoded LS-SIM fixtures or fake activity.
 * - Zero client-side role toggle buttons: identity & role come strictly from server auth.
 * - Clears previous case/account data immediately when switching scope.
 * - Fetches real proof items, notices, coverage (staff), independent review entries (staff),
 *   and recurrence watches/candidates (staff); enables writes ONLY on server capability + auth.
 * - Refreshes workspace and sub-panel data after confirmed writes.
 * - Trilingual UI labels (en / hi / mr) on a quiet 4px neutral grid.
 */

import { useEffect, useRef, useState } from 'react'
import {
  CitizenConsultationCard,
  type CitizenOutcomeOption,
  type ConsultationLocale,
} from '../v4-consultation'
import { CoverageAndLocalFailurePanel } from '../v4-coverage'
import { MilestoneNoticeWidget, type NoticeReceiptItemView } from '../v4-notices'
import { ProofPackageViewer, type ProofEvidenceItemView } from '../v4-proof'
import { RecurrenceWatchPanel, type RecurrenceCandidateView } from '../v4-recurrence'
import { IndependentReviewDeskPanel, type ReviewDeskDecision } from '../v4-review'
import {
  type CoverageEvaluationApiDto,
  MAX_PROOF_UPLOAD_BYTES,
  type RecurrenceWatchApiDto,
  type ReviewQueueEntryApiDto,
  type WorkOrderDecisionKind,
  fetchCaseNoticeReceipts,
  fetchCaseRecurrenceWatches,
  fetchCaseReviewEntries,
  fetchLatestCycleCoverage,
  fetchProofPackageEvidence,
  fetchWatchCandidates,
  refreshSignedProofLink,
  submitConsultationReply,
  submitIndependentReviewDecision,
  submitWorkOrderDecision,
  uploadProofEvidenceFile,
} from './v4ApiClient'
import { type ServerVerifiedV4Role, useV4CaseWorkspace } from './useV4CaseWorkspace'
import { V4CoordinationPanel } from './V4CoordinationPanel'

export interface V4CaseWorkspaceHostProps {
  caseId: string | null
  accountId: string | null
  serverRole: ServerVerifiedV4Role | null
  authToken: string | null
  locale?: ConsultationLocale
  apiBaseUrl?: string
}

interface HostStrings {
  loading: string
  noCase: string
  accessDenied: string
  stale: string
  loadError: string
  unavailableTitle: string
  owner: string
  unassigned: string
  sla: string
  notSet: string
  blocker: string
  noBlocker: string
  nextAction: string
  awaitingServer: string
  uploadProof: string
  uploading: string
  uploadSuccess: string
  signedLinkReady: string
  openDerivative: string
  replySaved: string
  replyLate: string
  reviewSaved: string
  subPanelUnavailable: string
  refresh: string
}

const HOST_LABELS: Record<ConsultationLocale, HostStrings> = {
  en: {
    loading: 'Loading case packet…',
    noCase: 'No case selected.',
    accessDenied: 'Access denied',
    stale: 'Packet stale — refresh required',
    loadError: 'Unable to load case packet',
    unavailableTitle: 'v4 workflow endpoint unavailable',
    owner: 'Owner',
    unassigned: 'Unassigned',
    sla: 'Official SLA deadline',
    notSet: 'Not set',
    blocker: 'Blocker',
    noBlocker: 'None recorded',
    nextAction: 'Next permitted action',
    awaitingServer: 'Awaiting server assessment',
    uploadProof: 'Upload proof file',
    uploading: 'Uploading…',
    uploadSuccess: 'Proof uploaded and verified by server.',
    signedLinkReady: 'Authorized sanitized link ready',
    openDerivative: 'Open sanitized proof',
    replySaved: 'Your verification response was recorded.',
    replyLate: 'Late reply preserved in audit history for review.',
    reviewSaved: 'Independent review decision recorded.',
    subPanelUnavailable: 'Endpoint not yet registered on backend.',
    refresh: 'Refresh',
  },
  hi: {
    loading: 'केस पैकेट लोड हो रहा है…',
    noCase: 'कोई केस चयनित नहीं है।',
    accessDenied: 'पहुंच अस्वीकृत',
    stale: 'पैकेट पुराना हो गया — रीफ्रेश करें',
    loadError: 'केस पैकेट लोड नहीं हो सका',
    unavailableTitle: 'v4 वर्कफ़्लो एंडपॉइंट उपलब्ध नहीं है',
    owner: 'जिम्मेदार अधिकारी',
    unassigned: 'अनावंटित',
    sla: 'आधिकारिक SLA अंतिम तिथि',
    notSet: 'निर्धारित नहीं',
    blocker: 'अवरोध',
    noBlocker: 'कोई अवरोध दर्ज नहीं',
    nextAction: 'अगली अनुमत कार्रवाई',
    awaitingServer: 'सर्वर मूल्यांकन की प्रतीक्षा',
    uploadProof: 'प्रमाण फ़ाइल अपलोड करें',
    uploading: 'अपलोड हो रहा है…',
    uploadSuccess: 'प्रमाण अपलोड और सर्वर द्वारा सत्यापित हुआ।',
    signedLinkReady: 'अधिकृत सुरक्षित लिंक तैयार है',
    openDerivative: 'सुरक्षित प्रमाण खोलें',
    replySaved: 'आपकी सत्यापन प्रतिक्रिया दर्ज कर ली गई है।',
    replyLate: 'देर से मिला उत्तर ऑडिट इतिहास में सुरक्षित है।',
    reviewSaved: 'स्वतंत्र समीक्षा निर्णय दर्ज हुआ।',
    subPanelUnavailable: 'यह एंडपॉइंट अभी बैकएंड पर पंजीकृत नहीं है।',
    refresh: 'रीफ्रेश',
  },
  mr: {
    loading: 'प्रकरण पॅकेट लोड होत आहे…',
    noCase: 'कोणतेही प्रकरण निवडलेले नाही.',
    accessDenied: 'प्रवेश नाकारला',
    stale: 'पॅकेट जुने झाले — रीफ्रेश करा',
    loadError: 'प्रकरण पॅकेट लोड होऊ शकले नाही',
    unavailableTitle: 'v4 कार्यप्रवाह एंडपॉइंट उपलब्ध नाही',
    owner: 'जबाबदार अधिकारी',
    unassigned: 'नेमलेले नाही',
    sla: 'अधिकृत SLA अंतिम तारीख',
    notSet: 'ठरवलेली नाही',
    blocker: 'अडथळा',
    noBlocker: 'कोणताही अडथळा नोंदवलेला नाही',
    nextAction: 'पुढील अनुमत कृती',
    awaitingServer: 'सर्व्हर मूल्यांकनाची प्रतीक्षा',
    uploadProof: 'पुरावा फाइल अपलोड करा',
    uploading: 'अपलोड होत आहे…',
    uploadSuccess: 'पुरावा अपलोड व सर्व्हरकडून तपासला गेला.',
    signedLinkReady: 'अधिकृत सुरक्षित लिंक तयार आहे',
    openDerivative: 'सुरक्षित पुरावा उघडा',
    replySaved: 'तुमचा पडताळणी प्रतिसाद नोंदवला गेला.',
    replyLate: 'उशिरा मिळालेला प्रतिसाद ऑडिट इतिहासात जतन केला आहे.',
    reviewSaved: 'स्वतंत्र पुनरावलोकन निर्णय नोंदवला गेला.',
    subPanelUnavailable: 'हा एंडपॉइंट अद्याप बॅकएंडवर नोंदवलेला नाही.',
    refresh: 'रीफ्रेश',
  },
}

interface SubPanelData {
  scopeKey: string
  proofItems: ProofEvidenceItemView[]
  proofNote: string | null
  notices: NoticeReceiptItemView[]
  noticeNote: string | null
  coverage: CoverageEvaluationApiDto | null
  reviewEntries: ReviewQueueEntryApiDto[]
  watches: Array<{ watch: RecurrenceWatchApiDto; candidates: RecurrenceCandidateView[] }>
}

const EMPTY_SUB_DATA: SubPanelData = {
  scopeKey: '',
  proofItems: [],
  proofNote: null,
  notices: [],
  noticeNote: null,
  coverage: null,
  reviewEntries: [],
  watches: [],
}

function makeClientIdempotencyKey(caseId: string, file: File): string {
  const nonce = `${Date.now()}-${Math.random().toString(36).slice(2, 10)}`
  return `ui-proof-${caseId.slice(0, 12)}-${file.size}-${nonce}`
}

export function V4CaseWorkspaceHost({
  caseId,
  accountId,
  serverRole,
  authToken,
  locale = 'en',
  apiBaseUrl,
}: V4CaseWorkspaceHostProps) {
  const t = HOST_LABELS[locale]
  const ws = useV4CaseWorkspace({
    caseId,
    accountId,
    serverRole,
    authToken,
    apiBaseUrl,
  })

  const [subRefresh, setSubRefresh] = useState(0)
  const [subData, setSubData] = useState<SubPanelData>(EMPTY_SUB_DATA)
  const [actionBusy, setActionBusy] = useState(false)
  const [woRationale, setWoRationale] = useState('')
  const [actionStatus, setActionStatus] = useState<{
    scopeKey: string
    kind: 'success' | 'error'
    text: string
  } | null>(null)
  const [signedLink, setSignedLink] = useState<{
    scopeKey: string
    evidenceId: string
    url: string
    expiresAt: string
  } | null>(null)
  const [lastOutcome, setLastOutcome] = useState<{
    scopeKey: string
    outcome: CitizenOutcomeOption
  } | null>(null)
  const fileInputRef = useRef<HTMLInputElement | null>(null)

  const scopeKey = `${accountId ?? ''}|${serverRole ?? ''}|${caseId ?? ''}`
  const isStaff = serverRole === 'officer' || serverRole === 'admin'
  const readyData = ws.status === 'ready' ? ws.data : null

  useEffect(() => {
    if (!readyData || !authToken || !caseId || !serverRole) return
    const controller = new AbortController()
    const currentScope = scopeKey
    const caps = readyData.capabilities
    const pkgId = readyData.proofPackage?.packageId ?? null
    const cycleId = readyData.consultation?.cycleId ?? null

    void (async () => {
      const next: SubPanelData = {
        scopeKey: currentScope,
        proofItems: [],
        proofNote: null,
        notices: [],
        noticeNote: null,
        coverage: null,
        reviewEntries: [],
        watches: [],
      }

      const tasks: Promise<void>[] = []

      if (pkgId) {
        tasks.push(
          fetchProofPackageEvidence({
            packageId: pkgId,
            authToken,
            apiBaseUrl,
            signal: controller.signal,
          }).then((res) => {
            if (controller.signal.aborted) return
            if (res.ok) {
              next.proofItems = res.data
            } else {
              next.proofNote =
                res.kind === 'unavailable' ? t.subPanelUnavailable : res.message
            }
          }),
        )
      }

      if (caps?.canViewNotices !== false) {
        tasks.push(
          fetchCaseNoticeReceipts({
            caseId,
            authToken,
            apiBaseUrl,
            signal: controller.signal,
          }).then((res) => {
            if (controller.signal.aborted) return
            if (res.ok) {
              next.notices = res.data
            } else if (res.kind !== 'unavailable') {
              next.noticeNote = res.message
            } else {
              next.noticeNote = t.subPanelUnavailable
            }
          }),
        )
      }

      if (isStaff && cycleId && caps?.canViewCoverage !== false) {
        tasks.push(
          fetchLatestCycleCoverage({
            cycleId,
            authToken,
            apiBaseUrl,
            signal: controller.signal,
          }).then((res) => {
            if (controller.signal.aborted) return
            if (res.ok) next.coverage = res.data
          }),
        )
      }

      if (serverRole === 'officer' || serverRole === 'admin') {
        tasks.push(
          fetchCaseReviewEntries({
            caseId,
            authToken,
            apiBaseUrl,
            signal: controller.signal,
          }).then((res) => {
            if (controller.signal.aborted) return
            if (res.ok) next.reviewEntries = res.data
          }),
        )
      }

      if (isStaff && caps?.canViewRecurrence !== false) {
        tasks.push(
          fetchCaseRecurrenceWatches({
            caseId,
            authToken,
            apiBaseUrl,
            signal: controller.signal,
          }).then(async (res) => {
            if (controller.signal.aborted || !res.ok) return
            const watchPairs = await Promise.all(
              res.data.map(async (watch) => {
                const cRes = await fetchWatchCandidates({
                  watchId: watch.watch_id,
                  assetOrSegmentId: watch.asset_or_segment_id,
                  priorResolutionId: watch.prior_resolution_id,
                  authToken,
                  apiBaseUrl,
                  signal: controller.signal,
                })
                return {
                  watch,
                  candidates: cRes.ok ? cRes.data : [],
                }
              }),
            )
            if (!controller.signal.aborted) {
              next.watches = watchPairs
            }
          }),
        )
      }

      await Promise.all(tasks)
      if (!controller.signal.aborted) {
        setSubData(next)
      }
    })()

    return () => {
      controller.abort()
    }
  }, [
    apiBaseUrl,
    authToken,
    caseId,
    isStaff,
    readyData,
    scopeKey,
    serverRole,
    subRefresh,
    t.subPanelUnavailable,
  ])

  if (ws.status === 'loading') {
    return (
      <section
        aria-label="Case v4 workflow"
        className="rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface)] p-4 text-sm text-[var(--ls-ink-secondary)]"
      >
        {t.loading}
      </section>
    )
  }

  if (ws.status === 'empty') {
    return (
      <section
        aria-label="Case v4 workflow"
        className="rounded-lg border border-dashed border-[var(--ls-border-strong)] bg-[var(--ls-surface)] p-4 text-sm text-[var(--ls-ink-secondary)]"
      >
        {ws.errorMessage ?? t.noCase}
      </section>
    )
  }

  if (ws.status === 'forbidden' || ws.status === 'failed' || ws.status === 'stale') {
    return (
      <section
        role="alert"
        aria-label="Case v4 workflow error"
        className="rounded-lg border border-[var(--ls-state-danger-border)] bg-[var(--ls-state-danger-bg)] p-4 text-sm text-[var(--ls-state-danger-fg)]"
      >
        <div className="flex flex-wrap items-center justify-between gap-2">
          <p className="font-medium">
            {ws.status === 'forbidden'
              ? t.accessDenied
              : ws.status === 'stale'
                ? t.stale
                : t.loadError}
          </p>
          <button
            type="button"
            onClick={ws.reload}
            className="rounded border border-[var(--ls-state-danger-border)] bg-[var(--ls-surface)] px-2.5 py-1 text-xs font-medium text-[var(--ls-state-danger-fg)] hover:bg-[var(--ls-state-danger-bg)] focus:outline-none focus:ring-2 focus:ring-[var(--ls-brand)]"
          >
            {t.refresh}
          </button>
        </div>
        <p className="mt-1 text-xs">{ws.errorMessage}</p>
      </section>
    )
  }

  if (ws.status === 'unavailable') {
    return (
      <section
        role="status"
        aria-label="Case v4 workflow unavailable"
        className="rounded-lg border border-[var(--ls-state-warning-border)] bg-[var(--ls-state-warning-bg)] p-4 text-sm text-[var(--ls-state-warning-fg)]"
      >
        <p className="font-medium">{t.unavailableTitle}</p>
        <p className="mt-1 text-xs">
          {ws.errorMessage ?? t.subPanelUnavailable}
        </p>
      </section>
    )
  }

  const data = ws.data
  if (!data || !authToken) return null

  const activeSub = subData.scopeKey === scopeKey ? subData : EMPTY_SUB_DATA
  const visibleStatus = actionStatus?.scopeKey === scopeKey ? actionStatus : null
  const visibleLink = signedLink?.scopeKey === scopeKey ? signedLink : null
  const visibleOutcome = lastOutcome?.scopeKey === scopeKey ? lastOutcome.outcome : null
  const canSubmitConsultation =
    data.role === 'citizen' && Boolean(data.capabilities?.canSubmitConsultation)
  const canUploadProof = Boolean(data.proofPackage && data.capabilities?.canUploadProof)

  const handleRefreshAll = () => {
    ws.reload()
    setSubRefresh((n) => n + 1)
  }

  const handleRefreshSignedLink = async (evidenceId: string) => {
    setActionBusy(true)
    setActionStatus(null)
    const res = await refreshSignedProofLink({ evidenceId, authToken, apiBaseUrl })
    setActionBusy(false)
    if (!res.ok) {
      setActionStatus({ scopeKey, kind: 'error', text: res.message })
      return
    }
    setSignedLink({
      scopeKey,
      evidenceId: res.data.evidence_id,
      url: res.data.signed_url,
      expiresAt: res.data.expires_at,
    })
    setActionStatus({ scopeKey, kind: 'success', text: t.signedLinkReady })
  }

  const handleProofFileChange = async (event: React.ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0]
    event.target.value = ''
    if (!file || !data.proofPackage) return
    if (file.size > MAX_PROOF_UPLOAD_BYTES) {
      setActionStatus({
        scopeKey,
        kind: 'error',
        text: 'Selected file exceeds the 10 MB upload limit.',
      })
      return
    }
    setActionBusy(true)
    setActionStatus(null)
    const res = await uploadProofEvidenceFile({
      packageId: data.proofPackage.packageId,
      caseId: data.caseId,
      packageVersion: data.proofPackage.version,
      attemptNumber: data.proofPackage.attemptNumber ?? 1,
      cycleId: data.proofPackage.cycleId ?? data.consultation?.cycleId ?? null,
      file,
      idempotencyKey: makeClientIdempotencyKey(data.caseId, file),
      authToken,
      apiBaseUrl,
    })
    setActionBusy(false)
    if (!res.ok) {
      setActionStatus({ scopeKey, kind: 'error', text: res.message })
      return
    }
    setActionStatus({ scopeKey, kind: 'success', text: t.uploadSuccess })
    handleRefreshAll()
  }

  const handleConsultationSubmit = async (outcome: CitizenOutcomeOption) => {
    if (!data.consultation) return
    setActionBusy(true)
    setActionStatus(null)
    const res = await submitConsultationReply({
      cycleId: data.consultation.cycleId,
      caseId: data.caseId,
      epoch: data.epoch,
      outcome,
      authToken,
      apiBaseUrl,
    })
    setActionBusy(false)
    if (!res.ok) {
      setActionStatus({ scopeKey, kind: 'error', text: res.message })
      return
    }
    setLastOutcome({ scopeKey, outcome })
    setActionStatus({
      scopeKey,
      kind: 'success',
      text: res.data.reply.is_late ? t.replyLate : t.replySaved,
    })
    handleRefreshAll()
  }

  const handleReviewDecision = async (
    entry: ReviewQueueEntryApiDto,
    decision: ReviewDeskDecision,
    rationale: string,
  ) => {
    setActionBusy(true)
    setActionStatus(null)
    const res = await submitIndependentReviewDecision({
      packetId: entry.packet.packet_id,
      packetVersion: entry.packet.version,
      matchingDigest: entry.packet.digest,
      decision,
      rationale,
      authToken,
      apiBaseUrl,
    })
    setActionBusy(false)
    if (!res.ok) {
      setActionStatus({ scopeKey, kind: 'error', text: res.message })
      return
    }
    setActionStatus({ scopeKey, kind: 'success', text: t.reviewSaved })
    handleRefreshAll()
  }

  const handleWorkOrderDecision = async (decision: WorkOrderDecisionKind) => {
    if (!data.workOrder || !authToken || (data.role !== 'officer' && data.role !== 'admin')) {
      return
    }
    const trimmed = woRationale.trim()
    if (trimmed.length < 3) {
      setActionStatus({
        scopeKey,
        kind: 'error',
        text: 'Enter a brief rationale (at least 3 characters) before recording this decision.',
      })
      return
    }
    setActionBusy(true)
    setActionStatus(null)
    const res = await submitWorkOrderDecision({
      role: data.role,
      caseId: data.caseId,
      taskId: data.workOrder.taskId,
      expectedTaskRevision: data.workOrder.taskRevision,
      expectedEpoch: data.epoch,
      decision,
      rationale: trimmed,
      authToken,
      apiBaseUrl,
    })
    setActionBusy(false)
    if (!res.ok) {
      setActionStatus({ scopeKey, kind: 'error', text: res.message })
      return
    }
    setWoRationale('')
    setActionStatus({
      scopeKey,
      kind: 'success',
      text: `Work order updated to ${res.data.status} (r${res.data.taskRevision}). Thread: ${res.data.threadStatus} · ${res.data.checkpointCursor}.`,
    })
    handleRefreshAll()
  }

  const firstFinalizedEvidence = activeSub.proofItems.find(
    (item) => item.uploadState === 'FINALIZED',
  )

  return (
    <section
      aria-label="Case v4 workflow"
      className="space-y-4 rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface)] p-4 text-sm text-[var(--ls-heading)]"
    >
      <header className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--ls-border)] pb-3">
        <div>
          <h2 className="text-sm font-medium text-[var(--ls-heading)]">{data.trackingRef}</h2>
          <p className="font-mono text-[11px] tabular-nums text-[var(--ls-muted)]">
            e{data.epoch} · r{data.revision} · Role: {data.role}
          </p>
        </div>
        <div className="flex items-center gap-2">
          <span className="rounded border border-[var(--ls-border-strong)] bg-[var(--ls-surface-subtle)] px-2 py-0.5 text-xs font-medium text-[var(--ls-ink)]">
            {data.officialStatus}
          </span>
          <button
            type="button"
            disabled={actionBusy}
            onClick={handleRefreshAll}
            className="rounded border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-2.5 py-1 text-xs font-medium text-[var(--ls-ink-secondary)] hover:bg-[var(--ls-surface-subtle)] focus:outline-none focus:ring-2 focus:ring-[var(--ls-brand)] disabled:opacity-50"
          >
            {t.refresh}
          </button>
        </div>
      </header>

      <dl className="grid grid-cols-1 gap-2 text-xs sm:grid-cols-2">
        <div>
          <dt className="text-[var(--ls-muted)]">{t.owner}</dt>
          <dd>{data.ownerLabel ?? t.unassigned}</dd>
        </div>
        <div>
          <dt className="text-[var(--ls-muted)]">{t.sla}</dt>
          <dd className="font-mono tabular-nums">{data.slaDueIso ?? t.notSet}</dd>
        </div>
        <div className="sm:col-span-2">
          <dt className="text-[var(--ls-muted)]">{t.blocker}</dt>
          <dd className="text-[var(--ls-state-warning-fg)]">{data.blockerSummary ?? t.noBlocker}</dd>
        </div>
        <div className="sm:col-span-2">
          <dt className="text-[var(--ls-muted)]">{t.nextAction}</dt>
          <dd>{data.nextPermittedAction ?? t.awaitingServer}</dd>
        </div>
      </dl>

      {data.capabilities?.disabledReason ? (
        <p className="rounded border border-[var(--ls-state-warning-border)] bg-[var(--ls-state-warning-bg)] px-3 py-2 text-xs text-[var(--ls-state-warning-fg)]">
          {data.capabilities.disabledReason}
        </p>
      ) : null}

      {data.workOrder && isStaff ? (
        <div
          role="region"
          aria-label="Persisted work order"
          className="space-y-3 rounded border border-[var(--ls-border)] bg-[var(--ls-surface-subtle)] p-3 text-xs"
        >
          <div className="flex flex-wrap items-start justify-between gap-2">
            <div>
              <div className="font-mono text-[11px] font-medium text-[var(--ls-ink-secondary)]">
                {data.workOrder.taskId} · r{data.workOrder.taskRevision}
              </div>
              <div className="mt-0.5 text-xs font-medium text-[var(--ls-heading)]">
                {data.workOrder.title}
              </div>
            </div>
            <span className="rounded border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-2 py-0.5 font-mono text-[11px] text-[var(--ls-ink)]">
              {data.workOrder.status}
            </span>
          </div>
          <dl className="grid grid-cols-1 gap-2 sm:grid-cols-2">
            <div>
              <dt className="text-[var(--ls-muted)]">Reviewed</dt>
              <dd>{data.workOrder.officerReviewed ? 'Yes' : 'Pending officer review'}</dd>
            </div>
            <div>
              <dt className="text-[var(--ls-muted)]">Due</dt>
              <dd className="font-mono tabular-nums">{data.workOrder.dueIso ?? t.notSet}</dd>
            </div>
            <div>
              <dt className="text-[var(--ls-muted)]">Assigned officer</dt>
              <dd className="font-mono">
                {data.workOrder.owningOfficerId
                  ? `${data.workOrder.owningOfficerId.slice(0, 8)}…`
                  : 'Unassigned'}
              </dd>
            </div>
            <div>
              <dt className="text-[var(--ls-muted)]">External contractor</dt>
              <dd>{data.workOrder.responsiblePartyId ?? 'None (internal inspection)'}</dd>
            </div>
          </dl>
          {data.workOrder.blockerReasons.length > 0 ? (
            <p className="text-[var(--ls-state-warning-fg)]">
              Blockers: {data.workOrder.blockerReasons.join(', ')}
            </p>
          ) : null}
          {data.workOrder.deliveryOverrideNotice ? (
            <p className="text-[var(--ls-ink-secondary)]">{data.workOrder.deliveryOverrideNotice}</p>
          ) : null}
          {data.capabilities?.canManageWorkOrder ? (
            <div className="space-y-2 border-t border-[var(--ls-border)] pt-2">
              <label className="block">
                <span className="text-[var(--ls-ink-secondary)]">Decision rationale</span>
                <input
                  type="text"
                  value={woRationale}
                  onChange={(e) => setWoRationale(e.target.value)}
                  disabled={actionBusy}
                  placeholder="Enter approval, revision, or cancellation rationale"
                  className="mt-1 w-full rounded border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-2.5 py-1.5 text-xs text-[var(--ls-heading)] focus:border-[var(--ls-brand)] focus:outline-none focus:ring-1 focus:ring-[var(--ls-brand)]"
                />
              </label>
              <div className="flex flex-wrap gap-2">
                <button
                  type="button"
                  disabled={actionBusy || !data.workOrder.owningOfficerId}
                  onClick={() => void handleWorkOrderDecision('APPROVE')}
                  className="rounded bg-[var(--ls-brand)] px-3 py-1.5 text-xs font-medium text-[var(--ls-on-brand)] hover:bg-[var(--ls-brand-hover)] focus:outline-none focus:ring-2 focus:ring-[var(--ls-brand)] disabled:opacity-50"
                >
                  Approve work order
                </button>
                <button
                  type="button"
                  disabled={actionBusy}
                  onClick={() => void handleWorkOrderDecision('REQUEST_CHANGES')}
                  className="rounded border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-3 py-1.5 text-xs font-medium text-[var(--ls-ink)] hover:bg-[var(--ls-surface-subtle)] focus:outline-none focus:ring-2 focus:ring-[var(--ls-brand)] disabled:opacity-50"
                >
                  Request changes
                </button>
                <button
                  type="button"
                  disabled={actionBusy}
                  onClick={() => void handleWorkOrderDecision('CANCEL')}
                  className="rounded border border-[var(--ls-state-danger-border)] bg-[var(--ls-surface)] px-3 py-1.5 text-xs font-medium text-[var(--ls-state-danger-fg)] hover:bg-[var(--ls-state-danger-bg)] focus:outline-none focus:ring-2 focus:ring-red-400 disabled:opacity-50"
                >
                  Cancel task
                </button>
              </div>
              {!data.workOrder.owningOfficerId ? (
                <p className="text-[11px] text-[var(--ls-state-warning-fg)]">
                  Assign a responsible officer before approving this work order.
                </p>
              ) : null}
            </div>
          ) : null}
        </div>
      ) : null}

      {isStaff && authToken && (serverRole === 'officer' || serverRole === 'admin') ? (
        <V4CoordinationPanel
          caseId={data.caseId}
          role={serverRole}
          authToken={authToken}
          apiBaseUrl={apiBaseUrl}
          refreshToken={subRefresh}
          onMutated={handleRefreshAll}
        />
      ) : null}

      {visibleStatus ? (
        <p
          role={visibleStatus.kind === 'error' ? 'alert' : 'status'}
          className={`rounded border px-3 py-2 text-xs ${
            visibleStatus.kind === 'error'
              ? 'border-[var(--ls-state-danger-border)] bg-[var(--ls-state-danger-bg)] text-[var(--ls-state-danger-fg)]'
              : 'border-[var(--ls-border)] bg-[var(--ls-surface-subtle)] text-[var(--ls-ink)]'
          }`}
        >
          {visibleStatus.text}
        </p>
      ) : null}

      {visibleLink ? (
        <div className="flex flex-wrap items-center justify-between gap-2 rounded border border-[var(--ls-border)] bg-[var(--ls-surface-subtle)] px-3 py-2 text-xs">
          <span className="font-mono text-[var(--ls-ink-secondary)]">
            {visibleLink.evidenceId} · expires {visibleLink.expiresAt}
          </span>
          <a
            href={visibleLink.url}
            target="_blank"
            rel="noopener noreferrer"
            className="font-medium text-[var(--ls-brand)] underline hover:text-[var(--ls-brand-hover)]"
          >
            {t.openDerivative}
          </a>
        </div>
      ) : null}

      {data.consultation && data.role === 'citizen' ? (
        <CitizenConsultationCard
          trackingRef={data.trackingRef}
          cycleId={data.consultation.cycleId}
          evidenceVersion={data.consultation.evidenceVersion}
          locale={locale}
          officialSlaDueIso={data.consultation.officialSlaDueIso}
          acknowledgementDueIso={data.consultation.acknowledgementDueIso}
          committedCompletionIso={data.consultation.committedCompletionIso}
          citizenDueIso={data.consultation.citizenDueIso}
          currentOutcome={visibleOutcome}
          disabled={actionBusy || !canSubmitConsultation}
          onSubmitOutcome={
            canSubmitConsultation ? (outcome) => void handleConsultationSubmit(outcome) : undefined
          }
          onRefreshProofLink={
            firstFinalizedEvidence
              ? () => void handleRefreshSignedLink(firstFinalizedEvidence.evidenceId)
              : undefined
          }
        />
      ) : null}

      {data.proofPackage ? (
        <div className="space-y-2">
          <ProofPackageViewer
            packageId={data.proofPackage.packageId}
            version={data.proofPackage.version}
            caseId={data.caseId}
            consultationDueIso={data.proofPackage.consultationDueIso ?? null}
            items={activeSub.proofItems}
            onRefreshSignedLink={(evidenceId) => void handleRefreshSignedLink(evidenceId)}
            readOnly={actionBusy}
          />
          {activeSub.proofNote ? (
            <p className="text-xs text-[var(--ls-state-warning-fg)]">{activeSub.proofNote}</p>
          ) : null}
          {canUploadProof ? (
            <div className="flex flex-wrap items-center gap-2">
              <input
                ref={fileInputRef}
                type="file"
                accept="image/jpeg,image/png,image/webp,application/pdf"
                onChange={(e) => void handleProofFileChange(e)}
                className="sr-only"
                aria-label={t.uploadProof}
              />
              <button
                type="button"
                disabled={actionBusy}
                onClick={() => fileInputRef.current?.click()}
                className="rounded border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-3 py-1.5 text-xs font-medium text-[var(--ls-ink)] hover:bg-[var(--ls-surface-subtle)] focus:outline-none focus:ring-2 focus:ring-[var(--ls-brand)] disabled:opacity-50"
              >
                {actionBusy ? t.uploading : t.uploadProof}
              </button>
            </div>
          ) : null}
        </div>
      ) : null}

      {activeSub.notices.length > 0 || activeSub.noticeNote ? (
        <MilestoneNoticeWidget
          receipts={activeSub.notices}
          manualFallbackNote={activeSub.noticeNote}
        />
      ) : null}

      {isStaff && activeSub.coverage ? (
        <CoverageAndLocalFailurePanel
          cycleId={activeSub.coverage.snapshot.cycle_id}
          evidenceVersion={activeSub.coverage.snapshot.evidence_version}
          eligibleCount={activeSub.coverage.snapshot.eligible_cohort_count}
          respondedCount={activeSub.coverage.snapshot.responded_count}
          confirmedCount={activeSub.coverage.snapshot.confirmed_count}
          partialCount={activeSub.coverage.snapshot.partial_count}
          deniedCount={activeSub.coverage.snapshot.denied_count}
          unsureCount={activeSub.coverage.snapshot.unsure_count}
          timedOutCount={activeSub.coverage.snapshot.timed_out_count}
          unreachableCount={activeSub.coverage.snapshot.unreachable_count}
          unresolvedSegments={activeSub.coverage.snapshot.unresolved_segments}
          followupProposals={activeSub.coverage.localized_followup_proposals}
        />
      ) : null}

      {isStaff &&
        activeSub.reviewEntries.map((entry) => (
          <IndependentReviewDeskPanel
            key={entry.packet.packet_id}
            packetId={entry.packet.packet_id}
            packetVersion={entry.packet.version}
            packetDigest={entry.packet.digest}
            status={entry.status}
            blockers={entry.packet.blockers}
            priorFailedRepairs={entry.prior_failed_repairs}
            canSubmit={Boolean(data.capabilities?.canSubmitReview) && !actionBusy}
            onSubmitDecision={(decision, rationale) =>
              void handleReviewDecision(entry, decision, rationale)
            }
          />
        ))}

      {isStaff &&
        activeSub.watches.map(({ watch, candidates }) => (
          <RecurrenceWatchPanel
            key={watch.watch_id}
            watchId={watch.watch_id}
            assetOrSegmentId={watch.asset_or_segment_id}
            expiresAtIso={watch.expires_at}
            active={watch.active}
            candidates={candidates}
          />
        ))}
    </section>
  )
}
