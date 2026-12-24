import React, { useEffect, useState } from 'react'
import { EvidenceAttachmentSection } from '../../components/EvidenceAttachmentSection'
import { GrievanceCommunicationThread } from '../../components/GrievanceCommunicationThread'
import { ReceiptDownloadButton } from '../../components/ReceiptDownloadButton'
import { ResolutionFeedbackDisputePanel } from '../../components/ResolutionFeedbackDisputePanel'
import { StatusPill } from '../../components/StatusPill'
import { resolveCategoryLabel, resolveSubcategoryLabel } from '../../i18n/controlledCatalog'
import { translateCanonicalStatus } from '../../i18n/i18n'
import { useLocale } from '../../i18n/localeContextState'
import type {
  ConversationPageResponse,
  GrievanceAttachmentItem,
  GrievanceDetail,
  ResolutionFeedbackOverviewResponse,
  WardQueueStatus,
} from '../../types/citizen'
import { getCitizenGrievanceQueueStatus } from '../../services/loksunoApi'
import { CitizenActivityTimeline } from '../activity-timeline'
import {
  ResolutionVerificationCard,
  verifyResolutionWithAi,
  type ResolutionVerificationResult,
} from '../ai-case'
import { CitizenCorrectionSection } from './CitizenCorrectionSection'

interface GrievanceDetailScreenProps {
  detail: GrievanceDetail | null
  isLoading: boolean
  errorMessage: string | null
  justSubmitted: boolean
  showCommunication?: boolean
  initialCommunicationPage?: ConversationPageResponse | null
  showResolutionFeedback?: boolean
  initialResolutionOverview?: ResolutionFeedbackOverviewResponse | null
  onBack: () => void
  onRetry: () => void
}

