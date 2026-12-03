import React, { useCallback, useEffect, useId, useMemo, useRef, useState } from 'react'
import {
  EvidenceAttachmentSection,
  type StagedEvidenceItem,
} from '../../components/EvidenceAttachmentSection'
import { LocationPicker } from '../../components/LocationPicker'
import {
  MAX_EVIDENCE_FILES_PER_GRIEVANCE,
  validateClientEvidenceFile,
} from '../evidence/evidence-utils'
import {
  resolveCategoryLabel,
  resolveDepartmentLabel,
  resolveJurisdictionLabel,
  resolveSubcategoryLabel,
} from '../../i18n/controlledCatalog'
import { translatePriorityLevel } from '../../i18n/i18n'
import { useLocale } from '../../i18n/localeContextState'
import {
  createGrievance,
  LokSunoApiError,
  uploadGrievanceEvidence,
} from '../../services/loksunoApi'
import type {
  CategoryMasterItem,
  GrievanceAttachmentItem,
  GrievanceDetail,
  JurisdictionItem,
} from '../../types/citizen'
import { buildGrievanceLocationSubmission } from '../location/location-service'
import { useBrowserGeolocation } from '../location/useBrowserGeolocation'
import {
  OfflineDraftBanner,
  useOfflineDraft,
  type OfflineDraftFields,
  type OfflineDraftStorage,
  type OfflineGrievanceDraft,
} from '../offline-drafts'
import {
  matchCategoryFromCatalog,
  matchJurisdictionFromText,
} from '../ai-support/agentDraftEngine'
import {
  AGENT_DRAFT_READY_EVENT,
  clearAgentPrefillDraft,
  consumeAgentPrefillFiles,
  peekAgentPrefillDraft,
  type AgentFilledGrievanceDraft,
} from '../ai-support/grievanceDraftBridge'

interface NewGrievanceScreenProps {
  citizenUserId?: string | null
  autoResumeDraft?: boolean
  draftStorage?: OfflineDraftStorage
  categories: CategoryMasterItem[]
  jurisdictions: JurisdictionItem[]
  catalogLoading: boolean
  catalogError: string | null
  onRetryCatalog: () => void
  onCreated: (created: GrievanceDetail) => void
  onCancel: () => void
}

type ValidationField =
  | 'title'
  | 'category'
  | 'subcategory'
  | 'description'
  | 'taluka'
  | 'locality'
  | 'locationPin'
  | 'confirm'
  | null

