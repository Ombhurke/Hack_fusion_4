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
  resolveJurisdictionLabel,
  resolveSubcategoryLabel,
} from '../../i18n/controlledCatalog'
import { useLocale } from '../../i18n/localeContextState'
import { getCurrentCitizenSession } from '../../services/authService'
import {
  createGrievance,
  LokSunoApiError,
  uploadGrievanceEvidence,
} from '../../services/loksunoApi'
import type {
  CategoryMasterItem,
  CitizenProfile,
  GrievanceAttachmentItem,
  GrievanceDetail,
  IncidentDurationCode,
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
  sanitizeLocalityText,
} from '../ai-support/agentDraftEngine'
import {
  AGENT_DRAFT_READY_EVENT,
  clearAgentPrefillDraft,
  consumeAgentPrefillFiles,
  loadAgentPrefillFiles,
  peekAgentPrefillDraft,
  type AgentFilledGrievanceDraft,
} from '../ai-support/grievanceDraftBridge'
import {
  ConfirmRoutingLabel,
  GrievancePolicySummaryCard,
} from './GrievancePolicySummaryCard'
import {
  getTodayIstDateString,
  stageAcceptedEvidenceFiles,
  type ValidationField,
} from './newGrievanceHelpers'

const INCIDENT_DURATION_OPTIONS: IncidentDurationCode[] = [
  'today_new',
  'days_1_7',
  'weeks_1_4',
  'months_1_6',
  'months_6_plus',
  'ongoing',
  'unknown',
]

interface NewGrievanceScreenProps {
  citizenUserId?: string | null
  profile?: CitizenProfile | null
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

export const NewGrievanceScreen: React.FC<NewGrievanceScreenProps> = ({
  citizenUserId = null,
  profile = null,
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
  const { t, nativeLanguage, formatDateTime } = useLocale()
  const [title, setTitle] = useState('')
  const [selectedCategoryName, setSelectedCategoryName] = useState('')
  const [selectedCategoryId, setSelectedCategoryId] = useState('')
  const [description, setDescription] = useState('')
  const [jurisdictionId, setJurisdictionId] = useState('')
  const [locality, setLocality] = useState('')
  const [incidentDate, setIncidentDate] = useState('')
  const [incidentDuration, setIncidentDuration] = useState<IncidentDurationCode | ''>('')
  const [referenceNumber, setReferenceNumber] = useState('')
  const [desiredOutcome, setDesiredOutcome] = useState('')
  const [detectedAddressText, setDetectedAddressText] = useState<string | null>(null)
  const [dismissedMismatchKey, setDismissedMismatchKey] = useState<string | null>(null)
  const [confirmedRouting, setConfirmedRouting] = useState(false)
  const [isSubmitting, setIsSubmitting] = useState(false)
  const [recoverySubmission, setRecoverySubmission] = useState<{
    created: GrievanceDetail
    attachments: GrievanceAttachmentItem[]
  } | null>(null)
  const [isRetryingAttachments, setIsRetryingAttachments] = useState(false)
  const submitIdempotencyKeyRef = useRef<string | null>(null)
  const [errorMessage, setErrorMessage] = useState<string | null>(null)
  const [invalidField, setInvalidField] = useState<ValidationField>(null)
  const [stagedEvidence, setStagedEvidence] = useState<StagedEvidenceItem[]>([])
  const [evidenceValidationMsg, setEvidenceValidationMsg] = useState<string | null>(null)
  const [draftAnnouncement, setDraftAnnouncement] = useState('')
  const [agentPrefilledApplied, setAgentPrefilledApplied] = useState(false)
  const [agentPrefilledLocationMissing, setAgentPrefilledLocationMissing] = useState(false)
  const [resolvedSessionUserId, setResolvedSessionUserId] = useState<string | null>(null)
  const [resolvedSessionChecked, setResolvedSessionChecked] = useState(false)
  const appliedAgentDraftRef = useRef<string | null>(null)

  useEffect(() => {
    if (citizenUserId) return
    let active = true
    void getCurrentCitizenSession()
      .then((session) => {
        if (!active) return
        setResolvedSessionUserId(session?.userId ?? null)
        setResolvedSessionChecked(true)
      })
      .catch(() => {
        if (!active) return
        setResolvedSessionUserId(null)
        setResolvedSessionChecked(true)
      })
    return () => {
      active = false
    }
  }, [citizenUserId])

  const sessionIdReady = Boolean(citizenUserId) || resolvedSessionChecked
  const effectiveBridgeUserId = citizenUserId ?? resolvedSessionUserId ?? undefined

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
    incidentDate: '',
    incidentDuration: '',
    referenceNumber: '',
    desiredOutcome: '',
  })