export const GrievanceDetailScreen: React.FC<GrievanceDetailScreenProps> = ({
  detail,
  isLoading,
  errorMessage,
  justSubmitted,
  showCommunication = false,
  initialCommunicationPage = null,
  showResolutionFeedback = false,
  initialResolutionOverview = null,
  onBack,
  onRetry,
}) => {
  const { t, tDynamic, nativeLanguage, formatDate, formatDateTime } = useLocale()
  const [receiptErrorState, setReceiptErrorState] = useState<{
    trackingRef: string
    message: string
  } | null>(null)
  const [aiVerificationState, setAiVerificationState] = useState<{
    trackingRef: string
    result: ResolutionVerificationResult | null
    error: string | null
  } | null>(null)
  const [aiVerifying, setAiVerifying] = useState(false)
  const [resolutionOverviewOverride, setResolutionOverviewOverride] = useState<{
    trackingRef: string
    overview: ResolutionFeedbackOverviewResponse
  } | null>(null)
  const [attachmentOverrides, setAttachmentOverrides] = useState<{
    grievanceId: string
    items: GrievanceAttachmentItem[]
  } | null>(null)
  const [wardQueueState, setWardQueueState] = useState<{
    trackingRef: string
    status: WardQueueStatus
  } | null>(null)

  useEffect(() => {
    if (!detail?.tracking_ref) return
    let active = true
    const ref = detail.tracking_ref
    getCitizenGrievanceQueueStatus(ref)
      .then((res) => {
        if (active && res && typeof res.expected_visit_window === 'string') {
          setWardQueueState({ trackingRef: ref, status: res })
        }
      })
      .catch(() => {
        // Non-blocking transparency card: ignore errors when offline or mocked
      })
    return () => {
      active = false
    }
  }, [detail?.tracking_ref])

  const wardQueue =
    detail && wardQueueState && wardQueueState.trackingRef === detail.tracking_ref
      ? wardQueueState.status
      : null

  const currentAttachments =
    detail && attachmentOverrides && attachmentOverrides.grievanceId === detail.id
      ? attachmentOverrides.items
      : (detail?.attachments ?? [])

  const activeResolutionOverview =
    detail && resolutionOverviewOverride && resolutionOverviewOverride.trackingRef === detail.tracking_ref
      ? resolutionOverviewOverride.overview
      : initialResolutionOverview

  const aiVerification =
    detail && aiVerificationState && aiVerificationState.trackingRef === detail.tracking_ref
      ? aiVerificationState.result
      : null
  const aiVerifyError =
    detail && aiVerificationState && aiVerificationState.trackingRef === detail.tracking_ref
      ? aiVerificationState.error
      : null

  const receiptError =
    receiptErrorState && detail && receiptErrorState.trackingRef === detail.tracking_ref
      ? receiptErrorState.message
      : null

  const handleReceiptError = (trackingRef: string, message: string | null) => {
    setReceiptErrorState(message ? { trackingRef, message } : null)
  }

  if (isLoading) {
    return (
      <div
        role="status"
        aria-live="polite"
        className="rounded-xl border border-slate-200 bg-white p-8 text-sm text-slate-600 shadow-xs"
      >
        {t('grievanceDetail.loading')}
      </div>
    )
  }

  if (errorMessage || !detail) {
    return (
      <div className="space-y-4 rounded-xl border border-slate-200 bg-white p-6 shadow-xs">
        <p role="alert" className="text-sm text-red-900">
          {errorMessage || t('grievanceDetail.notLoaded')}
        </p>
        <div className="flex gap-3">
          <button
            type="button"
            onClick={onBack}
            className="rounded-md border border-slate-300 bg-white px-3.5 py-2 text-xs font-medium text-slate-800"
          >
            {t('grievanceDetail.backToList')}
          </button>
          <button
            type="button"
            onClick={onRetry}
            className="rounded-md bg-[var(--ls-brand-800)] px-3.5 py-2 text-xs font-medium text-white"
          >
            {t('common.retry')}
          </button>
        </div>
      </div>
    )
  }

  const localizedStatus = translateCanonicalStatus(
    tDynamic,
    detail.canonical_status,
    detail.status_label,
  )
  const categoryDisplay = resolveCategoryLabel(
    detail.category_id,
    detail.category_name,
    nativeLanguage,
  )
  const subcategoryDisplay = resolveSubcategoryLabel(
    detail.category_id,
    detail.subcategory,
    nativeLanguage,
  )

  const renderSubmittedBanner = (refCode: string) => {
    const template = t('grievanceDetail.submittedBanner', { ref: '__REF__' })
    const [before, after = ''] = template.split('__REF__')
    return (
      <>
        {before}
        <span translate="no" className="notranslate font-mono font-semibold">
          {refCode}
        </span>
        {after}
      </>
    )
  }

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <button
          type="button"
          onClick={onBack}
          className="rounded-md border border-[var(--ls-border)] bg-white px-3.5 py-1.5 text-sm font-semibold text-[var(--ls-brand-800)] hover:bg-[var(--ls-brand-50)]"
        >
          {t('grievanceDetail.backToListWithArrow')}
        </button>
        {!justSubmitted ? (
          <ReceiptDownloadButton
            trackingRef={detail.tracking_ref}
            variant="toolbar"
            onError={(msg) => handleReceiptError(detail.tracking_ref, msg)}
          />
        ) : null}
      </div>

      {justSubmitted ? (
        <div
          role="status"
          className="flex flex-wrap items-center justify-between gap-3 rounded-md border border-emerald-300 bg-[#E6F4EA] px-4 py-3 text-sm text-[#166534]"
        >
          <p>{renderSubmittedBanner(detail.tracking_ref)}</p>
          <ReceiptDownloadButton
            trackingRef={detail.tracking_ref}
            variant="banner"
            onError={(msg) => handleReceiptError(detail.tracking_ref, msg)}
          />
        </div>
      ) : null}

      {receiptError ? (
        <p
          role="alert"
          className="rounded-md border border-red-300 bg-[#FDECEC] px-4 py-2.5 text-sm text-red-900"
        >
          {receiptError}
        </p>
      ) : null}

      <section className="rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface)] p-6">
        <div className="flex flex-wrap items-start justify-between gap-4 border-b border-[var(--ls-border)] pb-4">
          <div>
            <div className="flex flex-wrap items-center gap-2">
              <span
                translate="no"
                className="notranslate rounded border border-[var(--ls-border)] bg-[var(--ls-surface-paper)] px-2.5 py-0.5 font-mono text-xs font-semibold text-[var(--ls-ink)]"
              >
                {detail.tracking_ref}
              </span>
              <StatusPill canonicalStatus={detail.canonical_status} label={localizedStatus} />
            </div>
            <h1
              translate="no"
              className="notranslate ls-serif mt-2 text-2xl font-bold text-[var(--ls-ink)]"
            >
              {detail.title}
            </h1>
          </div>
        </div>

        {wardQueue ? (
          <div className="mt-4 rounded-lg border border-blue-200 bg-blue-50/70 p-4">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h2 className="text-sm font-semibold text-slate-900">{t('wardQueue.title')}</h2>
              <span translate="no" className="notranslate text-xs font-medium text-blue-900">
                {wardQueue.jurisdiction_name || wardQueue.department_name}
              </span>
            </div>
            <div className="mt-3 grid grid-cols-1 gap-3 text-xs sm:grid-cols-3">
              <div>
                <span className="block text-[var(--ls-muted)]">{t('wardQueue.position')}</span>
                <span translate="no" className="notranslate text-base font-bold text-slate-900">
                  {wardQueue.queue_position != null
                    ? `#${wardQueue.queue_position} / ${wardQueue.total_active_in_ward}`
                    : '—'}
                </span>
              </div>
              <div>
                <span className="block text-[var(--ls-muted)]">{t('wardQueue.expectedWindow')}</span>
                <span translate="no" className="notranslate font-semibold text-slate-900">
                  {wardQueue.expected_visit_window}
                </span>
              </div>
              <div>
                <span className="block text-[var(--ls-muted)]">{t('wardQueue.urgentAhead')}</span>
                <span translate="no" className="notranslate font-semibold text-slate-900">
                  {wardQueue.higher_urgency_ahead}
                </span>
              </div>
            </div>
            <p translate="no" className="notranslate mt-2 text-xs text-slate-700">
              {wardQueue.transparency_note}
            </p>
          </div>
        ) : null}

        <dl className="mt-5 grid grid-cols-1 gap-4 border-b border-[var(--ls-border)] pb-5 text-sm sm:grid-cols-2 lg:grid-cols-3">
          <div>
            <dt className="text-xs font-semibold text-[var(--ls-muted)]">{t('grievanceDetail.categorySubcategory')}</dt>
            <dd translate="no" className="notranslate mt-0.5 font-medium text-[var(--ls-ink)]">
              {categoryDisplay} — {subcategoryDisplay}
            </dd>
          </div>
          <div>
            <dt className="text-xs font-semibold text-[var(--ls-muted)]">
              {t('grievanceDetail.responsibleDepartment')}
            </dt>
            <dd translate="no" className="notranslate mt-0.5 font-medium text-[var(--ls-ink)]">
              {detail.department_name}
            </dd>
          </div>
          <div>
            <dt className="text-xs font-semibold text-[var(--ls-muted)]">{t('grievanceDetail.talukaLocality')}</dt>
            <dd translate="no" className="notranslate mt-0.5 font-medium text-[var(--ls-ink)]">
              {[detail.taluka_name, detail.locality].filter(Boolean).join(', ')}
            </dd>
          </div>
          <div>
            <dt className="text-xs font-semibold text-[var(--ls-muted)]">{t('grievanceDetail.submittedAt')}</dt>
            <dd className="mt-0.5 font-mono text-xs text-[var(--ls-ink)]">
              {formatDateTime(detail.created_at)}
            </dd>
          </div>
          <div>
            <dt className="text-xs font-semibold text-[var(--ls-muted)]">{t('grievanceDetail.currentStatus')}</dt>
            <dd className="mt-0.5 font-medium text-[var(--ls-ink)]">{localizedStatus}</dd>
          </div>
          <div>
            <dt className="text-xs font-semibold text-[var(--ls-muted)]">{t('grievanceDetail.targetSla')}</dt>
            <dd className="mt-0.5 text-[var(--ls-ink)]">
              {t('newGrievance.workingDays', { days: detail.sla_days })}
              {detail.sla_due_at
                ? ` · ${t('grievanceDetail.dueOn', { date: formatDate(detail.sla_due_at) })}`
                : ''}
            </dd>
          </div>
          {detail.incident_date ? (
            <div>
              <dt className="text-xs font-semibold text-[var(--ls-muted)]">
                {t('grievanceDetail.incidentDate')}
              </dt>
              <dd translate="no" className="notranslate mt-0.5 font-mono text-xs text-[var(--ls-ink)]">
                {detail.incident_date}
              </dd>
            </div>
          ) : null}
          {detail.incident_duration ? (
            <div>
              <dt className="text-xs font-semibold text-[var(--ls-muted)]">
                {t('grievanceDetail.incidentDuration')}
              </dt>
              <dd className="mt-0.5 font-medium text-[var(--ls-ink)]">
                {t(`newGrievance.durationOptions.${detail.incident_duration}` as Parameters<typeof t>[0])}
              </dd>
            </div>
          ) : null}
          {detail.reference_number ? (
            <div>
              <dt className="text-xs font-semibold text-[var(--ls-muted)]">
                {t('grievanceDetail.referenceNumber')}
              </dt>
              <dd translate="no" className="notranslate mt-0.5 font-mono text-xs text-[var(--ls-ink)]">
                {detail.reference_number}
              </dd>
            </div>
          ) : null}
        </dl>

        {detail.desired_outcome ? (
          <div className="mt-4 rounded-md border border-[var(--ls-border)] bg-[var(--ls-surface-paper)]/70 p-3.5">
            <h2 className="text-xs font-semibold text-[var(--ls-muted)]">
              {t('grievanceDetail.desiredOutcome')}
            </h2>
            <p
              translate="no"
              data-private-content="true"
              className="notranslate mt-1 whitespace-pre-wrap text-sm text-[var(--ls-ink)]"
            >
              {detail.desired_outcome}
            </p>
          </div>
        ) : null}

        <div className="mt-5">
          <h2 className="ls-serif text-sm font-bold text-[var(--ls-ink)]">
            {t('grievanceDetail.descriptionHeading')}
          </h2>
          <p
            translate="no"
            data-private-content="true"
            className="notranslate mt-1.5 whitespace-pre-wrap text-sm leading-relaxed text-[var(--ls-ink)]"
          >
            {detail.description}
          </p>
        </div>
      </section>

      <EvidenceAttachmentSection
        mode="detail"
        grievanceId={detail.id}
        attachments={currentAttachments}
        onAttachmentsChanged={(items) =>
          setAttachmentOverrides({ grievanceId: detail.id, items })
        }
      />

      <CitizenActivityTimeline
        trackingRef={detail.tracking_ref}
        fallbackHistory={detail.status_history}
      />

      {showCommunication ? (
        <GrievanceCommunicationThread
          key={detail.tracking_ref}
          grievanceRefOrId={detail.tracking_ref}
          departmentName={detail.department_name}
          initialPage={initialCommunicationPage}
        />
      ) : null}

      {showResolutionFeedback ? (
        <div className="space-y-4">
          <ResolutionFeedbackDisputePanel
            key={detail.tracking_ref}
            grievanceRefOrId={detail.tracking_ref}
            initialOverview={initialResolutionOverview}
            onOverviewChange={(next) => {
              if (next) {
                setResolutionOverviewOverride({
                  trackingRef: detail.tracking_ref,
                  overview: next,
                })
              }
            }}
          />
          {(() => {
            const triggerVerify = () => {
              const history = detail.status_history ?? []
              const resolvedEntry = history
                .slice()
                .reverse()
                .find(
                  (h) =>
                    h.to_status === 'RESOLVED' || h.to_status === 'RESOLUTION_PENDING_REVIEW',
                )
              const closedEntry = history
                .slice()
                .reverse()
                .find((h) => h.to_status === 'CLOSED')
              const resolutionEntry = resolvedEntry ?? closedEntry
              const resolutionTimestamp = resolutionEntry
                ? Date.parse(resolutionEntry.created_at)
                : Number.NaN
              const closureTimestamp = closedEntry ? Date.parse(closedEntry.created_at) : Number.NaN
              const hasPostResolutionAttachment =
                Number.isFinite(resolutionTimestamp) &&
                currentAttachments.some((att) => {
                  if (att.visibility === 'OWNER_ONLY') return false
                  const createdMs = Date.parse(att.created_at)
                  if (!Number.isFinite(createdMs) || createdMs < resolutionTimestamp) {
                    return false
                  }
                  if (
                    resolvedEntry &&
                    Number.isFinite(closureTimestamp) &&
                    createdMs > closureTimestamp
                  ) {
                    return false
                  }
                  return true
                })

              // Require an explicit resolution/closure status note (do not pull assignment/triage notes)
              const authoritativeOfficerNote =
                history
                  .slice()
                  .reverse()
                  .find(
                    (h) =>
                      (h.actor_kind === 'officer' || h.actor_kind === 'supervisor') &&
                      (h.to_status === 'RESOLVED' ||
                        h.to_status === 'RESOLUTION_PENDING_REVIEW' ||
                        h.to_status === 'CLOSED') &&
                      Boolean(h.safe_note?.trim()),
                  )?.safe_note?.trim() ?? ''

              const trackingRef = detail.tracking_ref
              setAiVerifying(true)
              setAiVerificationState({ trackingRef, result: null, error: null })
              void verifyResolutionWithAi({
                grievance_id: detail.id,
                original_title: detail.title,
                original_description: detail.description,
                officer_resolution_notes: authoritativeOfficerNote,
                resolution_evidence_attached: hasPostResolutionAttachment,
                citizen_feedback_note:
                  activeResolutionOverview?.feedback?.feedback_comment ?? undefined,
              })
                .then((result) => {
                  setAiVerificationState({ trackingRef, result, error: null })
                })
                .catch((err: unknown) => {
                  setAiVerificationState({
                    trackingRef,
                    result: null,
                    error:
                      err instanceof Error && err.message.trim()
                        ? err.message
                        : 'Resolution comparison check failed. Please retry.',
                  })
                })
                .finally(() => setAiVerifying(false))
            }

            return (
              <div className="rounded-lg border border-slate-200 bg-white p-4 space-y-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <span className="text-xs font-semibold text-slate-800">
                    Resolution Comparison Checklist (B08)
                  </span>
                  <button
                    type="button"
                    disabled={aiVerifying}
                    onClick={triggerVerify}
                    className="rounded-md bg-[var(--ls-brand-800)] px-3 py-1.5 text-xs font-semibold text-white disabled:opacity-50"
                  >
                    {aiVerifying ? 'Checking...' : 'Compare Resolution Checklist'}
                  </button>
                </div>
                {aiVerifyError ? (
                  <div
                    role="alert"
                    className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-red-200 bg-red-50 px-3 py-2 text-xs text-red-900"
                  >
                    <span>{aiVerifyError}</span>
                    <button
                      type="button"
                      onClick={triggerVerify}
                      className="rounded border border-red-300 bg-white px-2.5 py-1 text-[11px] font-medium text-red-900 hover:bg-red-100"
                    >
                      Retry Verification
                    </button>
                  </div>
                ) : null}
                <ResolutionVerificationCard verification={aiVerification} />
              </div>
            )
          })()}
        </div>
      ) : null}

      {!justSubmitted ? (
        <CitizenCorrectionSection
          trackingRef={detail.tracking_ref}
          canonicalStatus={detail.canonical_status}
        />
      ) : null}
    </div>
  )
}
