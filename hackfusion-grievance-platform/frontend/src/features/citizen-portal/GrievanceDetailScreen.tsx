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
  const [attachmentOverrides, setAttachmentOverrides] = useState<{
    grievanceId: string
    items: GrievanceAttachmentItem[]
  } | null>(null)

  const currentAttachments =
    detail && attachmentOverrides && attachmentOverrides.grievanceId === detail.id
      ? attachmentOverrides.items
      : (detail?.attachments ?? [])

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
          className="text-sm font-medium text-[var(--ls-brand-700)] hover:underline"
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
          className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-emerald-200 bg-emerald-50 px-4 py-3 text-sm text-emerald-950"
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
          className="rounded-lg border border-red-200 bg-red-50 px-4 py-2.5 text-sm text-red-900"
        >
          {receiptError}
        </p>
      ) : null}

      <section className="rounded-xl border border-slate-200 bg-white p-6 shadow-xs">
        <div className="flex flex-wrap items-start justify-between gap-4 border-b border-slate-100 pb-4">
          <div>
            <span
              translate="no"
              className="notranslate font-mono text-xs font-medium text-slate-500"
            >
              {detail.tracking_ref}
            </span>
            <h1
              translate="no"
              className="notranslate mt-1 text-xl font-semibold text-slate-900"
            >
              {detail.title}
            </h1>
          </div>
          <StatusPill canonicalStatus={detail.canonical_status} label={localizedStatus} />
        </div>

        <div className="mt-5">
          <h2 className="text-xs font-semibold uppercase tracking-wide text-slate-500">
            {t('grievanceDetail.descriptionHeading')}
          </h2>
          <p
            translate="no"
            className="notranslate mt-1.5 whitespace-pre-wrap text-sm leading-relaxed text-slate-800"
          >
            {detail.description}
          </p>
        </div>

        <dl className="mt-6 grid grid-cols-1 gap-4 border-t border-slate-100 pt-5 text-sm sm:grid-cols-2 lg:grid-cols-3">
          <div>
            <dt className="text-xs text-slate-500">{t('grievanceDetail.categorySubcategory')}</dt>
            <dd translate="no" className="notranslate mt-0.5 font-medium text-slate-900">
              {categoryDisplay} — {subcategoryDisplay}
            </dd>
          </div>
          <div>
            <dt className="text-xs text-slate-500">
              {t('grievanceDetail.responsibleDepartment')}
            </dt>
            <dd translate="no" className="notranslate mt-0.5 font-medium text-slate-900">
              {detail.department_name}
            </dd>
          </div>
          <div>
            <dt className="text-xs text-slate-500">{t('grievanceDetail.talukaLocality')}</dt>
            <dd translate="no" className="notranslate mt-0.5 font-medium text-slate-900">
              {[detail.taluka_name, detail.locality].filter(Boolean).join(', ')}
            </dd>
          </div>
          <div>
            <dt className="text-xs text-slate-500">{t('grievanceDetail.submittedAt')}</dt>
            <dd className="mt-0.5 font-mono text-xs text-slate-900">
              {formatDateTime(detail.created_at)}
            </dd>
          </div>
          <div>
            <dt className="text-xs text-slate-500">{t('grievanceDetail.currentStatus')}</dt>
            <dd className="mt-0.5 font-medium text-slate-900">{localizedStatus}</dd>
          </div>
          <div>
            <dt className="text-xs text-slate-500">{t('grievanceDetail.targetSla')}</dt>
            <dd className="mt-0.5 text-slate-900">
              {t('newGrievance.workingDays', { days: detail.sla_days })}
              {detail.sla_due_at
                ? ` · ${t('grievanceDetail.dueOn', { date: formatDate(detail.sla_due_at) })}`
                : ''}
            </dd>
          </div>
        </dl>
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
        <ResolutionFeedbackDisputePanel
          key={detail.tracking_ref}
          grievanceRefOrId={detail.tracking_ref}
          initialOverview={initialResolutionOverview}
        />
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