  useEffect(() => {
    latestFieldsRef.current = {
      title,
      categoryName: selectedCategoryName,
      categoryId: selectedCategoryId,
      description,
      jurisdictionId,
      locality,
      incidentDate,
      incidentDuration,
      referenceNumber,
      desiredOutcome,
    }
  }, [
    title,
    selectedCategoryName,
    selectedCategoryId,
    description,
    jurisdictionId,
    locality,
    incidentDate,
    incidentDuration,
    referenceNumber,
    desiredOutcome,
  ])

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
      setIncidentDate(draft.incidentDate ?? '')
      setIncidentDuration(draft.incidentDuration ?? '')
      setReferenceNumber(draft.referenceNumber ?? '')
      setDesiredOutcome(draft.desiredOutcome ?? '')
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
      const timer = window.setTimeout(() => {
        applyDraftFields(existingDraft)
      }, 0)
      return () => window.clearTimeout(timer)
    }
    return undefined
  }, [applyDraftFields, autoResumeDraft, existingDraft])

  useEffect(() => {
    if (typeof window === 'undefined') return
    const applyAiPrefill = (rawDetail?: {
      title?: string
      description?: string
      categoryId?: string
      category_hint?: string
      jurisdictionId?: string
      locality?: string
      incidentDate?: string
      incidentDuration?: IncidentDurationCode | ''
      referenceNumber?: string
      desiredOutcome?: string
    }) => {
      let draft = rawDetail
      if (!draft) {
        const stored = window.sessionStorage.getItem('loksuno_ai_prefill_grievance_v1')
        if (!stored) return
        try {
          draft = JSON.parse(stored) as typeof rawDetail
        } catch {
          return
        }
      }
      if (!draft?.title && !draft?.description) return
      if (draft.title) setTitle(draft.title)
      if (draft.description) setDescription(draft.description)
      if (draft.locality) setLocality(draft.locality)
      if (draft.jurisdictionId) setJurisdictionId(draft.jurisdictionId)
      if (draft.incidentDate) setIncidentDate(draft.incidentDate)
      if (draft.incidentDuration) setIncidentDuration(draft.incidentDuration)
      if (draft.referenceNumber) setReferenceNumber(draft.referenceNumber)
      if (draft.desiredOutcome) setDesiredOutcome(draft.desiredOutcome)
      if (draft.categoryId && categories.length > 0) {
        const directMatch = categories.find((c) => c.category_id === draft.categoryId)
        if (directMatch) {
          setSelectedCategoryId(directMatch.category_id)
          setSelectedCategoryName(directMatch.category_name)
        }
      } else if (draft.category_hint && categories.length > 0) {
        const hint = draft.category_hint.toLowerCase()
        const match =
          categories.find((c) => c.category_name.toLowerCase().includes(hint)) ??
          categories.find((c) => hint.includes(c.category_name.toLowerCase()))
        if (match) {
          setSelectedCategoryId(match.category_id)
          setSelectedCategoryName(match.category_name)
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

    const timer = window.setTimeout(() => {
      applyAiPrefill()
    }, 0)
    const onPrefill = (ev: Event) => {
      const ce = ev as CustomEvent<{
        title?: string
        description?: string
        categoryId?: string
        category_hint?: string
        jurisdictionId?: string
        locality?: string
        incidentDate?: string
        incidentDuration?: IncidentDurationCode | ''
        referenceNumber?: string
        desiredOutcome?: string
      }>
      applyAiPrefill(ce.detail)
    }
    window.addEventListener('loksuno:ai-prefill-grievance', onPrefill)
    return () => {
      window.clearTimeout(timer)
      window.removeEventListener('loksuno:ai-prefill-grievance', onPrefill)
    }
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
    setIncidentDate('')
    setIncidentDuration('')
    setReferenceNumber('')
    setDesiredOutcome('')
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

      const sanitizedLocality = sanitizeLocalityText(draft.locality)
      setTitle(draft.title)
      setSelectedCategoryName(resolvedCategoryName)
      setSelectedCategoryId(resolvedCategoryId)
      setDescription(draft.description)
      setJurisdictionId(resolvedJurisdictionId)
      setLocality(sanitizedLocality)
      setIncidentDate(draft.incidentDate ?? '')
      setIncidentDuration(draft.incidentDuration ?? '')
      setReferenceNumber(draft.referenceNumber ?? '')
      setDesiredOutcome(draft.desiredOutcome ?? '')
      setAgentPrefilledLocationMissing(!sanitizedLocality)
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

      const applyStagedFileBatch = (filesToQueue: File[], missingNames: string[]) => {
        const failedAttachNames: string[] = missingNames.map(
          (name) => `${name} (not preserved across storage/reload — please reattach)`,
        )
        if (filesToQueue.length > 0) {
          const queued: StagedEvidenceItem[] = []
          filesToQueue.forEach((file, index) => {
            if (index >= MAX_EVIDENCE_FILES_PER_GRIEVANCE) {
              failedAttachNames.push(
                `${file.name} (max ${MAX_EVIDENCE_FILES_PER_GRIEVANCE} files limit)`,
              )
              return
            }
            const validationErr = validateClientEvidenceFile(file)
            if (validationErr) {
              failedAttachNames.push(`${file.name} (${validationErr})`)
              return
            }
            queued.push({
              localId: `agent-${file.name}-${file.size}-${Date.now()}-${index}`,
              file,
              status: 'queued',
              progress: 0,
            })
          })
          if (queued.length > 0) {
            setStagedEvidence(queued)
          }
        }
        if (failedAttachNames.length > 0) {
          setEvidenceValidationMsg(
            `Please reattach ${failedAttachNames.join('; ')} before submitting.`,
          )
        }
        setDraftAnnouncement(
          failedAttachNames.length > 0
            ? `${t('newGrievance.agentPrefilledNotice')} Please manually upload: ${failedAttachNames.join('; ')}.`
            : t('newGrievance.agentPrefilledNotice'),
        )
      }

      const prefilledFilesSync = consumeAgentPrefillFiles(draft, effectiveBridgeUserId)
      const initialMissing = draft.pendingMissingAttachmentNames ?? []
      if (
        prefilledFilesSync.length > 0 ||
        (!draft.expectedAttachmentNames?.length && !draft.serializedFiles?.length)
      ) {
        applyStagedFileBatch(prefilledFilesSync, initialMissing)
        hasUserEditedRef.current = true
        dismissExistingDraftBanner()
        setAgentPrefilledApplied(true)
        if (citizenUserId) {
          scheduleSave({
            title: draft.title,
            categoryName: resolvedCategoryName,
            categoryId: resolvedCategoryId,
            description: draft.description,
            jurisdictionId: resolvedJurisdictionId,
            locality: draft.locality,
            incidentDate: draft.incidentDate ?? '',
            incidentDuration: draft.incidentDuration ?? '',
            referenceNumber: draft.referenceNumber ?? '',
            desiredOutcome: draft.desiredOutcome ?? '',
          })
        }
        clearAgentPrefillDraft(effectiveBridgeUserId)
      } else {
        hasUserEditedRef.current = true
        dismissExistingDraftBanner()
        setAgentPrefilledApplied(true)
        setDraftAnnouncement(t('newGrievance.agentPrefilledNotice'))
        void loadAgentPrefillFiles(draft, effectiveBridgeUserId)
          .then(({ files: idbFiles, missingNames }) => {
            applyStagedFileBatch(
              idbFiles,
              missingNames.length > 0 ? missingNames : initialMissing,
            )
          })
          .finally(() => {
            if (citizenUserId) {
              scheduleSave({
                title: draft.title,
                categoryName: resolvedCategoryName,
                categoryId: resolvedCategoryId,
                description: draft.description,
                jurisdictionId: resolvedJurisdictionId,
                locality: draft.locality,
                incidentDate: draft.incidentDate ?? '',
                incidentDuration: draft.incidentDuration ?? '',
                referenceNumber: draft.referenceNumber ?? '',
                desiredOutcome: draft.desiredOutcome ?? '',
              })
            }
            clearAgentPrefillDraft(effectiveBridgeUserId)
          })
      }
    },
    [
      applyAgentGpsLocation,
      categories,
      citizenUserId,
      dismissExistingDraftBanner,
      effectiveBridgeUserId,
      jurisdictions,
      scheduleSave,
      t,
    ],
  )

  useEffect(() => {
    if (catalogLoading || !sessionIdReady) return
    const pending = peekAgentPrefillDraft(effectiveBridgeUserId)
    if (!pending) return
    const timer = window.setTimeout(() => {
      applyAgentPrefill(pending)
    }, 0)
    return () => window.clearTimeout(timer)
  }, [applyAgentPrefill, catalogLoading, effectiveBridgeUserId, sessionIdReady])

  useEffect(() => {
    const onReady = (event: Event) => {
      if (catalogLoading) return
      const detailDraft = (event as CustomEvent<AgentFilledGrievanceDraft | undefined>).detail
      if (
        detailDraft?.userId &&
        effectiveBridgeUserId &&
        detailDraft.userId !== effectiveBridgeUserId
      ) {
        return
      }
      const target = detailDraft ?? peekAgentPrefillDraft(effectiveBridgeUserId)
      if (target) {
        applyAgentPrefill(target)
      }
    }
    window.addEventListener(AGENT_DRAFT_READY_EVENT, onReady)
    return () => window.removeEventListener(AGENT_DRAFT_READY_EVENT, onReady)
  }, [applyAgentPrefill, catalogLoading, effectiveBridgeUserId])

  const titleRef = useRef<HTMLInputElement | null>(null)
  const categoryRef = useRef<HTMLSelectElement | null>(null)
  const subcategoryRef = useRef<HTMLSelectElement | null>(null)
  const descriptionRef = useRef<HTMLTextAreaElement | null>(null)
  const talukaRef = useRef<HTMLSelectElement | null>(null)
  const localityRef = useRef<HTMLInputElement | null>(null)
  const incidentDateRef = useRef<HTMLInputElement | null>(null)
  const locationConfirmRef = useRef<HTMLButtonElement | null>(null)
  const confirmRef = useRef<HTMLInputElement | null>(null)
  const section1Ref = useRef<HTMLElement | null>(null)
  const section2Ref = useRef<HTMLElement | null>(null)
  const section3Ref = useRef<HTMLElement | null>(null)
  const section4Ref = useRef<HTMLElement | null>(null)

  const titleId = useId()
  const categoryId = useId()
  const subcategoryId = useId()
  const descriptionId = useId()
  const talukaId = useId()
  const localityId = useId()
  const incidentDateId = useId()
  const incidentDurationId = useId()
  const referenceNumberId = useId()
  const desiredOutcomeId = useId()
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

  const todayIst = getTodayIstDateString()
  const selectedJurisdiction = useMemo(
    () => jurisdictions.find((j) => j.id === jurisdictionId) ?? null,
    [jurisdictionId, jurisdictions],
  )

  const activeDetectedAddress =
    detectedAddressText || geolocation.state.selectedAddressLabel || null

  const mismatchSuggestion = useMemo(() => {
    if (!activeDetectedAddress || !jurisdictionId || !selectedJurisdiction) return null
    const normalizedAddr = activeDetectedAddress.toLowerCase()
    const matches: { item: JurisdictionItem; index: number }[] = []
    for (const j of jurisdictions) {
      if (j.jurisdiction_level !== 'TALUKA') continue
      const escaped = j.name.toLowerCase().replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
      const m = new RegExp(`\\b${escaped}\\b`, 'i').exec(normalizedAddr)
      if (m) {
        matches.push({ item: j, index: m.index })
      }
    }
    if (matches.length === 0) return null
    matches.sort((a, b) => a.index - b.index)
    const matched = matches[0].item
    if (matched.id === jurisdictionId) return null
    const pairKey = `${jurisdictionId}:${matched.id}`
    if (dismissedMismatchKey === pairKey) return null
    return {
      detected: matched,
      selected: selectedJurisdiction,
      pairKey,
    }
  }, [activeDetectedAddress, dismissedMismatchKey, jurisdictionId, jurisdictions, selectedJurisdiction])

  const hasSavedHomeLocation = Boolean(
    profile && (profile.home_jurisdiction_id || profile.home_locality?.trim()),
  )

  const handleUseSavedHomeLocation = () => {
    if (!profile) return
    const nextJurId =
      profile.home_jurisdiction_id &&
      jurisdictions.some((j) => j.id === profile.home_jurisdiction_id)
        ? profile.home_jurisdiction_id
        : jurisdictionId
    const nextLoc = profile.home_locality?.trim() || locality
    setJurisdictionId(nextJurId)
    setLocality(nextLoc)
    if (invalidField === 'taluka' || invalidField === 'locality') {
      setInvalidField(null)
    }
    queueDraftSave({
      ...latestFieldsRef.current,
      jurisdictionId: nextJurId,
      locality: nextLoc,
    })
    setDraftAnnouncement(t('newGrievance.savedHomeAppliedAnnouncement'))
  }

  const jumpToStep = (step: 1 | 2 | 3 | 4) => {
    const targetRef =
      step === 1
        ? section1Ref.current
        : step === 2
          ? section2Ref.current
          : step === 3
            ? section3Ref.current
            : section4Ref.current
    targetRef?.scrollIntoView?.({ behavior: 'smooth', block: 'start' })
    if (step === 1) titleRef.current?.focus()
    else if (step === 2) talukaRef.current?.focus()
    else if (step === 3) incidentDateRef.current?.focus()
    else confirmRef.current?.focus()
  }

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
    if (incidentDate && (incidentDate < '1950-01-01' || incidentDate > todayIst)) {
      setErrorMessage(t('newGrievance.validationIncidentDateFuture'))
      setInvalidField('incidentDate')
      incidentDateRef.current?.focus()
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
    const cleanRefNumber = referenceNumber.trim()
    const cleanDesiredOutcome = desiredOutcome.trim()

    setIsSubmitting(true)
    if (!submitIdempotencyKeyRef.current) {
      submitIdempotencyKeyRef.current =
        typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function'
          ? crypto.randomUUID()
          : `griev-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`
    }
    try {
      const created = await createGrievance(
        {
          title: cleanTitle,
          category_id: selectedEntry.category_id,
          subcategory: selectedEntry.subcategory,
          description: cleanDesc,
          jurisdiction_id: jurisdictionId,
          locality: cleanLocality,
          ...(locationPayload ? { location: locationPayload } : {}),
          ...(incidentDate ? { incident_date: incidentDate } : {}),
          ...(incidentDuration ? { incident_duration: incidentDuration } : {}),
          ...(cleanRefNumber ? { reference_number: cleanRefNumber } : {}),
          ...(cleanDesiredOutcome ? { desired_outcome: cleanDesiredOutcome } : {}),
        },
        submitIdempotencyKeyRef.current,
      )
      submitIdempotencyKeyRef.current = null
      submittedRef.current = true
      await clearDraft()

      const uploadedAttachments: GrievanceAttachmentItem[] = []
      let failedUploads = 0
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
            failedUploads += 1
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

      if (failedUploads > 0) {
        setRecoverySubmission({
          created,
          attachments: [...(created.attachments ?? []), ...uploadedAttachments],
        })
        return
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

  const handleRetryFailedAttachments = async () => {
    if (!recoverySubmission || isRetryingAttachments) return
    const failedItems = stagedEvidence.filter((item) => item.status === 'failed')
    if (failedItems.length === 0) {
      onCreated({
        ...recoverySubmission.created,
        attachments: recoverySubmission.attachments,
      })
      return
    }

    setIsRetryingAttachments(true)
    const newlyUploaded: GrievanceAttachmentItem[] = []
    let remainingFailures = 0
    try {
      for (const item of failedItems) {
        setStagedEvidence((prev) =>
          prev.map((q) =>
            q.localId === item.localId
              ? { ...q, status: 'uploading', progress: 5, errorMessage: undefined }
              : q,
          ),
        )
        try {
          const uploaded = await uploadGrievanceEvidence(
            recoverySubmission.created.id,
            item.file,
            (percent) => {
              setStagedEvidence((prev) =>
                prev.map((q) => (q.localId === item.localId ? { ...q, progress: percent } : q)),
              )
            },
          )
          newlyUploaded.push(uploaded)
          setStagedEvidence((prev) =>
            prev.map((q) =>
              q.localId === item.localId ? { ...q, status: 'uploaded', progress: 100 } : q,
            ),
          )
        } catch (uploadErr) {
          remainingFailures += 1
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

      const mergedAttachments = [...recoverySubmission.attachments, ...newlyUploaded]
      setRecoverySubmission({
        created: recoverySubmission.created,
        attachments: mergedAttachments,
      })
      if (remainingFailures === 0) {
        onCreated({
          ...recoverySubmission.created,
          attachments: mergedAttachments,
        })
      }
    } finally {
      setIsRetryingAttachments(false)
    }
  }

  const handleAddStagedFiles = (files: File[]) => {
    setEvidenceValidationMsg(null)
    const { accepted, error } = stageAcceptedEvidenceFiles(files, stagedEvidence.length, t)
    if (error) setEvidenceValidationMsg(error)
    if (accepted.length > 0) {
      setStagedEvidence((prev) => [...prev, ...accepted])
    }
  }

  const handleRemoveStagedFile = (localId: string) => {
    setStagedEvidence((prev) => prev.filter((item) => item.localId !== localId))
    setEvidenceValidationMsg(null)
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
          className="mt-4 space-y-1 rounded-md border border-emerald-300 bg-emerald-50 px-3.5 py-2.5 text-xs font-medium text-emerald-950"
        >
          <p>{t('newGrievance.agentPrefilledNotice')}</p>
          {agentPrefilledLocationMissing && !locality.trim() ? (
            <p className="font-semibold text-amber-900">
              Location access was not granted or address was not provided, so Locality / Area was
              not filled automatically — please fill it manually.
            </p>
          ) : null}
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

      {recoverySubmission ? (
        <div
          role="region"
          aria-label={t('newGrievance.partialRecoveryTitle')}
          className="mt-5 space-y-4 rounded-lg border border-amber-300 bg-[#FFFDF7] p-5"
        >
          <div className="space-y-1">
            <span className="inline-flex rounded bg-[#E6F4EA] px-2.5 py-0.5 font-mono text-xs font-semibold text-[#166534]">
              {recoverySubmission.created.tracking_ref}
            </span>
            <h2 className="ls-serif text-lg font-bold text-[var(--ls-ink)]">
              {t('newGrievance.partialRecoveryTitle')}
            </h2>
            <p className="text-sm text-[var(--ls-muted)]">
              {t('newGrievance.partialRecoveryBody', {
                ref: recoverySubmission.created.tracking_ref,
              })}
            </p>
          </div>

          <ul className="space-y-2 text-xs">
            {stagedEvidence.map((item) => (
              <li
                key={item.localId}
                className="flex flex-wrap items-center justify-between gap-2 rounded border border-[var(--ls-border)] bg-white px-3 py-2"
              >
                <span translate="no" className="notranslate font-medium text-[var(--ls-ink)]">
                  {item.file.name}
                </span>
                <span
                  className={
                    item.status === 'uploaded'
                      ? 'font-semibold text-[#166534]'
                      : 'font-semibold text-red-800'
                  }
                >
                  {item.status === 'uploaded'
                    ? t('newGrievance.attachmentUploadedLabel')
                    : item.errorMessage || t('evidence.errors.uploadGeneric')}
                </span>
              </li>
            ))}
          </ul>

          <div className="flex flex-wrap items-center gap-3 pt-1">
            {stagedEvidence.some((item) => item.status === 'failed') ? (
              <button
                type="button"
                disabled={isRetryingAttachments}
                aria-busy={isRetryingAttachments}
                onClick={() => void handleRetryFailedAttachments()}
                className="rounded-md bg-[var(--ls-brand-800)] px-4 py-2 text-sm font-semibold text-white hover:bg-[var(--ls-brand-700)] disabled:opacity-50"
              >
                {isRetryingAttachments
                  ? t('newGrievance.retryingAttachments')
                  : t('newGrievance.retryFailedAttachments')}
              </button>
            ) : null}
            <button
              type="button"
              disabled={isRetryingAttachments}
              onClick={() =>
                onCreated({
                  ...recoverySubmission.created,
                  attachments: recoverySubmission.attachments,
                })
              }
              className="rounded-md border border-[var(--ls-border)] bg-white px-4 py-2 text-sm font-medium text-[var(--ls-ink)] hover:bg-[var(--ls-surface-paper)]"
            >
              {t('newGrievance.openCreatedGrievance')}
            </button>
          </div>
        </div>
      ) : catalogLoading ? (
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
        <form onSubmit={(e) => void handleSubmit(e)} className="mt-5 space-y-6" noValidate>
          <nav
            aria-label={t('newGrievance.stepsNavAriaLabel')}
            className="grid grid-cols-2 gap-2 rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface-paper)] p-2 sm:grid-cols-4"
          >
            {(
              [
                [1, t('newGrievance.step1Short')],
                [2, t('newGrievance.step2Short')],
                [3, t('newGrievance.step3Short')],
                [4, t('newGrievance.step4Short')],
              ] as const
            ).map(([stepNum, label]) => (
              <button
                key={stepNum}
                type="button"
                onClick={() => jumpToStep(stepNum)}
                className="flex items-center gap-2 rounded-md border border-transparent bg-white px-2.5 py-1.5 text-left text-xs font-medium text-[var(--ls-ink)] transition hover:border-[var(--ls-brand-800)]/40 hover:bg-[var(--ls-brand-50)]"
              >
                <span className="inline-flex h-5 w-5 shrink-0 items-center justify-center rounded-full bg-[var(--ls-brand-800)]/10 font-mono text-[11px] font-bold text-[var(--ls-brand-800)]">
                  {stepNum}
                </span>
                <span className="truncate">{label}</span>
              </button>
            ))}
          </nav>

          {errorMessage ? (
            <p
              id={errorAlertId}
              role="alert"
              className="rounded-md border border-red-200 bg-red-50 px-3 py-2 text-xs text-red-900"
            >
              {errorMessage}
            </p>
          ) : null}

          <section
            ref={section1Ref}
            aria-label={t('newGrievance.step1Heading')}
            className="space-y-4 rounded-lg border border-[var(--ls-border)] bg-white p-4 sm:p-5"
          >
            <h2 className="ls-serif text-base font-bold text-[var(--ls-ink)]">
              {t('newGrievance.step1Heading')}
            </h2>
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
              data-support-target="citizen.grievance_title"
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
                data-support-target="citizen.grievance_category"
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

          {selectedEntry ? <GrievancePolicySummaryCard entry={selectedEntry} /> : null}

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
              data-support-target="citizen.grievance_description"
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
          </section>

          <section
            ref={section2Ref}
            aria-label={t('newGrievance.step2Heading')}
            className="space-y-4 rounded-lg border border-[var(--ls-border)] bg-white p-4 sm:p-5"
          >
            <div className="flex flex-wrap items-start justify-between gap-2">
              <div>
                <h2 className="ls-serif text-base font-bold text-[var(--ls-ink)]">
                  {t('newGrievance.step2Heading')}
                </h2>
                <p className="mt-0.5 text-xs text-[var(--ls-muted)]">
                  {t('newGrievance.step2Subtitle')}
                </p>
              </div>
              {hasSavedHomeLocation ? (
                <button
                  type="button"
                  data-support-target="citizen.grievance_saved_location"
                  onClick={handleUseSavedHomeLocation}
                  className="rounded-md border border-[var(--ls-brand-800)] bg-white px-3 py-1.5 text-xs font-semibold text-[var(--ls-brand-800)] hover:bg-[var(--ls-brand-50)]"
                >
                  {t('newGrievance.useSavedHomeLocation')}
                </button>
              ) : null}
            </div>

            {hasSavedHomeLocation ? (
              <p className="rounded-md border border-[var(--ls-border)] bg-[var(--ls-surface-paper)] px-3 py-2 text-xs text-[var(--ls-muted)]">
                {t('newGrievance.savedHomeHelper', {
                  summary:
                    [profile?.home_taluka_name, profile?.home_locality]
                      .filter(Boolean)
                      .join(', ') || '-',
                })}
              </p>
            ) : profile ? (
              <p className="text-xs text-[var(--ls-muted)]">
                {t('newGrievance.noSavedHomeHint')}
              </p>
            ) : null}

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
            onDetectedAddress={(addr) => {
              setDetectedAddressText(addr)
            }}
            onSuggestLocality={(suggested) => {
              if (!suggested.trim()) return
              setLocality(suggested.trim().slice(0, 200))
              if (invalidField === 'locality') setInvalidField(null)
            }}
          />

          {mismatchSuggestion ? (
            <div
              role="status"
              className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-amber-300 bg-[#FFF8E6] px-3.5 py-2.5 text-xs text-[var(--ls-ink)]"
            >
              <p className="font-medium">
                {t('newGrievance.locationMismatchWarning', {
                  detectedTaluka: resolveJurisdictionLabel(
                    mismatchSuggestion.detected,
                    nativeLanguage,
                  ),
                  selectedTaluka: resolveJurisdictionLabel(
                    mismatchSuggestion.selected,
                    nativeLanguage,
                  ),
                })}
              </p>
              <div className="flex flex-wrap items-center gap-2">
                <button
                  type="button"
                  onClick={() => {
                    const nextJurId = mismatchSuggestion.detected.id
                    setJurisdictionId(nextJurId)
                    queueDraftSave({
                      ...latestFieldsRef.current,
                      jurisdictionId: nextJurId,
                    })
                  }}
                  className="rounded border border-[var(--ls-brand-800)] bg-white px-2.5 py-1 text-xs font-semibold text-[var(--ls-brand-800)] hover:bg-[var(--ls-brand-50)]"
                >
                  {t('newGrievance.switchToDetectedTaluka', {
                    taluka: resolveJurisdictionLabel(
                      mismatchSuggestion.detected,
                      nativeLanguage,
                    ),
                  })}
                </button>
                <button
                  type="button"
                  onClick={() => setDismissedMismatchKey(mismatchSuggestion.pairKey)}
                  className="rounded border border-[var(--ls-border)] bg-white px-2.5 py-1 text-xs font-medium text-[var(--ls-muted)] hover:bg-slate-50"
                >
                  {t('newGrievance.keepSelectedTaluka', {
                    taluka: resolveJurisdictionLabel(
                      mismatchSuggestion.selected,
                      nativeLanguage,
                    ),
                  })}
                </button>
              </div>
            </div>
          ) : null}
          </section>

          <section
            ref={section3Ref}
            data-support-target="citizen.grievance_details_optional"
            aria-label={t('newGrievance.step3Heading')}
            className="space-y-4 rounded-lg border border-[var(--ls-border)] bg-white p-4 sm:p-5"
          >
            <div>
              <h2 className="ls-serif text-base font-bold text-[var(--ls-ink)]">
                {t('newGrievance.step3Heading')}
              </h2>
              <p className="mt-0.5 text-xs text-[var(--ls-muted)]">
                {t('newGrievance.step3Subtitle')}
              </p>
            </div>

            <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
              <div>
                <label
                  htmlFor={incidentDateId}
                  className="block text-sm font-medium text-[var(--ls-ink)]"
                >
                  {t('newGrievance.incidentDateLabel')}{' '}
                  <span className="text-xs font-normal text-[var(--ls-muted)]">
                    ({t('profile.optionalTag')})
                  </span>
                </label>
                <input
                  ref={incidentDateRef}
                  id={incidentDateId}
                  type="date"
                  max={todayIst}
                  aria-invalid={invalidField === 'incidentDate'}
                  aria-describedby={
                    invalidField === 'incidentDate' && errorMessage ? errorAlertId : undefined
                  }
                  value={incidentDate}
                  onChange={(e) => {
                    const nextDate = e.target.value
                    setIncidentDate(nextDate)
                    if (invalidField === 'incidentDate') setInvalidField(null)
                    queueDraftSave({ ...latestFieldsRef.current, incidentDate: nextDate })
                  }}
                  className="mt-1.5 w-full rounded-md border border-[var(--ls-border)] bg-white px-3 py-2 text-sm text-[var(--ls-ink)] focus:border-[var(--ls-brand-800)] focus:outline-none focus:ring-2 focus:ring-[var(--ls-brand-800)]/20"
                />
              </div>

              <div>
                <label
                  htmlFor={incidentDurationId}
                  className="block text-sm font-medium text-[var(--ls-ink)]"
                >
                  {t('newGrievance.incidentDurationLabel')}{' '}
                  <span className="text-xs font-normal text-[var(--ls-muted)]">
                    ({t('profile.optionalTag')})
                  </span>
                </label>
                <select
                  id={incidentDurationId}
                  value={incidentDuration}
                  onChange={(e) => {
                    const nextDur = e.target.value as IncidentDurationCode | ''
                    setIncidentDuration(nextDur)
                    queueDraftSave({ ...latestFieldsRef.current, incidentDuration: nextDur })
                  }}
                  className="mt-1.5 w-full rounded-md border border-[var(--ls-border)] bg-white px-3 py-2 text-sm text-[var(--ls-ink)] focus:border-[var(--ls-brand-800)] focus:outline-none focus:ring-2 focus:ring-[var(--ls-brand-800)]/20"
                >
                  <option value="">{t('newGrievance.selectDuration')}</option>
                  {INCIDENT_DURATION_OPTIONS.map((code) => (
                    <option key={code} value={code}>
                      {t(`newGrievance.durationOptions.${code}` as Parameters<typeof t>[0])}
                    </option>
                  ))}
                </select>
              </div>
            </div>

            <div>
              <label
                htmlFor={referenceNumberId}
                className="block text-sm font-medium text-[var(--ls-ink)]"
              >
                {t('newGrievance.referenceNumberLabel')}{' '}
                <span className="text-xs font-normal text-[var(--ls-muted)]">
                  ({t('profile.optionalTag')})
                </span>
              </label>
              <input
                id={referenceNumberId}
                type="text"
                translate="no"
                maxLength={100}
                value={referenceNumber}
                onChange={(e) => {
                  const nextRef = e.target.value
                  setReferenceNumber(nextRef)
                  queueDraftSave({ ...latestFieldsRef.current, referenceNumber: nextRef })
                }}
                placeholder={t('newGrievance.referenceNumberPlaceholder')}
                className="notranslate mt-1.5 w-full rounded-md border border-[var(--ls-border)] bg-white px-3 py-2 text-sm text-[var(--ls-ink)] focus:border-[var(--ls-brand-800)] focus:outline-none focus:ring-2 focus:ring-[var(--ls-brand-800)]/20"
              />
            </div>

            <div>
              <label
                htmlFor={desiredOutcomeId}
                className="block text-sm font-medium text-[var(--ls-ink)]"
              >
                {t('newGrievance.desiredOutcomeLabel')}{' '}
                <span className="text-xs font-normal text-[var(--ls-muted)]">
                  ({t('profile.optionalTag')})
                </span>
              </label>
              <textarea
                id={desiredOutcomeId}
                rows={2}
                translate="no"
                maxLength={500}
                value={desiredOutcome}
                onChange={(e) => {
                  const nextOutcome = e.target.value
                  setDesiredOutcome(nextOutcome)
                  queueDraftSave({ ...latestFieldsRef.current, desiredOutcome: nextOutcome })
                }}
                placeholder={t('newGrievance.desiredOutcomePlaceholder')}
                className="notranslate mt-1.5 w-full rounded-md border border-[var(--ls-border)] bg-white px-3 py-2 text-sm text-[var(--ls-ink)] focus:border-[var(--ls-brand-800)] focus:outline-none focus:ring-2 focus:ring-[var(--ls-brand-800)]/20"
              />
            </div>

            <EvidenceAttachmentSection
              mode="staging"
              disabled={isSubmitting}
              stagedItems={stagedEvidence}
              onAddFiles={handleAddStagedFiles}
              onRemoveStaged={handleRemoveStagedFile}
              validationMessage={evidenceValidationMsg}
            />

            {citizenUserId && stagedEvidence.length > 0 ? (
              <p className="text-xs text-[var(--ls-muted)]">
                {t('offlineDraft.localOnlyAttachmentsNote')}
              </p>
            ) : null}
          </section>

          <section
            ref={section4Ref}
            aria-label={t('newGrievance.step4Heading')}
            className="space-y-4 rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface-paper)]/70 p-4 sm:p-5"
          >
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h2 className="ls-serif text-base font-bold text-[var(--ls-ink)]">
                {t('newGrievance.step4Heading')}
              </h2>
              <div className="flex flex-wrap gap-2 text-xs">
                <button
                  type="button"
                  onClick={() => jumpToStep(1)}
                  className="font-medium text-[var(--ls-brand-800)] underline hover:text-[var(--ls-ink)]"
                >
                  {t('newGrievance.editIssueButton')}
                </button>
                <button
                  type="button"
                  onClick={() => jumpToStep(2)}
                  className="font-medium text-[var(--ls-brand-800)] underline hover:text-[var(--ls-ink)]"
                >
                  {t('newGrievance.editLocationButton')}
                </button>
                <button
                  type="button"
                  onClick={() => jumpToStep(3)}
                  className="font-medium text-[var(--ls-brand-800)] underline hover:text-[var(--ls-ink)]"
                >
                  {t('newGrievance.editDetailsButton')}
                </button>
              </div>
            </div>

            <dl className="grid grid-cols-1 gap-3 text-xs sm:grid-cols-2">
              <div>
                <dt className="font-semibold text-[var(--ls-muted)]">
                  {t('newGrievance.complaintTitleLabel')}
                </dt>
                <dd translate="no" className="notranslate mt-0.5 text-[var(--ls-ink)]">
                  {title.trim() || '-'}
                </dd>
              </div>
              <div>
                <dt className="font-semibold text-[var(--ls-muted)]">
                  {t('grievanceDetail.responsibleDepartment')}
                </dt>
                <dd translate="no" className="notranslate mt-0.5 text-[var(--ls-ink)]">
                  {selectedEntry
                    ? `${resolveCategoryLabel(selectedEntry.category_id, selectedEntry.category_name, nativeLanguage)} · ${selectedEntry.responsible_department_name}`
                    : '-'}
                </dd>
              </div>
              <div>
                <dt className="font-semibold text-[var(--ls-muted)]">
                  {t('grievanceDetail.talukaLocality')}
                </dt>
                <dd translate="no" className="notranslate mt-0.5 text-[var(--ls-ink)]">
                  {[
                    selectedJurisdiction
                      ? resolveJurisdictionLabel(selectedJurisdiction, nativeLanguage)
                      : '',
                    locality.trim(),
                  ]
                    .filter(Boolean)
                    .join(', ') || '-'}
                </dd>
              </div>
              <div>
                <dt className="font-semibold text-[var(--ls-muted)]">
                  {t('newGrievance.reviewEvidenceLabel')}
                </dt>
                <dd className="mt-0.5 text-[var(--ls-ink)]">
                  {stagedEvidence.length > 0
                    ? t('newGrievance.reviewEvidenceCount', { count: stagedEvidence.length })
                    : t('newGrievance.reviewNoEvidence')}
                </dd>
              </div>
              {incidentDate ? (
                <div>
                  <dt className="font-semibold text-[var(--ls-muted)]">
                    {t('grievanceDetail.incidentDate')}
                  </dt>
                  <dd translate="no" className="notranslate mt-0.5 font-mono text-[var(--ls-ink)]">
                    {incidentDate}
                  </dd>
                </div>
              ) : null}
              {incidentDuration ? (
                <div>
                  <dt className="font-semibold text-[var(--ls-muted)]">
                    {t('grievanceDetail.incidentDuration')}
                  </dt>
                  <dd className="mt-0.5 text-[var(--ls-ink)]">
                    {t(`newGrievance.durationOptions.${incidentDuration}` as Parameters<typeof t>[0])}
                  </dd>
                </div>
              ) : null}
              {referenceNumber.trim() ? (
                <div>
                  <dt className="font-semibold text-[var(--ls-muted)]">
                    {t('grievanceDetail.referenceNumber')}
                  </dt>
                  <dd translate="no" className="notranslate mt-0.5 font-mono text-[var(--ls-ink)]">
                    {referenceNumber.trim()}
                  </dd>
                </div>
              ) : null}
              {desiredOutcome.trim() ? (
                <div className="sm:col-span-2">
                  <dt className="font-semibold text-[var(--ls-muted)]">
                    {t('grievanceDetail.desiredOutcome')}
                  </dt>
                  <dd translate="no" className="notranslate mt-0.5 text-[var(--ls-ink)]">
                    {desiredOutcome.trim()}
                  </dd>
                </div>
              ) : null}
              {profile ? (
                <div className="sm:col-span-2">
                  <dt className="font-semibold text-[var(--ls-muted)]">
                    {t('newGrievance.reviewContactSummaryLabel')}
                  </dt>
                  <dd translate="no" className="notranslate mt-0.5 text-[var(--ls-ink)]">
                    {[profile.display_name, profile.email, profile.contact_phone]
                      .filter(Boolean)
                      .join(' · ') || '-'}
                  </dd>
                </div>
              ) : null}
            </dl>
          </section>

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
                <ConfirmRoutingLabel entry={selectedEntry} />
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
