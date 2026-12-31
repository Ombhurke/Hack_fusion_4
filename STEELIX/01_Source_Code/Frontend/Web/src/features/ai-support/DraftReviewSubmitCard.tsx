import React, { useMemo, useRef, useState } from 'react'
import { SubmissionProgressCard } from '../../components/SubmissionProgressCard'
import {
  createGrievance,
  LokSunoApiError,
  uploadGrievanceEvidence,
} from '../../services/loksunoApi'
import type {
  GrievanceDetail,
  IncidentDurationCode,
} from '../../types/citizen'
import { CivicRightsPanel } from './CivicRightsPanel'
import { navigateSpa } from './tourEngine'
import type { AgentDraftFlowState } from './supportCompanionTypes'

interface DraftReviewSubmitCardProps {
  flow: AgentDraftFlowState
  onEditInForm: (flow: AgentDraftFlowState) => void
  onUpdateFlow: (next: AgentDraftFlowState) => void
  onSubmitted?: (created: GrievanceDetail) => void
}

function generateIdempotencyKey(): string {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
    return `ai_${crypto.randomUUID()}`
  }
  return `ai_${Date.now()}_${Math.random().toString(36).slice(2, 10)}`
}

export const DraftReviewSubmitCard: React.FC<DraftReviewSubmitCardProps> = ({
  flow,
  onEditInForm,
  onUpdateFlow,
  onSubmitted,
}) => {
  const [submitting, setSubmitting] = useState(false)
  const [errorMsg, setErrorMsg] = useState<string | null>(null)
  const [submitAnim, setSubmitAnim] = useState<{
    step: 1 | 2 | 3
    trackingRef: string
    departmentName: string
  } | null>(null)
  const submittingRef = useRef(false)
  const idempotencyKeyRef = useRef<string>(generateIdempotencyKey())

  const matchedCategory = useMemo(() => {
    if (flow.categoryId) {
      return flow.categories.find((c) => c.category_id === flow.categoryId) ?? null
    }
    return (
      flow.categories.find(
        (c) => c.category_name.toLowerCase() === flow.categoryName.toLowerCase(),
      ) ?? null
    )
  }, [flow.categories, flow.categoryId, flow.categoryName])

  const departmentDisplay =
    flow.departmentHint || matchedCategory?.responsible_department_name || 'Assigned Department'
  const categoryDisplay =
    flow.categoryName || matchedCategory?.category_name || 'General civic issue'
  const subcategoryDisplay = matchedCategory?.subcategory || flow.categoryHint || categoryDisplay

  const missingTaluka = !flow.jurisdictionId && flow.jurisdictions.length > 0
  const missingCategory = !matchedCategory && flow.categories.length > 0

  const handleConfirmSubmit = async () => {
    if (submittingRef.current) return
    setErrorMsg(null)

    const resolvedCat = matchedCategory
    if (!resolvedCat) {
      setErrorMsg('Please select a category or click "Edit grievance" to complete required details.')
      return
    }
    if (!flow.jurisdictionId) {
      setErrorMsg('Please select the Taluka / Jurisdiction before submitting.')
      return
    }
    if (!flow.locality.trim()) {
      setErrorMsg('Please click "Edit grievance" to add the locality/address.')
      return
    }
    if (!flow.title.trim() || !flow.description.trim()) {
      setErrorMsg('Please click "Edit grievance" to complete the complaint title and description.')
      return
    }

    submittingRef.current = true
    setSubmitting(true)
    try {
      const created = await createGrievance(
        {
          title: flow.title.trim(),
          category_id: resolvedCat.category_id,
          // Always send the authoritative category_master subcategory (never an AI free-text hint).
          subcategory: resolvedCat.subcategory,
          description: flow.description.trim(),
          jurisdiction_id: flow.jurisdictionId,
          locality: flow.locality.trim(),
          ...(flow.gpsLocation
            ? {
                location: {
                  location_source: flow.gpsLocation.locationSource ?? ('BROWSER_GPS_CONFIRMED' as const),
                  latitude: flow.gpsLocation.latitude,
                  longitude: flow.gpsLocation.longitude,
                  accuracy_metres: flow.gpsLocation.accuracyMetres,
                  captured_at: flow.gpsLocation.capturedAt || new Date().toISOString(),
                  consent_granted: true,
                  confirmed_by_citizen: true,
                },
              }
            : {}),
          ...(flow.incidentDate ? { incident_date: flow.incidentDate } : {}),
          ...(flow.incidentDuration
            ? { incident_duration: flow.incidentDuration as IncidentDurationCode }
            : {}),
          ...(flow.referenceNumber ? { reference_number: flow.referenceNumber } : {}),
          ...(flow.desiredOutcome ? { desired_outcome: flow.desiredOutcome } : {}),
        },
        idempotencyKeyRef.current,
      )

      if (!created?.tracking_ref || !/^LS-/i.test(created.tracking_ref)) {
        throw new LokSunoApiError(
          502,
          'Server did not return a valid grievance tracking ID. Please try again.',
        )
      }

      // Upload staged optional evidence files (failures never fake success or auto-retry duplicates)
      const uploadedAttachments = []
      const failedNames: string[] = []
      for (const file of flow.stagedFiles) {
        try {
          const uploaded = await uploadGrievanceEvidence(created.id, file)
          uploadedAttachments.push(uploaded)
        } catch {
          failedNames.push(file.name)
        }
      }

      const finalCreated: GrievanceDetail = {
        ...created,
        attachments: [...(created.attachments ?? []), ...uploadedAttachments],
      }

      const reducedMotion =
        typeof window !== 'undefined' &&
        typeof window.matchMedia === 'function' &&
        window.matchMedia('(prefers-reduced-motion: reduce)').matches

      if (!reducedMotion) {
        setSubmitAnim({
          step: 1,
          trackingRef: created.tracking_ref,
          departmentName: created.department_name,
        })
        await new Promise((r) => window.setTimeout(r, 650))
        setSubmitAnim({
          step: 2,
          trackingRef: created.tracking_ref,
          departmentName: created.department_name,
        })
        await new Promise((r) => window.setTimeout(r, 700))
        setSubmitAnim({
          step: 3,
          trackingRef: created.tracking_ref,
          departmentName: created.department_name,
        })
        await new Promise((r) => window.setTimeout(r, 650))
      }

      if (failedNames.length > 0) {
        console.warn('Some attachments could not be uploaded:', failedNames)
      }
      onSubmitted?.(finalCreated)
      navigateSpa(`/portal/grievances/${encodeURIComponent(created.tracking_ref)}`)
    } catch (err) {
      setErrorMsg(
        err instanceof LokSunoApiError
          ? err.message
          : 'Could not submit your grievance right now. Please try again.',
      )
    } finally {
      submittingRef.current = false
      setSubmitting(false)
    }
  }

  if (submitAnim) {
    return (
      <SubmissionProgressCard
        step={submitAnim.step}
        trackingRef={submitAnim.trackingRef}
        departmentName={submitAnim.departmentName}
      />
    )
  }

  return (
    <section
      aria-label="Review and confirm grievance draft"
      className="w-full max-w-[540px] space-y-3 rounded-2xl border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-4 text-xs shadow-xs sm:p-5"
    >
      <div className="border-b border-[var(--ls-divider)] pb-2.5">
        <p className="text-[11px] font-semibold uppercase tracking-wide text-[var(--ls-brand)]">
          Review before submitting
        </p>
        <h3 translate="no" className="notranslate mt-0.5 text-sm font-bold text-[var(--ls-ink)]">
          {flow.title || 'Grievance draft'}
        </h3>
      </div>

      <dl className="grid grid-cols-1 gap-2.5 sm:grid-cols-2">
        <div>
          <dt className="text-[11px] text-[var(--ls-muted)]">Category</dt>
          <dd className="mt-0.5 font-medium text-[var(--ls-ink)]">
            {categoryDisplay}
            {subcategoryDisplay && subcategoryDisplay !== categoryDisplay
              ? ` · ${subcategoryDisplay}`
              : ''}
          </dd>
        </div>
        <div>
          <dt className="text-[11px] text-[var(--ls-muted)]">Department</dt>
          <dd className="mt-0.5 font-medium text-[var(--ls-ink)]">{departmentDisplay}</dd>
        </div>
        <div className="sm:col-span-2">
          <dt className="text-[11px] text-[var(--ls-muted)]">Description</dt>
          <dd
            translate="no"
            className="notranslate mt-0.5 whitespace-pre-wrap text-[var(--ls-ink)]"
          >
            {flow.description}
          </dd>
        </div>
        <div>
          <dt className="text-[11px] text-[var(--ls-muted)]">Location</dt>
          <dd translate="no" className="notranslate mt-0.5 font-medium text-[var(--ls-ink)]">
            {[flow.locality, flow.talukaName].filter(Boolean).join(', ') || 'Not specified'}
          </dd>
        </div>
        <div>
          <dt className="text-[11px] text-[var(--ls-muted)]">Incident date / duration</dt>
          <dd className="mt-0.5 font-medium text-[var(--ls-ink)]">
            {[flow.incidentDate, flow.incidentDuration?.replace(/_/g, ' ')]
              .filter(Boolean)
              .join(' · ') || 'Not specified'}
          </dd>
        </div>
        <div className="sm:col-span-2">
          <dt className="text-[11px] text-[var(--ls-muted)]">Attached evidence</dt>
          <dd className="mt-0.5 text-[var(--ls-ink)]">
            {flow.stagedFiles.length === 0
              ? 'No files attached (optional)'
              : flow.stagedFiles.map((f) => `${f.name} (${Math.max(1, Math.round(f.size / 1024))} KB)`).join(', ')}
          </dd>
        </div>
      </dl>

      {missingTaluka ? (
        <div className="rounded-lg border border-[var(--ls-state-warning-border)] bg-[var(--ls-state-warning-bg)] p-2.5">
          <label
            htmlFor="ai-draft-taluka-select"
            className="block text-[11px] font-semibold text-[var(--ls-state-warning-fg)]"
          >
            Select Taluka / Jurisdiction to complete submission *
          </label>
          <select
            id="ai-draft-taluka-select"
            value={flow.jurisdictionId}
            onChange={(e) => {
              const selected = flow.jurisdictions.find((j) => j.id === e.target.value)
              onUpdateFlow({
                ...flow,
                jurisdictionId: e.target.value,
                talukaName: selected?.name ?? flow.talukaName,
              })
            }}
            className="mt-1 w-full rounded-md border border-[var(--ls-state-warning-border)] bg-[var(--ls-surface)] px-2.5 py-1.5 text-xs text-[var(--ls-ink)] focus:border-[var(--ls-brand)] focus:outline-none"
          >
            <option value="">Choose Taluka...</option>
            {flow.jurisdictions.map((j) => (
              <option key={j.id} value={j.id}>
                {j.name}
              </option>
            ))}
          </select>
        </div>
      ) : null}

      {missingCategory ? (
        <div className="rounded-lg border border-[var(--ls-state-warning-border)] bg-[var(--ls-state-warning-bg)] p-2.5">
          <label
            htmlFor="ai-draft-category-select"
            className="block text-[11px] font-semibold text-[var(--ls-state-warning-fg)]"
          >
            Select Category to complete submission *
          </label>
          <select
            id="ai-draft-category-select"
            value={flow.categoryId}
            onChange={(e) => {
              const selected = flow.categories.find((c) => c.category_id === e.target.value)
              onUpdateFlow({
                ...flow,
                categoryId: e.target.value,
                categoryName: selected?.category_name ?? flow.categoryName,
                categoryHint: selected?.subcategory ?? flow.categoryHint,
                departmentHint: selected?.responsible_department_name ?? flow.departmentHint,
              })
            }}
            className="mt-1 w-full rounded-md border border-[var(--ls-state-warning-border)] bg-[var(--ls-surface)] px-2.5 py-1.5 text-xs text-[var(--ls-ink)] focus:border-[var(--ls-brand)] focus:outline-none"
          >
            <option value="">Choose Category...</option>
            {flow.categories.map((c) => (
              <option key={c.category_id} value={c.category_id}>
                {c.category_name} — {c.subcategory}
              </option>
            ))}
          </select>
        </div>
      ) : null}

      {errorMsg ? (
        <p
          role="alert"
          className="rounded-md border border-[var(--ls-state-danger-border)] bg-[var(--ls-state-danger-bg)] px-3 py-2 text-xs text-[var(--ls-state-danger-fg)]"
        >
          {errorMsg}
        </p>
      ) : null}

      <div className="flex flex-wrap items-center justify-end gap-2 border-t border-[var(--ls-divider)] pt-3">
        <button
          type="button"
          disabled={submitting}
          onClick={() => onEditInForm(flow)}
          className="rounded-lg border border-[var(--ls-divider)] bg-[var(--ls-surface)] px-3 py-1.5 text-xs font-medium text-[var(--ls-ink)] hover:border-[var(--ls-brand)] hover:text-[var(--ls-brand)] disabled:opacity-50"
        >
          Edit grievance
        </button>
        <button
          type="button"
          disabled={submitting}
          aria-busy={submitting}
          onClick={() => void handleConfirmSubmit()}
          className="rounded-lg bg-[var(--ls-brand)] px-4 py-1.5 text-xs font-semibold text-[var(--ls-on-brand)] hover:bg-[var(--ls-brand-hover)] disabled:opacity-50"
        >
          {submitting ? 'Submitting...' : 'Confirm and Submit Grievance'}
        </button>
      </div>

      <CivicRightsPanel
        report={{
          title: flow.title,
          description: flow.description,
          category_id: matchedCategory?.category_id ?? flow.categoryId ?? null,
          category_name: categoryDisplay,
          subcategory: subcategoryDisplay,
          department_name: departmentDisplay,
          taluka_name: flow.talukaName || null,
          locality: flow.locality || null,
          sla_days: matchedCategory?.sla_days ?? null,
        }}
      />
    </section>
  )
}