export const NewGrievanceScreen: React.FC<NewGrievanceScreenProps> = ({
  citizenUserId = null,
  autoResumeDraft = false,
  draftStorage,
  categories,
  jurisdictions,
  catalogLoading,
  catalogError,
  onRetryCatalog,
  onCreated,
  onCancel,
}) => {
  const { t, tDynamic, nativeLanguage, formatDateTime } = useLocale()
  const [title, setTitle] = useState('')
  const [selectedCategoryName, setSelectedCategoryName] = useState('')
  const [selectedCategoryId, setSelectedCategoryId] = useState('')
  const [description, setDescription] = useState('')
  const [jurisdictionId, setJurisdictionId] = useState('')
  const [locality, setLocality] = useState('')
  const [confirmedRouting, setConfirmedRouting] = useState(false)
  const [isSubmitting, setIsSubmitting] = useState(false)
  const [errorMessage, setErrorMessage] = useState<string | null>(null)
  const [invalidField, setInvalidField] = useState<ValidationField>(null)
  const [stagedEvidence, setStagedEvidence] = useState<StagedEvidenceItem[]>([])
  const [evidenceValidationMsg, setEvidenceValidationMsg] = useState<string | null>(null)
  const [draftAnnouncement, setDraftAnnouncement] = useState('')
  const [agentPrefilledApplied, setAgentPrefilledApplied] = useState(false)
  const appliedAgentDraftRef = useRef<string | null>(null)

  const {
    existingDraft,
    saveState,
    lastSavedAt,
    scheduleSave,
    saveNow,
    clearDraft,
    dismissExistingDraftBanner,
    cancelPendingSave,
  } = useOfflineDraft({
    userId: citizenUserId,
    storage: draftStorage,
  })

  const hasUserEditedRef = useRef(false)
  const submittedRef = useRef(false)
  const autoResumedRef = useRef(false)
  const latestFieldsRef = useRef<OfflineDraftFields>({
    title: '',
    categoryName: '',
    categoryId: '',
    description: '',
    jurisdictionId: '',
    locality: '',
  })

  useEffect(() => {
    latestFieldsRef.current = {
      title,
      categoryName: selectedCategoryName,
      categoryId: selectedCategoryId,
      description,
      jurisdictionId,
      locality,
    }
  }, [title, selectedCategoryName, selectedCategoryId, description, jurisdictionId, locality])

  useEffect(() => {
    return () => {
      if (citizenUserId && hasUserEditedRef.current && !submittedRef.current) {
        void saveNow(latestFieldsRef.current)
      }
    }
  }, [citizenUserId, saveNow])

  const applyDraftFields = useCallback(
    (draft: OfflineGrievanceDraft) => {
      setTitle(draft.title)
      setSelectedCategoryName(draft.categoryName)
      setSelectedCategoryId(draft.categoryId)
      setDescription(draft.description)
      setJurisdictionId(draft.jurisdictionId)
      setLocality(draft.locality)
      setConfirmedRouting(false)
      setErrorMessage(null)
      setInvalidField(null)
      hasUserEditedRef.current = true
      dismissExistingDraftBanner()
      setDraftAnnouncement(t('offlineDraft.resumedAnnouncement'))
    },
    [dismissExistingDraftBanner, t],
  )

  useEffect(() => {
    if (
      autoResumeDraft &&
      existingDraft &&
      !autoResumedRef.current &&
      !hasUserEditedRef.current
    ) {
      autoResumedRef.current = true
      applyDraftFields(existingDraft)
    }
  }, [applyDraftFields, autoResumeDraft, existingDraft])

  useEffect(() => {
    if (typeof window === 'undefined') return
    const applyAiPrefill = (rawDetail?: {
      title?: string
      description?: string
      category_hint?: string
      locality?: string
    }) => {
      let draft = rawDetail
      if (!draft) {
        const stored = window.sessionStorage.getItem('loksuno_ai_prefill_grievance_v1')
        if (!stored) return
        try {
          draft = JSON.parse(stored) as {
            title?: string
            description?: string
            category_hint?: string
            locality?: string
          }
        } catch {
          return
        }
      }
      if (!draft?.title && !draft?.description) return
      if (draft.title) setTitle(draft.title)
      if (draft.description) setDescription(draft.description)
      if (draft.locality) setLocality(draft.locality)
      if (draft.category_hint && categories.length > 0) {
        const hint = draft.category_hint.toLowerCase()
        const match =
          categories.find((c) => c.name.toLowerCase().includes(hint)) ??
          categories.find((c) => hint.includes(c.name.toLowerCase()))
        if (match) {
          setSelectedCategoryId(match.id)
          setSelectedCategoryName(match.name)
        }
      }
      hasUserEditedRef.current = true
      setDraftAnnouncement(
        'AI assistant prefilled your grievance draft. Review details and click Submit.',
      )
      if (categories.length > 0) {
        window.sessionStorage.removeItem('loksuno_ai_prefill_grievance_v1')
      }
    }

    applyAiPrefill()
    const onPrefill = (ev: Event) => {
      const ce = ev as CustomEvent<{
        title?: string
        description?: string
        category_hint?: string
        locality?: string
      }>
      applyAiPrefill(ce.detail)
    }
    window.addEventListener('loksuno:ai-prefill-grievance', onPrefill)
    return () => window.removeEventListener('loksuno:ai-prefill-grievance', onPrefill)
  }, [categories])

  const queueDraftSave = (next: OfflineDraftFields) => {
    hasUserEditedRef.current = true
    if (citizenUserId) {
      scheduleSave(next)
    }
  }

  const handleDiscardActiveDraft = async () => {
    hasUserEditedRef.current = false
    cancelPendingSave()
    await clearDraft()
    setTitle('')
    setSelectedCategoryName('')
    setSelectedCategoryId('')
    setDescription('')
    setJurisdictionId('')
    setLocality('')
    setConfirmedRouting(false)
    setErrorMessage(null)
    setInvalidField(null)
    setDraftAnnouncement(t('offlineDraft.discardedAnnouncement'))
  }

  const geolocation = useBrowserGeolocation()
  const { applyAgentGpsLocation } = geolocation

  const applyAgentPrefill = useCallback(
    (draft: AgentFilledGrievanceDraft) => {
      if (appliedAgentDraftRef.current === draft.createdAt) return
      appliedAgentDraftRef.current = draft.createdAt

      const matchedCategory =
        (draft.categoryId ? categories.find((c) => c.category_id === draft.categoryId) : null) ??
        matchCategoryFromCatalog(`${draft.title} ${draft.description}`, categories, {
          categoryHint: draft.categoryHint,
          departmentHint: draft.departmentHint,
        })

      const resolvedCategoryName = matchedCategory?.category_name ?? draft.categoryName
      const resolvedCategoryId = matchedCategory?.category_id ?? draft.categoryId

      const matchedJurisdiction =
        (draft.jurisdictionId ? jurisdictions.find((j) => j.id === draft.jurisdictionId) : null) ??
        matchJurisdictionFromText(
          `${draft.talukaName ?? ''} ${draft.locality} ${draft.gpsLocation?.displayAddress ?? ''}`,
          jurisdictions,
        )

      const resolvedJurisdictionId = matchedJurisdiction?.id ?? draft.jurisdictionId

      setTitle(draft.title)
      setSelectedCategoryName(resolvedCategoryName)
      setSelectedCategoryId(resolvedCategoryId)
      setDescription(draft.description)
      setJurisdictionId(resolvedJurisdictionId)
      setLocality(draft.locality)
      setConfirmedRouting(Boolean(resolvedCategoryId && draft.confirmedRouting))
      setErrorMessage(null)
      setInvalidField(null)

      if (draft.gpsLocation) {
        applyAgentGpsLocation({
          coords: {
            lat: draft.gpsLocation.latitude,
            lng: draft.gpsLocation.longitude,
          },
          accuracyMetres: draft.gpsLocation.accuracyMetres,
          capturedAt: draft.gpsLocation.capturedAt,
          displayAddress: draft.gpsLocation.displayAddress ?? null,
        })
      }

      const prefilledFiles = consumeAgentPrefillFiles(draft)
      if (prefilledFiles.length > 0) {
        const queued: StagedEvidenceItem[] = prefilledFiles
          .slice(0, MAX_EVIDENCE_FILES_PER_GRIEVANCE)
          .filter((file) => !validateClientEvidenceFile(file))
          .map((file, index) => ({
            localId: `agent-${file.name}-${file.size}-${Date.now()}-${index}`,
            file,
            status: 'queued',
            progress: 0,
          }))
        if (queued.length > 0) {
          setStagedEvidence(queued)
        }
      }

      hasUserEditedRef.current = true
      dismissExistingDraftBanner()
      setAgentPrefilledApplied(true)
      setDraftAnnouncement(t('newGrievance.agentPrefilledNotice'))
      if (citizenUserId) {
        scheduleSave({
          title: draft.title,
          categoryName: resolvedCategoryName,
          categoryId: resolvedCategoryId,
          description: draft.description,
          jurisdictionId: resolvedJurisdictionId,
          locality: draft.locality,
        })
      }
      clearAgentPrefillDraft()
    },
    [
      applyAgentGpsLocation,
      categories,
      citizenUserId,
      dismissExistingDraftBanner,
      jurisdictions,
      scheduleSave,
      t,
    ],
  )

  useEffect(() => {
    if (catalogLoading) return
    const pending = peekAgentPrefillDraft()
    if (!pending) return
    const timer = window.setTimeout(() => {
      applyAgentPrefill(pending)
    }, 0)
    return () => window.clearTimeout(timer)
  }, [applyAgentPrefill, catalogLoading])

  useEffect(() => {
    const onReady = (event: Event) => {
      if (catalogLoading) return
      const detailDraft = (event as CustomEvent<AgentFilledGrievanceDraft | undefined>).detail
      const target = detailDraft ?? peekAgentPrefillDraft()
      if (target) {
        applyAgentPrefill(target)
      }
    }
    window.addEventListener(AGENT_DRAFT_READY_EVENT, onReady)
    return () => window.removeEventListener(AGENT_DRAFT_READY_EVENT, onReady)
  }, [applyAgentPrefill, catalogLoading])

  const titleRef = useRef<HTMLInputElement | null>(null)
  const categoryRef = useRef<HTMLSelectElement | null>(null)
  const subcategoryRef = useRef<HTMLSelectElement | null>(null)
  const descriptionRef = useRef<HTMLTextAreaElement | null>(null)
  const talukaRef = useRef<HTMLSelectElement | null>(null)
  const localityRef = useRef<HTMLInputElement | null>(null)
  const locationConfirmRef = useRef<HTMLButtonElement | null>(null)
  const confirmRef = useRef<HTMLInputElement | null>(null)

  const titleId = useId()
  const categoryId = useId()
  const subcategoryId = useId()
  const descriptionId = useId()
  const talukaId = useId()
  const localityId = useId()
  const confirmId = useId()
  const errorAlertId = useId()

  const distinctCategoryEntries = useMemo(() => {
    const seen = new Set<string>()
    const list: { rawName: string; displayName: string }[] = []
    for (const item of categories) {
      if (!seen.has(item.category_name)) {
        seen.add(item.category_name)
        list.push({
          rawName: item.category_name,
          displayName: resolveCategoryLabel(item.category_id, item.category_name, nativeLanguage),
        })
      }
    }
    return list
  }, [categories, nativeLanguage])

  const filteredSubcategories = useMemo(() => {
    if (!selectedCategoryName) return []
    return categories.filter((c) => c.category_name === selectedCategoryName)
  }, [categories, selectedCategoryName])

  const selectedEntry = useMemo(
    () => categories.find((c) => c.category_id === selectedCategoryId) ?? null,
    [categories, selectedCategoryId],
  )

  const handleCategoryChange = (categoryName: string) => {
    setSelectedCategoryName(categoryName)
    setSelectedCategoryId('')
    setConfirmedRouting(false)
    if (invalidField === 'category' || invalidField === 'subcategory') {
      setInvalidField(null)
    }
    queueDraftSave({
      ...latestFieldsRef.current,
      categoryName,
      categoryId: '',
    })
  }

  const handleSubcategoryChange = (nextCategoryId: string) => {
    setSelectedCategoryId(nextCategoryId)
    setConfirmedRouting(false)
    if (invalidField === 'subcategory') {
      setInvalidField(null)
    }
    queueDraftSave({
      ...latestFieldsRef.current,
      categoryId: nextCategoryId,
    })
  }

  const handleSubmit = async (event: React.FormEvent) => {
    event.preventDefault()
    if (isSubmitting) return
    setErrorMessage(null)
    setInvalidField(null)

    const cleanTitle = title.trim()
    const cleanDesc = description.trim()
    const cleanLocality = locality.trim()

    if (cleanTitle.length < 5) {
      setErrorMessage(t('newGrievance.validationTitleLength'))
      setInvalidField('title')
      titleRef.current?.focus()
      return
    }
    if (!selectedCategoryName) {
      setErrorMessage(t('newGrievance.validationCategory'))
      setInvalidField('category')
      categoryRef.current?.focus()
      return
    }
    if (!selectedEntry) {
      setErrorMessage(t('newGrievance.validationCategory'))
      setInvalidField('subcategory')
      subcategoryRef.current?.focus()
      return
    }
    if (cleanDesc.length < 15) {
      setErrorMessage(t('newGrievance.validationDescriptionLength'))
      setInvalidField('description')
      descriptionRef.current?.focus()
      return
    }
    if (!jurisdictionId) {
      setErrorMessage(t('newGrievance.validationTaluka'))
      setInvalidField('taluka')
      talukaRef.current?.focus()
      return
    }
    if (cleanLocality.length < 2) {
      setErrorMessage(t('newGrievance.validationLocality'))
      setInvalidField('locality')
      localityRef.current?.focus()
      return
    }
    if (geolocation.state.status === 'pin_unconfirmed') {
      setErrorMessage(t('newGrievance.validationConfirmPin'))
      setInvalidField('locationPin')
      locationConfirmRef.current?.focus()
      return
    }
    if (!confirmedRouting) {
      setErrorMessage(t('newGrievance.validationConfirm'))
      setInvalidField('confirm')
      confirmRef.current?.focus()
      return
    }

    const locationPayload = buildGrievanceLocationSubmission(geolocation.state)

    setIsSubmitting(true)
    try {
      const created = await createGrievance({
        title: cleanTitle,
        category_id: selectedEntry.category_id,
        subcategory: selectedEntry.subcategory,
        description: cleanDesc,
        jurisdiction_id: jurisdictionId,
        locality: cleanLocality,
        ...(locationPayload ? { location: locationPayload } : {}),
      })
      submittedRef.current = true
      await clearDraft()

      const uploadedAttachments: GrievanceAttachmentItem[] = []
      if (stagedEvidence.length > 0) {
        for (const item of stagedEvidence) {
          setStagedEvidence((prev) =>
            prev.map((q) =>
              q.localId === item.localId
                ? { ...q, status: 'uploading', progress: 5, errorMessage: undefined }
                : q,
            ),
          )
          try {
            const uploaded = await uploadGrievanceEvidence(created.id, item.file, (percent) => {
              setStagedEvidence((prev) =>
                prev.map((q) => (q.localId === item.localId ? { ...q, progress: percent } : q)),
              )
            })
            uploadedAttachments.push(uploaded)
            setStagedEvidence((prev) =>
              prev.map((q) =>
                q.localId === item.localId ? { ...q, status: 'uploaded', progress: 100 } : q,
              ),
            )
          } catch (uploadErr) {
            const msg =
              uploadErr instanceof LokSunoApiError && uploadErr.message.trim()
                ? uploadErr.message
                : t('evidence.errors.uploadGeneric')
            setStagedEvidence((prev) =>
              prev.map((q) =>
                q.localId === item.localId
                  ? { ...q, status: 'failed', progress: 0, errorMessage: msg }
                  : q,
              ),
            )
          }
        }
      }

      onCreated({
        ...created,
        attachments: [...(created.attachments ?? []), ...uploadedAttachments],
      })
    } catch (err) {
      setErrorMessage(
        err instanceof LokSunoApiError
          ? err.message
          : t('newGrievance.submitError'),
      )
    } finally {
      setIsSubmitting(false)
    }
  }

  const handleAddStagedFiles = (files: File[]) => {
    setEvidenceValidationMsg(null)
    const remaining = Math.max(0, MAX_EVIDENCE_FILES_PER_GRIEVANCE - stagedEvidence.length)
    if (remaining <= 0) {
      setEvidenceValidationMsg(
        t('evidence.errors.maxFilesExceeded', { maxFiles: MAX_EVIDENCE_FILES_PER_GRIEVANCE }),
      )
      return
    }
    const accepted: StagedEvidenceItem[] = []
    for (const file of files) {
      if (accepted.length >= remaining) {
        setEvidenceValidationMsg(
          t('evidence.errors.maxFilesExceeded', { maxFiles: MAX_EVIDENCE_FILES_PER_GRIEVANCE }),
        )
        break
      }
      const errCode = validateClientEvidenceFile(file)
      if (errCode) {
        setEvidenceValidationMsg(
          t(`evidence.errors.${errCode}`, { name: file.name, maxSizeMb: 10 }),
        )
        continue
      }
      accepted.push({
        localId: `${file.name}-${file.size}-${Date.now()}-${Math.random()}`,
        file,
        status: 'queued',
        progress: 0,
      })
    }
    if (accepted.length > 0) {
      setStagedEvidence((prev) => [...prev, ...accepted])
    }
  }

  const handleRemoveStagedFile = (localId: string) => {
    setStagedEvidence((prev) => prev.filter((item) => item.localId !== localId))
    setEvidenceValidationMsg(null)
  }

  const renderConfirmRoutingLabel = (entry: CategoryMasterItem) => {
    const categoryDisplay = resolveCategoryLabel(
      entry.category_id,
      entry.category_name,
      nativeLanguage,
    )
    const subcategoryDisplay = resolveSubcategoryLabel(
      entry.category_id,
      entry.subcategory,
      nativeLanguage,
    )
    const departmentDisplay = resolveDepartmentLabel(
      entry.responsible_department_code,
      entry.responsible_department_name,
      nativeLanguage,
    )

    const template = t('newGrievance.confirmRoutingPrompt', {
      category: '__CATEGORY__',
      department: '__DEPARTMENT__',
    })
    const segments = template.split(/(__CATEGORY__|__DEPARTMENT__)/)
    return segments.map((part, idx) => {
      if (part === '__CATEGORY__') {
        return (
          <strong key={`cat-${idx}`} translate="no" className="notranslate">
            {categoryDisplay} — {subcategoryDisplay}
          </strong>
        )
      }
      if (part === '__DEPARTMENT__') {
        return (
          <strong key={`dept-${idx}`} translate="no" className="notranslate">
            {departmentDisplay}
          </strong>
        )
      }
      return <React.Fragment key={`txt-${idx}`}>{part}</React.Fragment>
    })
  }

  return (
    <section className="w-full rounded-xl border border-[var(--ls-border)] bg-[var(--ls-surface)] p-6 sm:p-8 shadow-xs">
      <p role="status" aria-live="polite" className="sr-only">
        {draftAnnouncement}
      </p>

      <div className="border-b border-[var(--ls-border-strong)] pb-4">
        <h1 className="ls-serif text-3xl font-bold text-[var(--ls-ink)]">{t('newGrievance.title')}</h1>
        <p className="mt-1 text-sm text-[var(--ls-muted)]">{t('newGrievance.subtitle')}</p>
      </div>

      {agentPrefilledApplied ? (
        <div
          role="status"
          className="mt-4 rounded-md border border-emerald-300 bg-emerald-50 px-3.5 py-2.5 text-xs font-medium text-emerald-950"
        >
          {t('newGrievance.agentPrefilledNotice')}
        </div>
      ) : null}

      {citizenUserId && existingDraft && !autoResumeDraft ? (
        <div className="mt-4">
          <OfflineDraftBanner
            draft={existingDraft}
            variant="form"
            onResume={() => applyDraftFields(existingDraft)}
            onDiscard={() => {
              void clearDraft()
              setDraftAnnouncement(t('offlineDraft.discardedAnnouncement'))
            }}
          />
        </div>
      ) : null}

      {catalogLoading ? (
        <div role="status" aria-live="polite" aria-label={t('newGrievance.loadingCatalog')} className="mt-6 space-y-5 animate-pulse">
          <div className="h-10 w-full rounded-md bg-[#e5e5e5]" />
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
            <div className="h-10 rounded-md bg-[#e5e5e5]" />
            <div className="h-10 rounded-md bg-[#e5e5e5]" />
          </div>
          <div className="h-28 w-full rounded-md bg-[#e5e5e5]" />
          <div className="h-10 w-40 rounded-md bg-[#14213d]/15" />
          <span className="sr-only">{t('newGrievance.loadingCatalog')}</span>
        </div>
      ) : catalogError ? (
        <div
          role="alert"
          className="mt-4 flex flex-wrap items-center justify-between gap-3 rounded-md border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-900"
        >
          <span>{catalogError}</span>
          <button
            type="button"
            onClick={onRetryCatalog}
            className="rounded border border-red-300 bg-white px-3 py-1 text-xs font-medium text-red-900"
          >
            {t('common.retry')}
          </button>
        </div>
      ) : (
        <form onSubmit={(e) => void handleSubmit(e)} className="mt-5 space-y-4" noValidate>
          {errorMessage ? (
            <p
              id={errorAlertId}
              role="alert"
              className="rounded-md border border-red-200 bg-red-50 px-3 py-2 text-xs text-red-900"
            >
              {errorMessage}
            </p>
          ) : null}

          <div>
            <label htmlFor={titleId} className="block text-sm font-medium text-[var(--ls-ink)]">
              {t('newGrievance.complaintTitleLabel')}{' '}
              <span aria-hidden="true" className="text-red-700">
                {t('common.requiredMark')}
              </span>
              <span className="sr-only"> ({t('common.required')})</span>
            </label>
            <input
              ref={titleRef}
              id={titleId}
              type="text"
              translate="no"
              required
              aria-required="true"
              aria-invalid={invalidField === 'title'}
              aria-describedby={invalidField === 'title' && errorMessage ? errorAlertId : undefined}
              maxLength={200}
              value={title}
              onChange={(e) => {
                const nextTitle = e.target.value
                setTitle(nextTitle)
                if (invalidField === 'title') setInvalidField(null)
                queueDraftSave({ ...latestFieldsRef.current, title: nextTitle })
              }}
              placeholder={t('newGrievance.complaintTitlePlaceholder')}
              className="notranslate mt-1.5 w-full rounded-md border border-[var(--ls-border)] bg-white px-3 py-2 text-sm text-[var(--ls-ink)] focus:border-[var(--ls-brand-800)] focus:outline-none focus:ring-2 focus:ring-[var(--ls-brand-800)]/20"
            />
          </div>

          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
            <div>
              <label htmlFor={categoryId} className="block text-sm font-medium text-[var(--ls-ink)]">
                {t('newGrievance.categoryLabel')}{' '}
                <span aria-hidden="true" className="text-red-700">
                  {t('common.requiredMark')}
                </span>
                <span className="sr-only"> ({t('common.required')})</span>
              </label>
              <select
                ref={categoryRef}
                id={categoryId}
                required
                aria-required="true"
                aria-invalid={invalidField === 'category'}
                aria-describedby={
                  invalidField === 'category' && errorMessage ? errorAlertId : undefined
                }
                value={selectedCategoryName}
                onChange={(e) => handleCategoryChange(e.target.value)}
                className="mt-1.5 w-full rounded-md border border-[var(--ls-border)] bg-white px-3 py-2 text-sm text-[var(--ls-ink)] focus:border-[var(--ls-brand-800)] focus:outline-none focus:ring-2 focus:ring-[var(--ls-brand-800)]/20"
              >
                <option value="">{t('newGrievance.selectCategory')}</option>
                {distinctCategoryEntries.map((entry) => (
                  <option
                    key={entry.rawName}
                    value={entry.rawName}
                    translate="no"
                    className="notranslate"
                  >
                    {entry.displayName}
                  </option>
                ))}
              </select>
            </div>

            <div>
              <label
                htmlFor={subcategoryId}
                className="block text-sm font-medium text-[var(--ls-ink)]"
              >
                {t('newGrievance.subcategoryLabel')}{' '}
                <span aria-hidden="true" className="text-red-700">
                  {t('common.requiredMark')}
                </span>
                <span className="sr-only"> ({t('common.required')})</span>
              </label>
              <select
                ref={subcategoryRef}
                id={subcategoryId}
                required
                aria-required="true"
                aria-invalid={invalidField === 'subcategory'}
                aria-describedby={
                  invalidField === 'subcategory' && errorMessage ? errorAlertId : undefined
                }
                disabled={!selectedCategoryName}
                value={selectedCategoryId}
                onChange={(e) => handleSubcategoryChange(e.target.value)}
                className="mt-1.5 w-full rounded-md border border-[var(--ls-border)] bg-white px-3 py-2 text-sm text-[var(--ls-ink)] disabled:bg-[var(--ls-surface-paper)] disabled:text-[var(--ls-muted)] focus:border-[var(--ls-brand-800)] focus:outline-none focus:ring-2 focus:ring-[var(--ls-brand-800)]/20"
              >
                <option value="">{t('newGrievance.selectSubcategory')}</option>
                {filteredSubcategories.map((item) => (
                  <option
                    key={item.category_id}
                    value={item.category_id}
                    translate="no"
                    className="notranslate"
                  >
                    {resolveSubcategoryLabel(
                      item.category_id,
                      item.subcategory,
                      nativeLanguage,
                    )}
                  </option>
                ))}
              </select>
            </div>
          </div>

          {selectedEntry ? (
            <div
              role="region"
              aria-live="polite"
              aria-label={t('newGrievance.derivedPolicyAriaLabel')}
              className="rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface-paper)] p-4 text-xs"
            >
              <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
                <div>
                  <span className="block text-[var(--ls-muted)]">
                    {t('newGrievance.responsibleDepartment')}
                  </span>
                  <span
                    translate="no"
                    className="notranslate mt-0.5 block font-medium text-[var(--ls-ink)]"
                  >
                    {resolveDepartmentLabel(
                      selectedEntry.responsible_department_code,
                      selectedEntry.responsible_department_name,
                      nativeLanguage,
                    )}
                  </span>
                </div>
                <div>
                  <span className="block text-[var(--ls-muted)]">
                    {t('newGrievance.defaultPriority')}
                  </span>
                  <span className="mt-0.5 block font-medium text-[var(--ls-ink)]">
                    {translatePriorityLevel(tDynamic, selectedEntry.default_priority)}
                  </span>
                </div>
                <div>
                  <span className="block text-[var(--ls-muted)]">{t('newGrievance.targetSla')}</span>
                  <span className="mt-0.5 block font-medium text-[var(--ls-ink)]">
                    {t('newGrievance.workingDays', { days: selectedEntry.sla_days })}
                  </span>
                </div>
              </div>
              {selectedEntry.sensitive ? (
                <p className="mt-3 rounded border border-amber-200 bg-amber-50 px-2.5 py-1.5 text-amber-950">
                  {t('newGrievance.sensitiveNotice')}
                </p>
              ) : null}
            </div>
          ) : null}

          <div>
            <label htmlFor={descriptionId} className="block text-sm font-medium text-[var(--ls-ink)]">
              {t('newGrievance.descriptionLabel')}{' '}
              <span aria-hidden="true" className="text-red-700">
                {t('common.requiredMark')}
              </span>
              <span className="sr-only"> ({t('common.required')})</span>
            </label>
            <textarea
              ref={descriptionRef}
              id={descriptionId}
              translate="no"
              required
              aria-required="true"
              aria-invalid={invalidField === 'description'}
              aria-describedby={
                invalidField === 'description' && errorMessage ? errorAlertId : undefined
              }
              rows={4}
              maxLength={5000}
              value={description}
              onChange={(e) => {
                const nextDescription = e.target.value
                setDescription(nextDescription)
                if (invalidField === 'description') setInvalidField(null)
                queueDraftSave({ ...latestFieldsRef.current, description: nextDescription })
              }}
              placeholder={t('newGrievance.descriptionPlaceholder')}
              className="notranslate mt-1.5 w-full rounded-md border border-[var(--ls-border)] bg-white px-3 py-2 text-sm text-[var(--ls-ink)] focus:border-[var(--ls-brand-800)] focus:outline-none focus:ring-2 focus:ring-[var(--ls-brand-800)]/20"
            />
          </div>

          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
            <div>
              <label htmlFor={talukaId} className="block text-sm font-medium text-[var(--ls-ink)]">
                {t('newGrievance.talukaLabel')}{' '}
                <span aria-hidden="true" className="text-red-700">
                  {t('common.requiredMark')}
                </span>
                <span className="sr-only"> ({t('common.required')})</span>
              </label>
              <select
                ref={talukaRef}
                id={talukaId}
                required
                aria-required="true"
                aria-invalid={invalidField === 'taluka'}
                aria-describedby={
                  invalidField === 'taluka' && errorMessage ? errorAlertId : undefined
                }
                value={jurisdictionId}
                onChange={(e) => {
                  const nextJurisdictionId = e.target.value
                  setJurisdictionId(nextJurisdictionId)
                  if (invalidField === 'taluka') setInvalidField(null)
                  queueDraftSave({
                    ...latestFieldsRef.current,
                    jurisdictionId: nextJurisdictionId,
                  })
                }}
                className="mt-1.5 w-full rounded-md border border-[var(--ls-border)] bg-white px-3 py-2 text-sm text-[var(--ls-ink)] focus:border-[var(--ls-brand-800)] focus:outline-none focus:ring-2 focus:ring-[var(--ls-brand-800)]/20"
              >
                <option value="">{t('newGrievance.selectTaluka')}</option>
                {jurisdictions.map((j) => (
                  <option
                    key={j.id}
                    value={j.id}
                    translate="no"
                    className="notranslate"
                  >
                    {resolveJurisdictionLabel(j, nativeLanguage)}
                  </option>
                ))}
              </select>
            </div>

            <div>
              <label htmlFor={localityId} className="block text-sm font-medium text-[var(--ls-ink)]">
                {t('newGrievance.localityLabel')}{' '}
                <span aria-hidden="true" className="text-red-700">
                  {t('common.requiredMark')}
                </span>
                <span className="sr-only"> ({t('common.required')})</span>
              </label>
              <input
                ref={localityRef}
                id={localityId}
                type="text"
                translate="no"
                required
                aria-required="true"
                aria-invalid={invalidField === 'locality'}
                aria-describedby={
                  invalidField === 'locality' && errorMessage ? errorAlertId : undefined
                }
                maxLength={200}
                value={locality}
                onChange={(e) => {
                  const nextLocality = e.target.value
                  setLocality(nextLocality)
                  if (invalidField === 'locality') setInvalidField(null)
                  queueDraftSave({ ...latestFieldsRef.current, locality: nextLocality })
                }}
                placeholder={t('newGrievance.localityPlaceholder')}
                className="notranslate mt-1.5 w-full rounded-md border border-[var(--ls-border)] bg-white px-3 py-2 text-sm text-[var(--ls-ink)] focus:border-[var(--ls-brand-800)] focus:outline-none focus:ring-2 focus:ring-[var(--ls-brand-800)]/20"
              />
            </div>
          </div>

          <LocationPicker
            ref={locationConfirmRef}
            geolocation={geolocation}
            categories={categories}
            validationError={invalidField === 'locationPin' ? errorMessage : null}
            onClearValidation={() => {
              if (invalidField === 'locationPin') {
                setInvalidField(null)
                setErrorMessage(null)
              }
            }}
            onSuggestLocality={(suggested) => {
              if (!suggested.trim()) return
              setLocality(suggested.trim().slice(0, 200))
              if (invalidField === 'locality') setInvalidField(null)
            }}
          />

          <EvidenceAttachmentSection
            mode="staging"
            disabled={isSubmitting}
            stagedItems={stagedEvidence}
            onAddFiles={handleAddStagedFiles}
            onRemoveStaged={handleRemoveStagedFile}
            validationMessage={evidenceValidationMsg}
          />

          {selectedEntry ? (
            <div className="flex items-start gap-2.5 rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface-paper)] p-3.5 text-xs text-[var(--ls-ink)]">
              <input
                ref={confirmRef}
                id={confirmId}
                type="checkbox"
                required
                aria-required="true"
                aria-invalid={invalidField === 'confirm'}
                aria-describedby={
                  invalidField === 'confirm' && errorMessage ? errorAlertId : undefined
                }
                checked={confirmedRouting}
                onChange={(e) => {
                  setConfirmedRouting(e.target.checked)
                  if (invalidField === 'confirm') setInvalidField(null)
                }}
                className="mt-0.5 h-4 w-4 shrink-0 accent-[var(--ls-brand-800)]"
              />
              <label htmlFor={confirmId} className="cursor-pointer">
                {renderConfirmRoutingLabel(selectedEntry)}
              </label>
            </div>
          ) : null}

          {citizenUserId ? (
            <div className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-[var(--ls-border)] bg-[var(--ls-surface-paper)] px-3 py-2 text-xs text-[var(--ls-muted)]">
              <span>
                {saveState === 'unavailable'
                  ? t('offlineDraft.storageUnavailable')
                  : saveState === 'saving'
                    ? t('offlineDraft.savingLocal')
                    : saveState === 'saved' && lastSavedAt
                      ? t('offlineDraft.savedLocal', { time: formatDateTime(lastSavedAt) })
                      : t('offlineDraft.localOnlyNotice')}
              </span>
              {lastSavedAt ? (
                <button
                  type="button"
                  onClick={() => void handleDiscardActiveDraft()}
                  className="font-medium text-[var(--ls-ink)] underline hover:text-[var(--ls-ink)]"
                >
                  {t('offlineDraft.discardButton')}
                </button>
              ) : null}
            </div>
          ) : null}

          <div className="flex flex-wrap items-center justify-end gap-3 pt-2">
            <button
              type="button"
              onClick={onCancel}
              className="rounded-md border border-[var(--ls-border)] bg-white px-4 py-2 text-sm font-medium text-[var(--ls-ink)] hover:bg-[var(--ls-brand-50)]"
            >
              {t('common.cancel')}
            </button>
            <button
              type="submit"
              data-support-target="citizen.grievance.submit"
              disabled={isSubmitting}
              aria-busy={isSubmitting}
              className="rounded-md bg-[var(--ls-brand-800)] px-5 py-2 text-sm font-semibold text-white hover:bg-[var(--ls-brand-700)] disabled:opacity-50"
            >
              {isSubmitting ? t('newGrievance.submitting') : t('newGrievance.submit')}
            </button>
          </div>
        </form>
      )}
    </section>
  )
}
