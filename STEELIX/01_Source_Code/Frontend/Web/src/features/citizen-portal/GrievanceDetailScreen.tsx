import React, { useEffect, useState } from 'react'
import { EvidenceAttachmentSection } from '../../components/EvidenceAttachmentSection'
import { GrievanceCommunicationThread } from '../../components/GrievanceCommunicationThread'
import { LifecycleEvidenceGallery } from '../../components/LifecycleEvidenceGallery'
import { ReceiptDownloadButton } from '../../components/ReceiptDownloadButton'
import { ResolutionFeedbackDisputePanel } from '../../components/ResolutionFeedbackDisputePanel'
import { StatusPill } from '../../components/StatusPill'
import { resolveCategoryLabel, resolveSubcategoryLabel } from '../../i18n/controlledCatalog'
import { translateCanonicalStatus } from '../../i18n/i18n'
import { useLocale } from '../../i18n/localeContextState'
import {
  fetchCitizenResolutionEvidence,
  requestCitizenLifecycleSignedUrl,
} from '../../services/loksunoApi'
import type {
  CitizenResolutionViewResponse,
  ConversationPageResponse,
  GrievanceAttachmentItem,
  GrievanceDetail,
  ResolutionFeedbackOverviewResponse,
} from '../../types/citizen'
import { CitizenActivityTimeline } from '../activity-timeline'
import {
  ResolutionVerificationCard,
  verifyResolutionWithAi,
  type ResolutionVerificationResult,
} from '../ai-case'
import { CitizenCorrectionSection } from './CitizenCorrectionSection'
import { LiveWardQueueCard } from './LiveWardQueueCard'
import { CitizenVoiceActionCard } from '../voice/VoicePortalWidgets'
import { CivicRightsPanel } from '../ai-support/CivicRightsPanel'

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
  onBackHome?: () => void
  onAskSahayak?: (trackingRef: string) => void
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
  onBackHome,
  onAskSahayak,
  onRetry,
}) => {
  const { t, tDynamic, nativeLanguage, formatDate, formatDateTime } = useLocale()
  const [copiedRef, setCopiedRef] = useState(false)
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
  const [resolutionView, setResolutionView] = useState<CitizenResolutionViewResponse | null>(null)

  const currentDetailRef = detail?.tracking_ref
  const currentDetailStatus = detail?.canonical_status
  useEffect(() => {
    if (!currentDetailRef || !showResolutionFeedback) {
      return
    }
    const shouldFetch =
      currentDetailStatus === 'RESOLVED' ||
      currentDetailStatus === 'CLOSED' ||
      currentDetailStatus === 'REOPENED'
    if (!shouldFetch) {
      return
    }
    let cancelled = false
    void fetchCitizenResolutionEvidence(currentDetailRef)
      .then((res) => {
        if (!cancelled) setResolutionView(res)
      })
      .catch(() => {
        if (!cancelled) setResolutionView(null)
      })
    return () => {
      cancelled = true
    }
  }, [currentDetailRef, currentDetailStatus, showResolutionFeedback])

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
        className="rounded-xl border border-[var(--ls-border)] bg-[var(--ls-surface)] p-8 text-sm text-[var(--ls-ink-secondary)] shadow-xs"
      >
        {t('grievanceDetail.loading')}
      </div>
    )
  }

  if (errorMessage || !detail) {
    return (
      <div className="space-y-4 rounded-xl border border-[var(--ls-border)] bg-[var(--ls-surface)] p-6 shadow-xs">
        <p role="alert" className="text-sm text-[var(--ls-state-danger-fg)]">
          {errorMessage || t('grievanceDetail.notLoaded')}
        </p>
        <div className="flex gap-3">
          <button
            type="button"
            onClick={onBack}
            className="rounded-md border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-3.5 py-2 text-xs font-medium text-[var(--ls-ink)]"
          >
            {t('grievanceDetail.backToList')}
          </button>
          <button
            type="button"
            onClick={onRetry}
            className="rounded-md bg-[var(--ls-brand)] px-3.5 py-2 text-xs font-medium text-[var(--ls-on-brand)]"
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

  const handleCopyRef = async (trackingRef: string) => {
    try {
      if (typeof navigator !== 'undefined' && navigator.clipboard?.writeText) {
        await navigator.clipboard.writeText(trackingRef)
      }
      setCopiedRef(true)
      window.setTimeout(() => setCopiedRef(false), 2000)
    } catch {
      // Clipboard unavailable in restricted browser context
    }
  }

  const isResolutionPriority =
    detail.canonical_status === 'RESOLVED' || detail.canonical_status === 'CLOSED'
  const needsCitizenAction =
    detail.canonical_status === 'RESOLVED' || detail.canonical_status === 'NEEDS_CLARIFICATION'

  const latestVisibleAttempt =
    resolutionView && resolutionView.tracking_ref === detail.tracking_ref
      ? (resolutionView.attempts[0] ?? null)
      : null
  const priorVisibleAttempts =
    resolutionView && resolutionView.tracking_ref === detail.tracking_ref
      ? resolutionView.attempts.slice(1)
      : []

  const canCompareResolution =
    Boolean(latestVisibleAttempt) ||
    detail.canonical_status === 'RESOLVED' ||
    detail.canonical_status === 'CLOSED' ||
    detail.canonical_status === 'REOPENED'

  const resolutionSection = showResolutionFeedback ? (
    <div className="space-y-4">
      {latestVisibleAttempt ? (
        <section className="space-y-3 rounded-xl border border-[var(--ls-border)] bg-[var(--ls-surface)] p-5">
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--ls-divider)] pb-3">
            <div className="flex flex-wrap items-center gap-2">
              <h2 className="text-sm font-semibold text-[var(--ls-ink)]">
                {t('resolutionFeedback.officialResolutionHeading')}
              </h2>
              <span className="rounded bg-[var(--ls-brand-100)] px-2 py-0.5 text-xs font-semibold text-[var(--ls-brand-900)]">
                {t('resolutionFeedback.attemptLabel', {
                  number: latestVisibleAttempt.attempt_number,
                })}
              </span>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <StatusPill canonicalStatus={detail.canonical_status} label={localizedStatus} />
              <span className="font-mono text-xs text-[var(--ls-muted)]">
                {t('resolutionFeedback.submittedResolutionDate', {
                  date: formatDateTime(
                    latestVisibleAttempt.finalized_at || latestVisibleAttempt.created_at,
                  ),
                })}
              </span>
            </div>
          </div>

          {latestVisibleAttempt.resolution_note ? (
            <p
              translate="no"
              className="notranslate whitespace-pre-wrap text-sm text-[var(--ls-ink)]"
            >
              {latestVisibleAttempt.resolution_note}
            </p>
          ) : null}

          <LifecycleEvidenceGallery
            title={t('resolutionFeedback.resolutionEvidenceHeading')}
            items={latestVisibleAttempt.evidence}
            emptyText={t('resolutionFeedback.noResolutionEvidence')}
            onRequestSignedUrl={(evId) => requestCitizenLifecycleSignedUrl(detail.tracking_ref, evId)}
          />

          <p className="text-[11px] text-[var(--ls-muted)]">
            {t('resolutionFeedback.physicalVerifyNotice')}
          </p>

          {priorVisibleAttempts.length > 0 ? (
            <details className="rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface-paper)] p-3 text-xs">
              <summary className="cursor-pointer font-semibold text-[var(--ls-ink)]">
                {t('resolutionFeedback.attemptLabel', {
                  number: priorVisibleAttempts[0].attempt_number,
                })}
                {priorVisibleAttempts.length > 1
                  ? ` (+${priorVisibleAttempts.length - 1})`
                  : ''}
              </summary>
              <div className="mt-2 space-y-2.5">
                {priorVisibleAttempts.map((att) => (
                  <div key={att.id} className="space-y-1.5 rounded bg-[var(--ls-surface)] p-2.5">
                    <div className="flex justify-between gap-2 text-[11px] text-[var(--ls-muted)]">
                      <span className="font-semibold text-[var(--ls-ink)]">
                        {t('resolutionFeedback.attemptLabel', { number: att.attempt_number })}
                      </span>
                      <span>{formatDateTime(att.finalized_at || att.created_at)}</span>
                    </div>
                    {att.resolution_note ? (
                      <p translate="no" className="notranslate text-[var(--ls-ink)]">
                        {att.resolution_note}
                      </p>
                    ) : null}
                    <LifecycleEvidenceGallery
                      items={att.evidence}
                      onRequestSignedUrl={(evId) =>
                        requestCitizenLifecycleSignedUrl(detail.tracking_ref, evId)
                      }
                    />
                  </div>
                ))}
              </div>
            </details>
          ) : null}
        </section>
      ) : null}

      <ResolutionFeedbackDisputePanel
        key={detail.tracking_ref}
        grievanceRefOrId={detail.tracking_ref}
        initialOverview={initialResolutionOverview}
        initialStagedDisputeEvidence={
          resolutionView && resolutionView.tracking_ref === detail.tracking_ref
            ? resolutionView.staged_dispute_evidence
            : []
        }
        targetResolutionAttemptId={latestVisibleAttempt?.id ?? null}
        onOverviewChange={(next) => {
          if (next) {
            setResolutionOverviewOverride({
              trackingRef: detail.tracking_ref,
              overview: next,
            })
          }
        }}
      />
      {canCompareResolution
        ? (() => {
            const triggerVerify = () => {
              // Strictly use finalized resolution-attempt-linked evidence from the
              // authoritative resolution view (never infer proof from raw attachment timestamps
              // or citizen supplementary uploads).
              const attemptEvidence = (latestVisibleAttempt?.evidence ?? []).filter(
                (ev) =>
                  ev.evidence_purpose === 'RESOLUTION_EVIDENCE' &&
                  ev.upload_state === 'FINALIZED',
              )
              const hasVerifiedResolutionEvidence = attemptEvidence.length > 0
              const authoritativeOfficerNote = latestVisibleAttempt?.resolution_note?.trim() ?? ''

              const trackingRef = detail.tracking_ref
              setAiVerifying(true)
              setAiVerificationState({ trackingRef, result: null, error: null })
              void verifyResolutionWithAi({
                grievance_id: detail.id,
                original_title: detail.title,
                original_description: detail.description,
                officer_resolution_notes: authoritativeOfficerNote,
                resolution_evidence_attached: hasVerifiedResolutionEvidence,
                completion_evidence_ids: attemptEvidence.map((ev) => ev.id),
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
              <div className="space-y-3 rounded-xl border border-[var(--ls-border)] bg-[var(--ls-surface)] p-4">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <span className="text-xs font-semibold text-[var(--ls-ink)]">
                    {t('citizenPortalExtra.resolutionChecklist')}
                  </span>
                  <button
                    type="button"
                    disabled={aiVerifying}
                    onClick={triggerVerify}
                    className="rounded-lg bg-[var(--ls-brand)] px-3 py-1.5 text-xs font-semibold text-[var(--ls-on-brand)] hover:bg-[#1C4556] disabled:opacity-50"
                  >
                    {aiVerifying ? 'Checking...' : 'Compare Resolution Checklist'}
                  </button>
                </div>
                {aiVerifyError ? (
                  <div
                    role="alert"
                    className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-[var(--ls-state-danger-border)] bg-[var(--ls-state-danger-bg)] px-3 py-2 text-xs text-[var(--ls-state-danger-fg)]"
                  >
                    <span>{aiVerifyError}</span>
                    <button
                      type="button"
                      onClick={triggerVerify}
                      className="rounded border border-[var(--ls-state-danger-border)] bg-[var(--ls-surface)] px-2.5 py-1 text-[11px] font-medium text-[var(--ls-state-danger-fg)] hover:bg-[var(--ls-state-danger-bg)]"
                    >
                      {t('citizenPortalExtra.retryVerification')}
                    </button>
                  </div>
                ) : null}
                <ResolutionVerificationCard verification={aiVerification} />
              </div>
            )
          })()
        : null}
    </div>
  ) : null

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <button
          type="button"
          onClick={onBack}
          className="rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface)] px-3.5 py-1.5 text-sm font-medium text-[var(--ls-ink)] hover:bg-[var(--ls-surface-paper)]"
        >
          {t('grievanceDetail.backToListWithArrow')}
        </button>

        <div className="flex flex-wrap items-center gap-2">
          {onAskSahayak ? (
            <button
              type="button"
              onClick={() => onAskSahayak(detail.tracking_ref)}
              className="rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface)] px-3.5 py-1.5 text-xs font-medium text-[var(--ls-brand)] hover:bg-[var(--ls-surface-paper)]"
            >
              {t('grievanceDetail.askSahayak')}
            </button>
          ) : null}
          {!justSubmitted ? (
            <ReceiptDownloadButton
              trackingRef={detail.tracking_ref}
              variant="toolbar"
              onError={(msg) => handleReceiptError(detail.tracking_ref, msg)}
            />
          ) : null}
        </div>
      </div>

      {justSubmitted ? (
        <section
          role="status"
          className="rounded-xl border border-[var(--ls-state-success-border)] bg-[#F3FAF6] p-6"
        >
          <div className="flex flex-wrap items-start justify-between gap-4">
            <div className="space-y-2">
              <div className="inline-flex items-center gap-2 text-[var(--ls-state-success-fg)]">
                <span className="inline-flex h-6 w-6 items-center justify-center rounded-full bg-[var(--ls-state-success-icon)] text-xs font-bold text-white">
                  ✓
                </span>
                <h2 className="ls-serif text-lg font-bold text-[var(--ls-ink)]">
                  {t('grievanceDetail.registeredHeading')}
                </h2>
              </div>
              <p className="text-sm text-[var(--ls-ink)]">
                {renderSubmittedBanner(detail.tracking_ref)}
              </p>
            </div>

            <div className="flex flex-wrap items-center gap-2">
              <button
                type="button"
                onClick={() => void handleCopyRef(detail.tracking_ref)}
                className="rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface)] px-3 py-1.5 text-xs font-medium text-[var(--ls-ink)] hover:bg-[var(--ls-surface-paper)]"
              >
                {copiedRef
                  ? t('grievanceDetail.copiedReference')
                  : t('grievanceDetail.copyReference')}
              </button>
              <ReceiptDownloadButton
                trackingRef={detail.tracking_ref}
                variant="banner"
                onError={(msg) => handleReceiptError(detail.tracking_ref, msg)}
              />
              {onBackHome ? (
                <button
                  type="button"
                  onClick={onBackHome}
                  className="rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface)] px-3 py-1.5 text-xs font-medium text-[var(--ls-ink)] hover:bg-[var(--ls-surface-paper)]"
                >
                  {t('grievanceDetail.backToHome')}
                </button>
              ) : null}
            </div>
          </div>
        </section>
      ) : null}

      {receiptError ? (
        <p
          role="alert"
          className="rounded-lg border border-[var(--ls-state-danger-border)] bg-[var(--ls-state-danger-bg)] px-4 py-2.5 text-sm text-[var(--ls-state-danger-fg)]"
        >
          {receiptError}
        </p>
      ) : null}

      <header id="case-overview" className="border-b border-[var(--ls-divider)] pb-5">
        <div className="flex flex-wrap items-center gap-2.5">
          <span
            translate="no"
            className="notranslate rounded border border-[var(--ls-border)] bg-[var(--ls-surface)] px-2.5 py-0.5 font-mono text-xs font-semibold text-[var(--ls-ink)]"
          >
            {detail.tracking_ref}
          </span>
          <StatusPill canonicalStatus={detail.canonical_status} label={localizedStatus} />
          <span translate="no" className="notranslate text-xs text-[var(--ls-muted)]">
            {detail.department_name} · {detail.taluka_name}
          </span>
        </div>

        <h1
          translate="no"
          className="notranslate ls-serif mt-2.5 text-2xl font-bold tracking-tight text-[var(--ls-ink)] sm:text-[30px]"
        >
          {detail.title}
        </h1>

        <p className="mt-1.5 text-xs text-[var(--ls-muted)]">
          {t('grievanceDetail.submittedAt')}: {formatDateTime(detail.created_at)} ·{' '}
          {t('grievanceDetail.targetSla')}: {t('newGrievance.workingDays', { days: detail.sla_days })}
          {detail.sla_due_at
            ? ` · ${t('grievanceDetail.dueOn', { date: formatDate(detail.sla_due_at) })}`
            : ''}
        </p>

        {needsCitizenAction ? (
          <div className="mt-4 rounded-lg border border-[var(--ls-state-warning-border)] bg-[var(--ls-state-warning-bg)] px-4 py-2.5 text-xs text-[var(--ls-state-warning-fg)]">
            {detail.canonical_status === 'RESOLVED'
              ? 'An officer recorded a resolution for this grievance. Review the resolution summary below to confirm feedback or request a dispute if the issue remains.'
              : 'Additional clarification was requested by the department. Please review and reply in the department messages thread below.'}
          </div>
        ) : null}
      </header>

      <section className="space-y-4 rounded-2xl border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-5 shadow-xs sm:p-6">
        <div>
          <h2 className="text-xs font-semibold uppercase tracking-wide text-[var(--ls-muted)]">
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

        <dl className="grid grid-cols-1 gap-x-6 gap-y-3 border-t border-[var(--ls-divider)] pt-4 text-sm sm:grid-cols-2 lg:grid-cols-3">
          <div>
            <dt className="text-xs text-[var(--ls-muted)]">
              {t('grievanceDetail.categorySubcategory')}
            </dt>
            <dd translate="no" className="notranslate mt-0.5 font-medium text-[var(--ls-ink)]">
              {categoryDisplay} — {subcategoryDisplay}
            </dd>
          </div>
          <div>
            <dt className="text-xs text-[var(--ls-muted)]">
              {t('grievanceDetail.responsibleDepartment')}
            </dt>
            <dd translate="no" className="notranslate mt-0.5 font-medium text-[var(--ls-ink)]">
              {detail.department_name}
            </dd>
          </div>
          <div>
            <dt className="text-xs text-[var(--ls-muted)]">
              {t('grievanceDetail.talukaLocality')}
            </dt>
            <dd translate="no" className="notranslate mt-0.5 font-medium text-[var(--ls-ink)]">
              {[detail.taluka_name, detail.locality].filter(Boolean).join(', ')}
            </dd>
          </div>
          <div>
            <dt className="text-xs text-[var(--ls-muted)]">
              {t('grievanceDetail.currentStatus')}
            </dt>
            <dd className="mt-0.5 font-medium text-[var(--ls-ink)]">{localizedStatus}</dd>
          </div>
          {detail.incident_date ? (
            <div>
              <dt className="text-xs text-[var(--ls-muted)]">
                {t('grievanceDetail.incidentDate')}
              </dt>
              <dd translate="no" className="notranslate mt-0.5 font-mono text-xs text-[var(--ls-ink)]">
                {detail.incident_date}
              </dd>
            </div>
          ) : null}
          {detail.incident_duration ? (
            <div>
              <dt className="text-xs text-[var(--ls-muted)]">
                {t('grievanceDetail.incidentDuration')}
              </dt>
              <dd className="mt-0.5 font-medium text-[var(--ls-ink)]">
                {t(`newGrievance.durationOptions.${detail.incident_duration}` as Parameters<typeof t>[0])}
              </dd>
            </div>
          ) : null}
          {detail.reference_number ? (
            <div>
              <dt className="text-xs text-[var(--ls-muted)]">
                {t('grievanceDetail.referenceNumber')}
              </dt>
              <dd translate="no" className="notranslate mt-0.5 font-mono text-xs text-[var(--ls-ink)]">
                {detail.reference_number}
              </dd>
            </div>
          ) : null}
          {detail.desired_outcome ? (
            <div className="sm:col-span-2 lg:col-span-3">
              <dt className="text-xs text-[var(--ls-muted)]">
                {t('grievanceDetail.desiredOutcome')}
              </dt>
              <dd
                translate="no"
                data-private-content="true"
                className="notranslate mt-0.5 whitespace-pre-wrap text-sm text-[var(--ls-ink)]"
              >
                {detail.desired_outcome}
              </dd>
            </div>
          ) : null}
        </dl>
      </section>

      <div className="grid grid-cols-1 items-start gap-6 lg:grid-cols-12">
        <div className="space-y-6 lg:col-span-5">
          <LiveWardQueueCard trackingRef={detail.tracking_ref} />

          <CitizenVoiceActionCard
            trackingRef={detail.tracking_ref}
            canonicalStatus={detail.canonical_status}
          />

          <CitizenActivityTimeline
            trackingRef={detail.tracking_ref}
            fallbackHistory={detail.status_history}
          />
        </div>

        <div className="space-y-6 lg:col-span-7">
          {isResolutionPriority ? resolutionSection : null}

          <EvidenceAttachmentSection
            mode="detail"
            grievanceId={detail.id}
            attachments={currentAttachments}
            onAttachmentsChanged={(items) =>
              setAttachmentOverrides({ grievanceId: detail.id, items })
            }
          />

          {showCommunication ? (
            <GrievanceCommunicationThread
              key={detail.tracking_ref}
              grievanceRefOrId={detail.tracking_ref}
              departmentName={detail.department_name}
              initialPage={initialCommunicationPage}
            />
          ) : null}

          {!isResolutionPriority ? resolutionSection : null}

          {!justSubmitted ? (
            <CitizenCorrectionSection
              trackingRef={detail.tracking_ref}
              canonicalStatus={detail.canonical_status}
            />
          ) : null}
        </div>
      </div>

      <CivicRightsPanel
        report={{
          title: detail.title,
          description: detail.description,
          category_id: detail.category_id,
          category_name: detail.category_name,
          subcategory: detail.subcategory,
          department_name: detail.department_name,
          taluka_name: detail.taluka_name,
          locality: detail.locality,
          sla_days: detail.sla_days,
          tracking_ref: detail.tracking_ref,
        }}
      />
    </div>
  )
}
