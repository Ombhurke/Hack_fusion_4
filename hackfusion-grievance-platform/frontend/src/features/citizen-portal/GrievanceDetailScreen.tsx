import React, { useState } from 'react'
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
} from '../../types/citizen'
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

  const resolutionSection = showResolutionFeedback ? (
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
          <div className="space-y-3 rounded-xl border border-[var(--ls-border)] bg-white p-4">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <span className="text-xs font-semibold text-[var(--ls-ink)]">
                Resolution Comparison Checklist (B08)
              </span>
              <button
                type="button"
                disabled={aiVerifying}
                onClick={triggerVerify}
                className="rounded-lg bg-[#24586D] px-3 py-1.5 text-xs font-semibold text-white hover:bg-[#1C4556] disabled:opacity-50"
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
  ) : null

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <button
          type="button"
          onClick={onBack}
          className="rounded-lg border border-[var(--ls-border)] bg-white px-3.5 py-1.5 text-sm font-medium text-[var(--ls-ink)] hover:bg-[var(--ls-surface-paper)]"
        >
          {t('grievanceDetail.backToListWithArrow')}
        </button>

        <div className="flex flex-wrap items-center gap-2">
          {onAskSahayak ? (
            <button
              type="button"
              onClick={() => onAskSahayak(detail.tracking_ref)}
              className="rounded-lg border border-[var(--ls-border)] bg-white px-3.5 py-1.5 text-xs font-medium text-[#24586D] hover:bg-[var(--ls-surface-paper)]"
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
          className="rounded-xl border border-emerald-200 bg-[#F3FAF6] p-6"
        >
          <div className="flex flex-wrap items-start justify-between gap-4">
            <div className="space-y-2">
              <div className="inline-flex items-center gap-2 text-emerald-800">
                <span className="inline-flex h-6 w-6 items-center justify-center rounded-full bg-emerald-600 text-xs font-bold text-white">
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
                className="rounded-lg border border-[var(--ls-border)] bg-white px-3 py-1.5 text-xs font-medium text-[var(--ls-ink)] hover:bg-[var(--ls-surface-paper)]"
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
                  className="rounded-lg border border-[var(--ls-border)] bg-white px-3 py-1.5 text-xs font-medium text-[var(--ls-ink)] hover:bg-[var(--ls-surface-paper)]"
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
          className="rounded-lg border border-red-300 bg-[#FDECEC] px-4 py-2.5 text-sm text-red-900"
        >
          {receiptError}
        </p>
      ) : null}

      <header id="case-overview" className="border-b border-[var(--ls-divider)] pb-5">
        <div className="flex flex-wrap items-center gap-2.5">
          <span
            translate="no"
            className="notranslate rounded border border-[var(--ls-border)] bg-white px-2.5 py-0.5 font-mono text-xs font-semibold text-[var(--ls-ink)]"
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
          <div className="mt-4 rounded-lg border border-amber-200 bg-amber-50/70 px-4 py-2.5 text-xs text-amber-950">
            {detail.canonical_status === 'RESOLVED'
              ? 'An officer recorded a resolution for this grievance. Review the resolution summary below to confirm feedback or request a dispute if the issue remains.'
              : 'Additional clarification was requested by the department. Please review and reply in the department messages thread below.'}
          </div>
        ) : null}
      </header>

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-12">
        <div className="space-y-6 lg:col-span-5">
          <CitizenActivityTimeline
            trackingRef={detail.tracking_ref}
            fallbackHistory={detail.status_history}
          />

          <section className="rounded-xl border border-[var(--ls-border)] bg-white p-5">
            <h2 className="text-sm font-semibold text-[var(--ls-ink)]">
              {t('grievanceDetail.caseInfoHeading')}
            </h2>
            <dl className="mt-3 divide-y divide-[var(--ls-divider)] text-sm">
              <div className="py-2.5 first:pt-0">
                <dt className="text-xs text-[var(--ls-muted)]">
                  {t('grievanceDetail.categorySubcategory')}
                </dt>
                <dd translate="no" className="notranslate mt-0.5 font-medium text-[var(--ls-ink)]">
                  {categoryDisplay} — {subcategoryDisplay}
                </dd>
              </div>
              <div className="py-2.5">
                <dt className="text-xs text-[var(--ls-muted)]">
                  {t('grievanceDetail.responsibleDepartment')}
                </dt>
                <dd translate="no" className="notranslate mt-0.5 font-medium text-[var(--ls-ink)]">
                  {detail.department_name}
                </dd>
              </div>
              <div className="py-2.5">
                <dt className="text-xs text-[var(--ls-muted)]">
                  {t('grievanceDetail.talukaLocality')}
                </dt>
                <dd translate="no" className="notranslate mt-0.5 font-medium text-[var(--ls-ink)]">
                  {[detail.taluka_name, detail.locality].filter(Boolean).join(', ')}
                </dd>
              </div>
              <div className="py-2.5">
                <dt className="text-xs text-[var(--ls-muted)]">
                  {t('grievanceDetail.currentStatus')}
                </dt>
                <dd className="mt-0.5 font-medium text-[var(--ls-ink)]">{localizedStatus}</dd>
              </div>
              {detail.incident_date ? (
                <div className="py-2.5">
                  <dt className="text-xs text-[var(--ls-muted)]">
                    {t('grievanceDetail.incidentDate')}
                  </dt>
                  <dd
                    translate="no"
                    className="notranslate mt-0.5 font-mono text-xs text-[var(--ls-ink)]"
                  >
                    {detail.incident_date}
                  </dd>
                </div>
              ) : null}
              {detail.incident_duration ? (
                <div className="py-2.5">
                  <dt className="text-xs text-[var(--ls-muted)]">
                    {t('grievanceDetail.incidentDuration')}
                  </dt>
                  <dd className="mt-0.5 font-medium text-[var(--ls-ink)]">
                    {t(`newGrievance.durationOptions.${detail.incident_duration}` as Parameters<typeof t>[0])}
                  </dd>
                </div>
              ) : null}
              {detail.reference_number ? (
                <div className="py-2.5">
                  <dt className="text-xs text-[var(--ls-muted)]">
                    {t('grievanceDetail.referenceNumber')}
                  </dt>
                  <dd
                    translate="no"
                    className="notranslate mt-0.5 font-mono text-xs text-[var(--ls-ink)]"
                  >
                    {detail.reference_number}
                  </dd>
                </div>
              ) : null}
              {detail.desired_outcome ? (
                <div className="py-2.5 last:pb-0">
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
        </div>

        <div className="space-y-6 lg:col-span-7">
          <section className="rounded-xl border border-[var(--ls-border)] bg-white p-5">
            <h2 className="text-sm font-semibold text-[var(--ls-ink)]">
              {t('grievanceDetail.descriptionHeading')}
            </h2>
            <p
              translate="no"
              data-private-content="true"
              className="notranslate mt-2 whitespace-pre-wrap text-sm leading-relaxed text-[var(--ls-ink)]"
            >
              {detail.description}
            </p>
          </section>

          {isResolutionPriority ? resolutionSection : null}

          {showCommunication ? (
            <GrievanceCommunicationThread
              key={detail.tracking_ref}
              grievanceRefOrId={detail.tracking_ref}
              departmentName={detail.department_name}
              initialPage={initialCommunicationPage}
            />
          ) : null}

          <EvidenceAttachmentSection
            mode="detail"
            grievanceId={detail.id}
            attachments={currentAttachments}
            onAttachmentsChanged={(items) =>
              setAttachmentOverrides({ grievanceId: detail.id, items })
            }
          />

          {!isResolutionPriority ? resolutionSection : null}

          {!justSubmitted ? (
            <CitizenCorrectionSection
              trackingRef={detail.tracking_ref}
              canonicalStatus={detail.canonical_status}
            />
          ) : null}
        </div>
      </div>
    </div>
  )
}
