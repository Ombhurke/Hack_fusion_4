import React, { useCallback, useEffect, useId, useMemo, useRef, useState } from 'react'
import {
  EvidenceAttachmentSection,
  type StagedEvidenceItem,
} from '../../components/EvidenceAttachmentSection'
import { LocationPicker } from '../../components/LocationPicker'
import { SubmissionProgressCard } from '../../components/SubmissionProgressCard'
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
import { getCurrentAccessToken, getCurrentCitizenSession } from '../../services/authService'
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
import { CivicRightsPanel } from '../ai-support/CivicRightsPanel'
import {
  generateDraftIdempotencyKey,
  isLikelyNetworkError,
  OfflineDraftBanner,
  reportNetworkFailure,
  useOfflineConnectivity,
  useOfflineDraft,
  type OfflineDraftFields,
  type OfflineDraftStorage,
  type OfflineGrievanceDraft,
  type OfflinePendingChatMessage,
} from '../offline-drafts'
import {
  matchCategoryFromCatalog,
  matchJurisdictionFromText,
  sanitizeLocalityText,
} from '../ai-support/agentDraftEngine'
import { resolveServiceSlugFromCatalog } from '../public/serviceCatalog'
import {
  AGENT_DRAFT_READY_EVENT,
  clearAgentPrefillDraft,
  consumeAgentPrefillFiles,
  DRAFT_PATCH_CONFIRM_EVENT,
  DRAFT_PATCHED_EVENT,
  loadAgentPrefillFiles,
  peekAgentPrefillDraft,
  requestOpenSahayakOverlay,
  setActiveBoundFormSnapshot,
  type AgentFilledGrievanceDraft,
} from '../ai-support/grievanceDraftBridge'
import { patchSupportDraft } from '../ai-support/supportApi'
import type { DraftFieldPatchResponse } from '../ai-support/supportTypes'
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
  const connectivity = useOfflineConnectivity()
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
  const [submitAnim, setSubmitAnim] = useState<{
    step: 1 | 2 | 3
    trackingRef: string
    departmentName: string
  } | null>(null)
  const [recoverySubmission, setRecoverySubmission] = useState<{
    created: GrievanceDetail
    attachments: GrievanceAttachmentItem[]
  } | null>(null)
  const [isRetryingAttachments, setIsRetryingAttachments] = useState(false)
  const submitIdempotencyKeyRef = useRef<string | null>(null)
  const submitPayloadSigRef = useRef<string | null>(null)
  const submittingRef = useRef(false)
  const [errorMessage, setErrorMessage] = useState<string | null>(null)
  const [invalidField, setInvalidField] = useState<ValidationField>(null)
  const [stagedEvidence, setStagedEvidence] = useState<StagedEvidenceItem[]>([])
  const [evidenceValidationMsg, setEvidenceValidationMsg] = useState<string | null>(null)
  const [draftAnnouncement, setDraftAnnouncement] = useState('')
  const [agentPrefilledApplied, setAgentPrefilledApplied] = useState(false)
  const [agentPrefilledLocationMissing, setAgentPrefilledLocationMissing] = useState(false)
  const [boundDraftMeta, setBoundDraftMeta] = useState<{
    sessionId: string
    draftId: string
    draftVersion: number
  } | null>(null)
  const [lastPatchPreview, setLastPatchPreview] = useState<{
    patchId: string
    changedFields: string[]
    beforeSnapshot: Record<string, string | null>
    afterSnapshot: Record<string, string | null>
  } | null>(null)
  const [pendingPatchConfirm, setPendingPatchConfirm] = useState<{
    fields: Record<string, string | null>
    reasons: string[]
    beforeSnapshot: Record<string, string | null>
    afterSnapshot: Record<string, string | null>
  } | null>(null)
  const [patchStatusMsg, setPatchStatusMsg] = useState<string | null>(null)
  const [activeStep, setActiveStep] = useState<1 | 2 | 3 | 4>(1)
  const [showOptionalDetails, setShowOptionalDetails] = useState(false)
  const [confirmingDiscard, setConfirmingDiscard] = useState(false)
  const [restoredChatNotes, setRestoredChatNotes] = useState<OfflinePendingChatMessage[]>([])
  const [queuedOfflineMsg, setQueuedOfflineMsg] = useState<string | null>(null)
  const applyGpsRef = useRef<((payload: {
    coords: { lat: number; lng: number }
    accuracyMetres: number | null
    capturedAt: string
    displayAddress?: string | null
  }) => void) | null>(null)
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
    saveAttachments,
    loadAttachments,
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
      if (
        draft.incidentDate ||
        draft.incidentDuration ||
        draft.referenceNumber ||
        draft.desiredOutcome
      ) {
        setShowOptionalDetails(true)
      }
      if (draft.pendingChatMessages?.length) {
        setRestoredChatNotes(draft.pendingChatMessages)
      }
      if (draft.idempotencyKey) {
        submitIdempotencyKeyRef.current = draft.idempotencyKey
      }
      if (draft.locationPin && applyGpsRef.current) {
        applyGpsRef.current({
          coords: { lat: draft.locationPin.lat, lng: draft.locationPin.lng },
          accuracyMetres: draft.locationPin.accuracyMetres,
          capturedAt: draft.locationPin.capturedAt,
          displayAddress: draft.locationPin.displayAddress ?? null,
        })
      }
      // Restore offline attachment blobs when available in IndexedDB.
      if (draft.attachmentMetas?.length || draft.attachmentsPersisted) {
        void loadAttachments().then((files) => {
          if (files.length === 0) return
          const restored: StagedEvidenceItem[] = files.map((file, idx) => ({
            localId: `offline-${file.name}-${file.size}-${idx}`,
            file,
            status: 'queued',
            progress: 0,
          }))
          setStagedEvidence((prev) => (prev.length > 0 ? prev : restored))
        })
      }
      setConfirmedRouting(false)
      setErrorMessage(null)
      setQueuedOfflineMsg(null)
      setInvalidField(null)
      hasUserEditedRef.current = true
      dismissExistingDraftBanner()
      const hasIssue = Boolean(draft.title.trim() && (draft.categoryName || draft.categoryId))
      const hasLoc = Boolean(draft.jurisdictionId && draft.locality.trim())
      const hasDesc = Boolean(draft.description.trim())
      if (hasIssue && hasLoc && hasDesc) {
        setActiveStep(4)
      } else if (hasIssue && hasLoc) {
        setActiveStep(3)
      } else if (hasIssue) {
        setActiveStep(2)
      } else {
        setActiveStep(1)
      }
      setDraftAnnouncement(t('offlineDraft.resumedAnnouncement'))
    },
    [dismissExistingDraftBanner, loadAttachments, t],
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
      if (
        draft.incidentDate ||
        draft.incidentDuration ||
        draft.referenceNumber ||
        draft.desiredOutcome
      ) {
        setShowOptionalDetails(true)
      }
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

  const appliedUrlCategoryRef = useRef(false)
  useEffect(() => {
    if (
      appliedUrlCategoryRef.current ||
      categories.length === 0 ||
      selectedCategoryId ||
      hasUserEditedRef.current ||
      typeof window === 'undefined'
    ) {
      return
    }
    const rawCatParam = new URLSearchParams(window.location.search).get('category')?.trim()
    if (!rawCatParam) return
    const lowerParam = rawCatParam.toLowerCase()
    const catalogEntry = resolveServiceSlugFromCatalog(lowerParam)
    const matched =
      categories.find((c) => c.category_id.toLowerCase() === lowerParam) ??
      categories.find((c) => c.category_name.toLowerCase() === lowerParam) ??
      (catalogEntry
        ? categories.find((c) => {
            const hay = `${c.category_name} ${c.subcategory}`.toLowerCase()
            return (
              hay.includes(catalogEntry.categoryName.toLowerCase()) ||
              catalogEntry.categoryMatchKeywords.some((kw) => hay.includes(kw))
            )
          })
        : undefined)
    if (!matched) return
    appliedUrlCategoryRef.current = true
    const timer = window.setTimeout(() => {
      setSelectedCategoryId(matched.category_id)
      setSelectedCategoryName(matched.category_name)
    }, 0)
    return () => window.clearTimeout(timer)
  }, [categories, selectedCategoryId])

  const buildCurrentLocationPin = () => {
    const st = geolocation.state
    if (st.status === 'pin_confirmed' && st.pinCoords) {
      return {
        lat: st.pinCoords.lat,
        lng: st.pinCoords.lng,
        accuracyMetres: st.accuracyMetres ?? null,
        capturedAt: st.capturedAt || new Date().toISOString(),
        displayAddress: st.selectedAddressLabel ?? null,
      }
    }
    return null
  }

  const queueDraftSave = (next: OfflineDraftFields) => {
    hasUserEditedRef.current = true
    if (citizenUserId) {
      scheduleSave({
        ...next,
        ...(!connectivity.isOnline ? { offlineState: 'incomplete_offline' as const } : {}),
        ...(restoredChatNotes.length > 0 ? { pendingChatMessages: restoredChatNotes } : {}),
        locationPin: buildCurrentLocationPin(),
      })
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

  useEffect(() => {
    if (!boundDraftMeta) {
      setActiveBoundFormSnapshot(null)
      return
    }
    setActiveBoundFormSnapshot({
      userId: effectiveBridgeUserId ?? null,
      sessionId: boundDraftMeta.sessionId,
      draftId: boundDraftMeta.draftId,
      draftVersion: boundDraftMeta.draftVersion,
      fields: {
        title: title.trim() || null,
        description: description.trim() || null,
        category_id: selectedCategoryId || null,
        jurisdiction_id: jurisdictionId || null,
        locality: locality.trim() || null,
        incident_date: incidentDate || null,
        incident_duration: incidentDuration || null,
        reference_number: referenceNumber.trim() || null,
        desired_outcome: desiredOutcome.trim() || null,
      },
    })
  }, [
    boundDraftMeta,
    description,
    desiredOutcome,
    effectiveBridgeUserId,
    incidentDate,
    incidentDuration,
    jurisdictionId,
    locality,
    referenceNumber,
    selectedCategoryId,
    title,
  ])

  useEffect(() => {
    return () => {
      setActiveBoundFormSnapshot(null)
    }
  }, [])

  // Re-resolve category_id cleanly when catalog finishes loading after initial agent prefill
  useEffect(() => {
    if (categories.length === 0 || selectedCategoryId || !selectedCategoryName) return
    const matches = categories.filter(
      (c) => c.category_name.toLowerCase() === selectedCategoryName.trim().toLowerCase(),
    )
    if (matches.length === 1) {
      setSelectedCategoryId(matches[0].category_id)
    }
  }, [categories, selectedCategoryId, selectedCategoryName])

  const applyIncomingDraftPatch = useCallback(
    (resp: DraftFieldPatchResponse) => {
      if (!resp.applied) return
      const next = resp.draft_state
      setBoundDraftMeta({
        sessionId: resp.session_id,
        draftId: resp.draft_id,
        draftVersion: resp.draft_version,
      })
      const nextTitle =
        resp.changed_fields.includes('title') && typeof resp.after_snapshot.title === 'string'
          ? resp.after_snapshot.title
          : title
      const nextDesc =
        resp.changed_fields.includes('description') &&
        typeof resp.after_snapshot.description === 'string'
          ? resp.after_snapshot.description
          : description
      const nextCatId = resp.changed_fields.includes('category_id')
        ? next.category_id || ''
        : selectedCategoryId
      const nextCatName = resp.changed_fields.includes('category_id')
        ? next.category_name || ''
        : selectedCategoryName
      const nextJurId = resp.changed_fields.includes('jurisdiction_id')
        ? next.jurisdiction_id || ''
        : jurisdictionId
      const nextLoc = resp.changed_fields.includes('locality')
        ? next.locality || ''
        : locality
      const nextIncDate = resp.changed_fields.includes('incident_date')
        ? (next.incident_date ?? '')
        : incidentDate
      const nextIncDur = resp.changed_fields.includes('incident_duration')
        ? ((next.incident_duration as IncidentDurationCode | '') ?? '')
        : incidentDuration
      const nextRefNum = resp.changed_fields.includes('reference_number')
        ? (next.reference_number ?? '')
        : referenceNumber
      const nextOutcome = resp.changed_fields.includes('desired_outcome')
        ? (next.desired_outcome ?? '')
        : desiredOutcome

      for (const field of resp.changed_fields) {
        if (field === 'title' && typeof resp.after_snapshot.title === 'string') {
          setTitle(resp.after_snapshot.title)
        } else if (field === 'description' && typeof resp.after_snapshot.description === 'string') {
          setDescription(resp.after_snapshot.description)
        } else if (field === 'category_id') {
          setSelectedCategoryId(next.category_id || '')
          setSelectedCategoryName(next.category_name || '')
          setConfirmedRouting(false)
        } else if (field === 'jurisdiction_id') {
          setJurisdictionId(next.jurisdiction_id || '')
        } else if (field === 'locality') {
          setLocality(next.locality || '')
        } else if (field === 'incident_date') {
          setIncidentDate(next.incident_date ?? '')
        } else if (field === 'incident_duration') {
          setIncidentDuration((next.incident_duration as IncidentDurationCode | '') ?? '')
        } else if (field === 'reference_number') {
          setReferenceNumber(next.reference_number ?? '')
        } else if (field === 'desired_outcome') {
          setDesiredOutcome(next.desired_outcome ?? '')
        }
      }
      // Keep sessionStorage prefill draft synced so navigating away/back or reload keeps the exact patched fields + version
      const existingPrefill = peekAgentPrefillDraft(effectiveBridgeUserId)
      if (existingPrefill && typeof window !== 'undefined') {
        const updatedPrefill: AgentFilledGrievanceDraft = {
          ...existingPrefill,
          sessionId: resp.session_id,
          draftId: resp.draft_id,
          draftVersion: resp.draft_version,
          title: nextTitle,
          description: nextDesc,
          categoryId: nextCatId,
          categoryName: nextCatName,
          jurisdictionId: nextJurId,
          locality: nextLoc,
          incidentDate: nextIncDate || undefined,
          incidentDuration: nextIncDur || undefined,
          referenceNumber: nextRefNum || undefined,
          desiredOutcome: nextOutcome || undefined,
        }
        const scopeKey = effectiveBridgeUserId ? `user:${effectiveBridgeUserId}` : '__anon__'
        try {
          window.sessionStorage.setItem(
            scopeKey === '__anon__'
              ? 'loksuno_sahayak_prefill_v1'
              : `loksuno_sahayak_prefill_v1:${scopeKey}`,
            JSON.stringify(updatedPrefill),
          )
        } catch {
          // ignore quota error
        }
      }
      hasUserEditedRef.current = true
      setLastPatchPreview({
        patchId: resp.patch_id,
        changedFields: resp.changed_fields,
        beforeSnapshot: resp.before_snapshot,
        afterSnapshot: resp.after_snapshot,
      })
      setPendingPatchConfirm(null)
      setPatchStatusMsg(null)
      setDraftAnnouncement(
        `Updated ${resp.changed_fields.join(', ')} on draft version ${resp.draft_version}.`,
      )
    },
    [
      description,
      desiredOutcome,
      effectiveBridgeUserId,
      incidentDate,
      incidentDuration,
      jurisdictionId,
      locality,
      referenceNumber,
      selectedCategoryId,
      selectedCategoryName,
      title,
    ],
  )

  const applyBoundDraftPatch = useCallback(
    async (fields: Record<string, string | null>, confirmSensitive = false) => {
      if (!boundDraftMeta) return
      setPatchStatusMsg(null)
      try {
        const token = await getCurrentAccessToken()
        const resp = await patchSupportDraft(
          boundDraftMeta.sessionId,
          boundDraftMeta.draftId,
          {
            expected_version: boundDraftMeta.draftVersion,
            source: 'sahayak_instruction',
            fields,
            confirm_sensitive_change: confirmSensitive,
          },
          token,
          null,
        )
        if (resp.validation_errors.length > 0) {
          setPatchStatusMsg(resp.validation_errors.join(' '))
          return
        }
        if (resp.requires_confirmation) {
          setPendingPatchConfirm({
            fields,
            reasons: resp.confirmation_reasons,
            beforeSnapshot: resp.before_snapshot,
            afterSnapshot: resp.after_snapshot,
          })
          return
        }
        applyIncomingDraftPatch(resp)
        if (typeof window !== 'undefined') {
          window.dispatchEvent(
            new CustomEvent('loksuno:draft-form-synced', {
              detail: {
                session_id: resp.session_id,
                draft_id: resp.draft_id,
                draft_version: resp.draft_version,
                title:
                  typeof resp.after_snapshot.title === 'string'
                    ? resp.after_snapshot.title
                    : null,
                description:
                  typeof resp.after_snapshot.description === 'string'
                    ? resp.after_snapshot.description
                    : null,
                changed_fields: resp.changed_fields,
              },
            }),
          )
        }
      } catch (err) {
        const msg = err instanceof Error ? err.message : 'Could not update draft.'
        setPatchStatusMsg(msg)
      }
    },
    [applyIncomingDraftPatch, boundDraftMeta],
  )

  useEffect(() => {
    if (typeof window === 'undefined') return
    const onPatched = (ev: Event) => {
      const detail = (ev as CustomEvent<DraftFieldPatchResponse>).detail
      if (!detail || !boundDraftMeta) return
      if (detail.session_id !== boundDraftMeta.sessionId) return
      if (detail.draft_id !== boundDraftMeta.draftId) return
      applyIncomingDraftPatch(detail)
    }
    const onConfirmNeeded = (ev: Event) => {
      const detail = (ev as CustomEvent<DraftFieldPatchResponse>).detail
      if (!detail || !boundDraftMeta) return
      if (detail.session_id !== boundDraftMeta.sessionId) return
      if (detail.draft_id !== boundDraftMeta.draftId) return
      const pendingFields: Record<string, string | null> = {}
      for (const k of detail.changed_fields) {
        pendingFields[k] = detail.after_snapshot[k] ?? null
      }
      setPendingPatchConfirm({
        fields: pendingFields,
        reasons: detail.confirmation_reasons,
        beforeSnapshot: detail.before_snapshot,
        afterSnapshot: detail.after_snapshot,
      })
    }
    window.addEventListener(DRAFT_PATCHED_EVENT, onPatched)
    window.addEventListener(DRAFT_PATCH_CONFIRM_EVENT, onConfirmNeeded)
    return () => {
      window.removeEventListener(DRAFT_PATCHED_EVENT, onPatched)
      window.removeEventListener(DRAFT_PATCH_CONFIRM_EVENT, onConfirmNeeded)
    }
  }, [applyIncomingDraftPatch, boundDraftMeta])

  const geolocation = useBrowserGeolocation()
  const { applyAgentGpsLocation } = geolocation
  useEffect(() => {
    applyGpsRef.current = applyAgentGpsLocation
  }, [applyAgentGpsLocation])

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

      const resolvedJurisdictionId =
        matchedJurisdiction?.id ??
        (/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(
          draft.jurisdictionId,
        )
          ? draft.jurisdictionId
          : '')

      const sanitizedLocality = sanitizeLocalityText(draft.locality)
      if (draft.sessionId && draft.draftId && typeof draft.draftVersion === 'number') {
        setBoundDraftMeta({
          sessionId: draft.sessionId,
          draftId: draft.draftId,
          draftVersion: draft.draftVersion,
        })
      }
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
      if (
        draft.incidentDate ||
        draft.incidentDuration ||
        draft.referenceNumber ||
        draft.desiredOutcome
      ) {
        setShowOptionalDetails(true)
      }
      setAgentPrefilledLocationMissing(!sanitizedLocality)
      setConfirmedRouting(Boolean(resolvedCategoryId && draft.confirmedRouting))
      setErrorMessage(null)
      setInvalidField(null)

      const step1Complete =
        draft.title.trim().length >= 5 &&
        Boolean(resolvedCategoryId) &&
        draft.description.trim().length >= 15
      const step2Complete = Boolean(resolvedJurisdictionId) && sanitizedLocality.trim().length >= 2
      if (step1Complete && step2Complete) {
        setActiveStep(4)
      } else if (step1Complete) {
        setActiveStep(2)
      } else {
        setActiveStep(1)
      }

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

  const validateStep = (step: 1 | 2 | 3): boolean => {
    setErrorMessage(null)
    setInvalidField(null)

    if (step === 1) {
      const cleanTitle = title.trim()
      const cleanDesc = description.trim()
      if (cleanTitle.length < 5) {
        setErrorMessage(t('newGrievance.validationTitleLength'))
        setInvalidField('title')
        titleRef.current?.focus()
        return false
      }
      if (!selectedCategoryName) {
        setErrorMessage(t('newGrievance.validationCategory'))
        setInvalidField('category')
        categoryRef.current?.focus()
        return false
      }
      if (!selectedEntry) {
        setErrorMessage(t('newGrievance.validationCategory'))
        setInvalidField('subcategory')
        subcategoryRef.current?.focus()
        return false
      }
      if (cleanDesc.length < 15) {
        setErrorMessage(t('newGrievance.validationDescriptionLength'))
        setInvalidField('description')
        descriptionRef.current?.focus()
        return false
      }
      return true
    }

    if (step === 2) {
      const cleanLocality = locality.trim()
      if (!jurisdictionId) {
        setErrorMessage(t('newGrievance.validationTaluka'))
        setInvalidField('taluka')
        talukaRef.current?.focus()
        return false
      }
      if (cleanLocality.length < 2) {
        setErrorMessage(t('newGrievance.validationLocality'))
        setInvalidField('locality')
        localityRef.current?.focus()
        return false
      }
      if (geolocation.state.status === 'pin_unconfirmed') {
        setErrorMessage(t('newGrievance.validationConfirmPin'))
        setInvalidField('locationPin')
        locationConfirmRef.current?.focus()
        return false
      }
      return true
    }

    if (incidentDate && (incidentDate < '1950-01-01' || incidentDate > todayIst)) {
      setShowOptionalDetails(true)
      setErrorMessage(t('newGrievance.validationIncidentDateFuture'))
      setInvalidField('incidentDate')
      incidentDateRef.current?.focus()
      return false
    }
    return true
  }

  const isStepValid = (step: 1 | 2 | 3): boolean => {
    if (step === 1) {
      return (
        title.trim().length >= 5 &&
        Boolean(selectedCategoryName) &&
        Boolean(selectedEntry) &&
        description.trim().length >= 15
      )
    }
    if (step === 2) {
      return (
        Boolean(jurisdictionId) &&
        locality.trim().length >= 2 &&
        geolocation.state.status !== 'pin_unconfirmed'
      )
    }
    return !incidentDate || (incidentDate >= '1950-01-01' && incidentDate <= todayIst)
  }

  const jumpToStep = (step: 1 | 2 | 3 | 4) => {
    // Allow free back-navigation; validate prerequisites sequentially when advancing forward.
    if (step > activeStep) {
      for (let s = 1; s < step; s++) {
        const prereq = s as 1 | 2 | 3
        if (!validateStep(prereq)) {
          setActiveStep(prereq)
          return
        }
      }
    }
    if (
      step === 3 &&
      (incidentDate || incidentDuration || referenceNumber.trim() || desiredOutcome.trim())
    ) {
      setShowOptionalDetails(true)
    }
    setActiveStep(step)
    setErrorMessage(null)
    setInvalidField(null)
    window.setTimeout(() => {
      if (step === 1) titleRef.current?.focus()
      else if (step === 2) talukaRef.current?.focus()
      else if (step === 3) incidentDateRef.current?.focus()
      else confirmRef.current?.focus()
    }, 0)
  }

  const handleContinueStep = (nextStep: 2 | 3 | 4) => {
    const current = (nextStep - 1) as 1 | 2 | 3
    if (!validateStep(current)) return
    setErrorMessage(null)
    setInvalidField(null)
    if (
      nextStep === 3 &&
      (incidentDate || incidentDuration || referenceNumber.trim() || desiredOutcome.trim())
    ) {
      setShowOptionalDetails(true)
    }
    setActiveStep(nextStep)
    window.setTimeout(() => {
      if (nextStep === 2) talukaRef.current?.focus()
      else if (nextStep === 3) incidentDateRef.current?.focus()
      else confirmRef.current?.focus()
    }, 0)
  }

  const handleSaveAndExit = async () => {
    if (citizenUserId && hasUserEditedRef.current && !submittedRef.current) {
      const filesToPersist = stagedEvidence.map((item) => item.file)
      const attRes = filesToPersist.length > 0 ? await saveAttachments(filesToPersist) : null
      await saveNow({
        ...latestFieldsRef.current,
        offlineState: 'incomplete_offline',
        draftSource: restoredChatNotes.length > 0 ? 'chat+form' : 'form',
        ...(restoredChatNotes.length > 0 ? { pendingChatMessages: restoredChatNotes } : {}),
        locationPin: buildCurrentLocationPin(),
        ...(attRes
          ? {
              attachmentMetas: attRes.metas,
              attachmentsPersisted: attRes.backend === 'indexeddb',
            }
          : {}),
      })
    }
    onCancel()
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
    if (isSubmitting || submittingRef.current) return
    setErrorMessage(null)
    setInvalidField(null)

    if (!validateStep(1)) {
      setActiveStep(1)
      return
    }
    if (!validateStep(2)) {
      setActiveStep(2)
      return
    }
    if (!validateStep(3)) {
      setActiveStep(3)
      return
    }
    if (!confirmedRouting) {
      setErrorMessage(t('newGrievance.validationConfirm'))
      setInvalidField('confirm')
      confirmRef.current?.focus()
      return
    }
    if (!selectedEntry) {
      setActiveStep(1)
      return
    }
    const cleanTitle = title.trim()
    const cleanDesc = description.trim()
    const cleanLocality = locality.trim()

    const locationPayload = buildGrievanceLocationSubmission(geolocation.state)
    const cleanRefNumber = referenceNumber.trim()
    const cleanDesiredOutcome = desiredOutcome.trim()

    const payloadBody = {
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
    }
    const payloadSig = JSON.stringify(payloadBody)
    const queueDraftForLaterSync = async (idempotencyKey: string) => {
      if (!citizenUserId) {
        setErrorMessage('Sign in is required to queue an offline draft for sending.')
        return
      }
      const filesToPersist = stagedEvidence.map((item) => item.file)
      const attRes =
        filesToPersist.length > 0
          ? await saveAttachments(filesToPersist)
          : { persistedCount: 0, metas: [], skippedReasons: [], backend: 'indexeddb' as const }
      const saved = await saveNow({
        ...latestFieldsRef.current,
        title: cleanTitle,
        categoryId: selectedEntry.category_id,
        categoryName: selectedEntry.category_name,
        description: cleanDesc,
        jurisdictionId,
        locality: cleanLocality,
        incidentDate,
        incidentDuration,
        referenceNumber: cleanRefNumber,
        desiredOutcome: cleanDesiredOutcome,
        draftSource: restoredChatNotes.length > 0 ? 'chat+form' : 'form',
        offlineState: 'queued_for_sync',
        confirmedRouting: true,
        idempotencyKey,
        lastError: null,
        ...(restoredChatNotes.length > 0 ? { pendingChatMessages: restoredChatNotes } : {}),
        locationPin: buildCurrentLocationPin(),
        ...(attRes.metas.length > 0
          ? {
              attachmentMetas: attRes.metas,
              attachmentsPersisted: attRes.backend === 'indexeddb',
            }
          : {}),
      })
      if (saved) {
        submittedRef.current = true
        const skipNote =
          attRes.skippedReasons.length > 0
            ? ` Note: ${attRes.skippedReasons.join('; ')}.`
            : ''
        setQueuedOfflineMsg(
          `Saved and queued on this device (${saved.storageBackend === 'localstorage_fallback' ? 'text only' : `${attRes.persistedCount} attachment(s) saved`}). It will send automatically with duplicate protection when you are back online.${skipNote}`,
        )
        setDraftAnnouncement('Draft saved offline and queued to send when online.')
      } else {
        setErrorMessage('Could not save your draft locally in this browser. Please check storage permissions.')
      }
    }

    const activeIdempotencyKey =
      submitIdempotencyKeyRef.current && submitPayloadSigRef.current === payloadSig
        ? submitIdempotencyKeyRef.current
        : generateDraftIdempotencyKey()
    submitIdempotencyKeyRef.current = activeIdempotencyKey
    submitPayloadSigRef.current = payloadSig

    if (!connectivity.isOnline) {
      await queueDraftForLaterSync(activeIdempotencyKey)
      return
    }

    submittingRef.current = true
    setIsSubmitting(true)
    setQueuedOfflineMsg(null)
    try {
      const created = await createGrievance(payloadBody, activeIdempotencyKey)
      submitIdempotencyKeyRef.current = null
      submitPayloadSigRef.current = null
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
        await new Promise((r) => window.setTimeout(r, 700))
        setSubmitAnim({
          step: 2,
          trackingRef: created.tracking_ref,
          departmentName: created.department_name,
        })
        await new Promise((r) => window.setTimeout(r, 750))
        setSubmitAnim({
          step: 3,
          trackingRef: created.tracking_ref,
          departmentName: created.department_name,
        })
        await new Promise((r) => window.setTimeout(r, 700))
      }

      onCreated({
        ...created,
        attachments: [...(created.attachments ?? []), ...uploadedAttachments],
      })
    } catch (err) {
      if (isLikelyNetworkError(err)) {
        reportNetworkFailure('network_error')
        await queueDraftForLaterSync(activeIdempotencyKey)
        return
      }
      setErrorMessage(
        err instanceof LokSunoApiError
          ? err.message
          : t('newGrievance.submitError'),
      )
    } finally {
      submittingRef.current = false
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
      setStagedEvidence((prev) => {
        const next = [...prev, ...accepted]
        if (citizenUserId) {
          void saveAttachments(next.map((item) => item.file))
        }
        return next
      })
    }
  }

  const handleRemoveStagedFile = (localId: string) => {
    setStagedEvidence((prev) => {
      const next = prev.filter((item) => item.localId !== localId)
      if (citizenUserId) {
        void saveAttachments(next.map((item) => item.file))
      }
      return next
    })
    setEvidenceValidationMsg(null)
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
    <section className="mx-auto w-full max-w-[780px] space-y-6">
      <p role="status" aria-live="polite" className="sr-only">
        {draftAnnouncement}
      </p>

      <div className="flex flex-wrap items-center justify-between gap-2">
        <button
          type="button"
          onClick={onCancel}
          className="inline-flex items-center gap-1.5 text-xs font-medium text-[var(--ls-muted)] hover:text-[var(--ls-ink)]"
        >
          <span aria-hidden="true">←</span>
          <span>{t('nav.dashboard')}</span>
        </button>

        <div className="flex flex-wrap items-center gap-2">
          {boundDraftMeta ? (
            <span className="inline-flex items-center gap-1.5 rounded-md border border-[var(--ls-border)] bg-[var(--ls-surface-subtle)] px-2.5 py-1 font-mono text-[11px] text-[var(--ls-ink-secondary)]">
              <span>Draft bound</span>
              <span className="text-[var(--ls-muted)]">·</span>
              <span>v{boundDraftMeta.draftVersion}</span>
            </span>
          ) : null}
          <button
            type="button"
            onClick={() =>
              requestOpenSahayakOverlay({
                sessionId: boundDraftMeta?.sessionId ?? null,
                draftId: boundDraftMeta?.draftId ?? null,
                draftVersion: boundDraftMeta?.draftVersion ?? null,
                mode: 'dock',
                prompt: boundDraftMeta
                  ? 'Help me update a specific field on this draft without changing the other fields.'
                  : 'Help me fill out this grievance form step by step.',
              })
            }
            className="inline-flex items-center gap-1.5 rounded-lg border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-3 py-1.5 text-xs font-medium text-[var(--ls-ink)] transition-colors hover:border-[var(--ls-brand)] hover:text-[var(--ls-brand)]"
          >
            Ask Sahayak
          </button>
        </div>
      </div>

      {patchStatusMsg ? (
        <div
          role="status"
          aria-live="polite"
          className="rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface-subtle)] px-3.5 py-2.5 text-xs text-[var(--ls-ink)]"
        >
          {patchStatusMsg}
        </div>
      ) : null}

      {queuedOfflineMsg ? (
        <div
          role="status"
          aria-live="polite"
          className="space-y-2 rounded-lg border border-[var(--ls-state-info-border)] bg-[var(--ls-state-info-bg)] px-4 py-3 text-xs text-[var(--ls-state-info-fg)]"
        >
          <p className="font-medium">Draft queued for sending when online</p>
          <p>{queuedOfflineMsg}</p>
          <div className="flex flex-wrap gap-2">
            <button
              type="button"
              onClick={onCancel}
              className="rounded-md border border-[var(--ls-state-info-border)] bg-[var(--ls-surface)] px-3 py-1.5 text-xs font-medium text-[var(--ls-state-info-fg)] hover:bg-[var(--ls-state-info-bg)]"
            >
              Back to Home
            </button>
          </div>
        </div>
      ) : null}

      {restoredChatNotes.length > 0 ? (
        <section
          aria-label="Saved offline chat notes"
          className="space-y-2 rounded-lg border border-[var(--ls-state-warning-border)] bg-[var(--ls-state-warning-bg)] px-4 py-3 text-xs text-[var(--ls-state-warning-fg)]"
        >
          <div className="flex items-center justify-between gap-2">
            <p className="font-medium">
              Saved from chat while offline ({restoredChatNotes.length})
            </p>
            <button
              type="button"
              onClick={() => setRestoredChatNotes([])}
              className="text-xs underline hover:text-[var(--ls-state-warning-fg)]"
            >
              Dismiss notes
            </button>
          </div>
          <ul className="space-y-1">
            {restoredChatNotes.slice(-5).map((note) => (
              <li key={note.id} className="rounded border border-[var(--ls-state-warning-border)]/80 bg-[var(--ls-surface)] px-2.5 py-1.5 text-[var(--ls-ink)]">
                {note.text}
              </li>
            ))}
          </ul>
        </section>
      ) : null}

      {pendingPatchConfirm ? (
        <div
          role="region"
          aria-label="Confirm sensitive draft update"
          className="space-y-2.5 rounded-lg border border-[var(--ls-state-warning-border)] bg-[var(--ls-state-warning-bg)] p-4 text-xs text-[var(--ls-state-warning-fg)]"
        >
          <p className="font-semibold">Confirm requested change</p>
          <ul className="list-disc space-y-1 pl-4">
            {pendingPatchConfirm.reasons.map((r) => (
              <li key={r}>{r}</li>
            ))}
          </ul>
          <div className="space-y-1 rounded border border-[var(--ls-state-warning-border)] bg-[var(--ls-surface)] p-2.5 font-mono text-[11px] text-[var(--ls-ink-secondary)]">
            {Object.keys(pendingPatchConfirm.fields).map((key) => (
              <div key={key} className="flex flex-wrap gap-1.5">
                <span className="font-semibold">{key}:</span>
                <span className="line-through text-[var(--ls-muted)]">
                  {pendingPatchConfirm.beforeSnapshot[key] ?? '(empty)'}
                </span>
                <span aria-hidden="true">→</span>
                <span className="text-[var(--ls-heading)]">
                  {pendingPatchConfirm.afterSnapshot[key] ?? '(empty)'}
                </span>
              </div>
            ))}
          </div>
          <div className="flex gap-2">
            <button
              type="button"
              onClick={() => void applyBoundDraftPatch(pendingPatchConfirm.fields, true)}
              className="rounded-md bg-[var(--ls-brand)] px-3 py-1.5 text-xs font-medium text-[var(--ls-on-brand)] hover:bg-[var(--ls-brand-hover)]"
            >
              Confirm change
            </button>
            <button
              type="button"
              onClick={() => setPendingPatchConfirm(null)}
              className="rounded-md border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-3 py-1.5 text-xs font-medium text-[var(--ls-ink-secondary)] hover:bg-[var(--ls-surface-subtle)]"
            >
              Cancel
            </button>
          </div>
        </div>
      ) : null}

      {lastPatchPreview && lastPatchPreview.changedFields.length > 0 ? (
        <div
          role="status"
          aria-live="polite"
          className="space-y-2 rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface)] px-4 py-3 text-xs text-[var(--ls-ink)]"
        >
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span className="font-medium text-[var(--ls-heading)]">
              Updated {lastPatchPreview.changedFields.join(', ')} (other fields and attachments preserved)
            </span>
            <div className="flex items-center gap-2">
              <button
                type="button"
                onClick={() => {
                  const revert: Record<string, string | null> = {}
                  for (const key of lastPatchPreview.changedFields) {
                    revert[key] = lastPatchPreview.beforeSnapshot[key] ?? null
                  }
                  void applyBoundDraftPatch(revert, true)
                }}
                className="font-medium text-[var(--ls-brand)] underline"
              >
                Undo
              </button>
              <button
                type="button"
                onClick={() => setLastPatchPreview(null)}
                className="text-[var(--ls-muted)] hover:text-[var(--ls-ink)]"
              >
                Dismiss
              </button>
            </div>
          </div>
        </div>
      ) : null}

      {agentPrefilledApplied ? (
        <div
          role="status"
          className="mt-4 space-y-1 rounded-md border border-[var(--ls-state-success-border)] bg-[var(--ls-state-success-bg)] px-3.5 py-2.5 text-xs font-medium text-[var(--ls-state-success-fg)]"
        >
          <p>{t('newGrievance.agentPrefilledNotice')}</p>
          {agentPrefilledLocationMissing && !locality.trim() ? (
            <p className="font-semibold text-[var(--ls-state-warning-fg)]">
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
          className="mt-5 space-y-4 rounded-lg border border-[var(--ls-state-warning-border)] bg-[#FFFDF7] p-5"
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
                className="flex flex-wrap items-center justify-between gap-2 rounded border border-[var(--ls-border)] bg-[var(--ls-surface)] px-3 py-2"
              >
                <span translate="no" className="notranslate font-medium text-[var(--ls-ink)]">
                  {item.file.name}
                </span>
                <span
                  className={
                    item.status === 'uploaded'
                      ? 'font-semibold text-[#166534]'
                      : 'font-semibold text-[var(--ls-state-danger-fg)]'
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
                className="rounded-md bg-[var(--ls-brand)] px-4 py-2 text-sm font-semibold text-[var(--ls-on-brand)] hover:bg-[var(--ls-brand-hover)] disabled:opacity-50"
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
              className="rounded-md border border-[var(--ls-border)] bg-[var(--ls-surface)] px-4 py-2 text-sm font-medium text-[var(--ls-ink)] hover:bg-[var(--ls-surface-paper)]"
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
          <div className="h-10 w-40 rounded-md bg-[var(--ls-heading)]/15" />
          <span className="sr-only">{t('newGrievance.loadingCatalog')}</span>
        </div>
      ) : (
        <form onSubmit={(e) => void handleSubmit(e)} className="space-y-6" noValidate>
          {catalogError ? (
            <div
              role="status"
              aria-live="polite"
              className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-[var(--ls-state-warning-border)] bg-[var(--ls-state-warning-bg)] px-4 py-2.5 text-xs text-[var(--ls-state-warning-fg)]"
            >
              <span>{catalogError}</span>
              <button
                type="button"
                onClick={onRetryCatalog}
                className="rounded-md border border-[var(--ls-state-warning-border)] bg-[var(--ls-surface)] px-3 py-1 text-xs font-medium text-[var(--ls-state-warning-fg)] hover:bg-[var(--ls-state-warning-bg)]"
              >
                {t('common.retry')}
              </button>
            </div>
          ) : null}
          <nav
            aria-label={t('newGrievance.stepsNavAriaLabel')}
            className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--ls-divider)] pb-4"
          >
            {(
              [
                [1, t('newGrievance.step1Short')],
                [2, t('newGrievance.step2Short')],
                [3, t('newGrievance.step3Short')],
                [4, t('newGrievance.step4Short')],
              ] as const
            ).map(([stepNum, label]) => {
              const isCurrent = activeStep === stepNum
              const isCompleted =
                activeStep > stepNum && (stepNum === 4 ? false : isStepValid(stepNum))
              return (
                <button
                  key={stepNum}
                  type="button"
                  aria-current={isCurrent ? 'step' : undefined}
                  onClick={() => jumpToStep(stepNum)}
                  className={`flex items-center gap-2 rounded-lg px-2.5 py-1.5 text-left text-xs transition ${
                    isCurrent
                      ? 'font-semibold text-[var(--ls-ink)]'
                      : 'font-medium text-[var(--ls-muted)] hover:text-[var(--ls-ink)]'
                  }`}
                >
                  <span
                    className={`inline-flex h-6 w-6 shrink-0 items-center justify-center rounded-full text-[11px] font-semibold ${
                      isCompleted
                        ? 'bg-[var(--ls-state-success-bg)] text-[var(--ls-state-success-fg)]'
                        : isCurrent
                          ? 'bg-[var(--ls-brand)] text-[var(--ls-on-brand)]'
                          : 'border border-[var(--ls-divider)] bg-[var(--ls-surface)] text-[var(--ls-muted)]'
                    }`}
                  >
                    {isCompleted ? '✓' : stepNum}
                  </span>{' '}
                  <span className="truncate">{label}</span>
                </button>
              )
            })}
          </nav>

          {errorMessage ? (
            <p
              id={errorAlertId}
              role="alert"
              className="rounded-xl border border-[var(--ls-state-danger-border)] bg-[var(--ls-state-danger-bg)] px-4 py-3 text-xs text-[var(--ls-state-danger-fg)]"
            >
              {errorMessage}
            </p>
          ) : null}

          {activeStep === 1 ? (
          <section
            ref={section1Ref}
            aria-label={t('newGrievance.step1Heading')}
            className="space-y-5"
          >
            <h1 className="ls-serif text-2xl font-bold tracking-tight text-[var(--ls-ink)] sm:text-[28px]">
              {t('newGrievance.step1Heading')}
            </h1>
            <div>
              <label htmlFor={titleId} className="block text-sm font-medium text-[var(--ls-ink)]">
              {t('newGrievance.complaintTitleLabel')}{' '}
              <span aria-hidden="true" className="text-[var(--ls-state-danger-fg)]">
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
              className="notranslate mt-1.5 w-full rounded-lg border border-[var(--ls-divider)] bg-[var(--ls-surface)] px-3.5 py-2.5 text-sm text-[var(--ls-ink)] focus:border-[var(--ls-brand)] focus:outline-none focus:ring-2 focus:ring-[var(--ls-brand)]/20"
            />
          </div>

          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
            <div>
              <label htmlFor={categoryId} className="block text-sm font-medium text-[var(--ls-ink)]">
                {t('newGrievance.categoryLabel')}{' '}
                <span aria-hidden="true" className="text-[var(--ls-state-danger-fg)]">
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
                className="mt-1.5 w-full rounded-lg border border-[var(--ls-divider)] bg-[var(--ls-surface)] px-3.5 py-2.5 text-sm text-[var(--ls-ink)] focus:border-[var(--ls-brand)] focus:outline-none focus:ring-2 focus:ring-[var(--ls-brand)]/20"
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
                <span aria-hidden="true" className="text-[var(--ls-state-danger-fg)]">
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
                className="mt-1.5 w-full rounded-lg border border-[var(--ls-divider)] bg-[var(--ls-surface)] px-3.5 py-2.5 text-sm text-[var(--ls-ink)] disabled:bg-[var(--ls-surface-paper)] disabled:text-[var(--ls-muted)] focus:border-[var(--ls-brand)] focus:outline-none focus:ring-2 focus:ring-[var(--ls-brand)]/20"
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
              <span aria-hidden="true" className="text-[var(--ls-state-danger-fg)]">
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
              className="notranslate mt-1.5 w-full rounded-lg border border-[var(--ls-divider)] bg-[var(--ls-surface)] px-3.5 py-2.5 text-sm text-[var(--ls-ink)] focus:border-[var(--ls-brand)] focus:outline-none focus:ring-2 focus:ring-[var(--ls-brand)]/20"
            />
            </div>

            <div>
              <button
                type="button"
                onClick={() =>
                  requestOpenSahayakOverlay({
                    sessionId: boundDraftMeta?.sessionId ?? null,
                    draftId: boundDraftMeta?.draftId ?? null,
                    draftVersion: boundDraftMeta?.draftVersion ?? null,
                    mode: 'dock',
                    prompt: boundDraftMeta
                      ? 'Help me update a specific field on this draft without changing the other fields.'
                      : 'Help me fill out this grievance form step by step.',
                  })
                }
                className="inline-flex items-center gap-1.5 text-xs font-medium text-[var(--ls-brand)] hover:underline"
              >
                <span aria-hidden="true">✦</span>
                <span>{t('newGrievance.askSahayakHelp')}</span>
              </button>
            </div>
          </section>
          ) : null}

          {activeStep === 2 ? (
          <section
            ref={section2Ref}
            aria-label={t('newGrievance.step2Heading')}
            className="space-y-5"
          >
            <div className="flex flex-wrap items-start justify-between gap-2">
              <div>
                <h1 className="ls-serif text-2xl font-bold tracking-tight text-[var(--ls-ink)] sm:text-[28px]">
                  {t('newGrievance.step2Heading')}
                </h1>
                <p className="mt-1 text-xs text-[var(--ls-muted)]">
                  {t('newGrievance.step2Subtitle')}
                </p>
              </div>
              {hasSavedHomeLocation ? (
                <button
                  type="button"
                  data-support-target="citizen.grievance_saved_location"
                  onClick={handleUseSavedHomeLocation}
                  className="rounded-lg border border-[var(--ls-brand)]/40 bg-[var(--ls-surface)] px-3 py-1.5 text-xs font-semibold text-[var(--ls-brand)] hover:bg-[var(--ls-surface-subtle)]"
                >
                  {t('newGrievance.useSavedHomeLocation')}
                </button>
              ) : null}
            </div>

            {hasSavedHomeLocation ? (
              <p className="rounded-lg border border-[var(--ls-divider)] bg-[var(--ls-surface)] px-3.5 py-2 text-xs text-[var(--ls-muted)]">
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
                <span aria-hidden="true" className="text-[var(--ls-state-danger-fg)]">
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
                className="mt-1.5 w-full rounded-lg border border-[var(--ls-divider)] bg-[var(--ls-surface)] px-3.5 py-2.5 text-sm text-[var(--ls-ink)] focus:border-[var(--ls-brand)] focus:outline-none focus:ring-2 focus:ring-[var(--ls-brand)]/20"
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
                <span aria-hidden="true" className="text-[var(--ls-state-danger-fg)]">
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
                className="notranslate mt-1.5 w-full rounded-lg border border-[var(--ls-divider)] bg-[var(--ls-surface)] px-3.5 py-2.5 text-sm text-[var(--ls-ink)] focus:border-[var(--ls-brand)] focus:outline-none focus:ring-2 focus:ring-[var(--ls-brand)]/20"
              />
            </div>
          </div>

          <LocationPicker
            ref={locationConfirmRef}
            geolocation={geolocation}
            categories={categories}
            validationError={invalidField === 'locationPin' ? errorMessage : null}
            askForPin={!selectedEntry?.sensitive}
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
              className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-[var(--ls-state-warning-border)] bg-[#FFF8E6] px-4 py-3 text-xs text-[var(--ls-ink)]"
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
                  className="rounded-lg border border-[var(--ls-brand)] bg-[var(--ls-surface)] px-2.5 py-1 text-xs font-semibold text-[var(--ls-brand)] hover:bg-[var(--ls-surface-subtle)]"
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
                  className="rounded-lg border border-[var(--ls-divider)] bg-[var(--ls-surface)] px-2.5 py-1 text-xs font-medium text-[var(--ls-muted)] hover:bg-[var(--ls-surface-subtle)]"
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
          ) : null}

          {activeStep === 3 ? (
          <section
            ref={section3Ref}
            data-support-target="citizen.grievance_details_optional"
            aria-label={t('newGrievance.step3Heading')}
            className="space-y-5"
          >
            <div>
              <h1 className="ls-serif text-2xl font-bold tracking-tight text-[var(--ls-ink)] sm:text-[28px]">
                {t('newGrievance.step3Heading')}
              </h1>
              <p className="mt-1 text-xs text-[var(--ls-muted)]">
                {t('newGrievance.step3Subtitle')}
              </p>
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

            <div className="border-t border-[var(--ls-divider)] pt-4">
              <button
                type="button"
                aria-expanded={showOptionalDetails}
                onClick={() => setShowOptionalDetails((prev) => !prev)}
                className="flex w-full items-center justify-between text-left text-sm font-semibold text-[var(--ls-ink)]"
              >
                <span>{t('newGrievance.additionalInformation')}</span>
                <span className="text-xs font-normal text-[var(--ls-muted)]">
                  {t('profile.optionalTag')} {showOptionalDetails ? '▴' : '▾'}
                </span>
              </button>

              {showOptionalDetails ? (
              <div className="mt-4 space-y-4">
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
                  className="mt-1.5 w-full rounded-lg border border-[var(--ls-divider)] bg-[var(--ls-surface)] px-3.5 py-2 text-sm text-[var(--ls-ink)] focus:border-[var(--ls-brand)] focus:outline-none focus:ring-2 focus:ring-[var(--ls-brand)]/20"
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
                  className="mt-1.5 w-full rounded-lg border border-[var(--ls-divider)] bg-[var(--ls-surface)] px-3.5 py-2 text-sm text-[var(--ls-ink)] focus:border-[var(--ls-brand)] focus:outline-none focus:ring-2 focus:ring-[var(--ls-brand)]/20"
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
                className="notranslate mt-1.5 w-full rounded-lg border border-[var(--ls-divider)] bg-[var(--ls-surface)] px-3.5 py-2 text-sm text-[var(--ls-ink)] focus:border-[var(--ls-brand)] focus:outline-none focus:ring-2 focus:ring-[var(--ls-brand)]/20"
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
                className="notranslate mt-1.5 w-full rounded-lg border border-[var(--ls-divider)] bg-[var(--ls-surface)] px-3.5 py-2 text-sm text-[var(--ls-ink)] focus:border-[var(--ls-brand)] focus:outline-none focus:ring-2 focus:ring-[var(--ls-brand)]/20"
              />
            </div>
              </div>
              ) : null}
            </div>
          </section>
          ) : null}

          {activeStep === 4 ? (
          <section
            ref={section4Ref}
            aria-label={t('newGrievance.step4Heading')}
            className="space-y-5"
          >
            <h1 className="ls-serif text-2xl font-bold tracking-tight text-[var(--ls-ink)] sm:text-[28px]">
              {t('newGrievance.step4Heading')}
            </h1>

            <dl className="divide-y divide-[var(--ls-divider)] rounded-xl border border-[var(--ls-divider)] bg-[var(--ls-surface)] px-5">
              <div className="flex items-start justify-between gap-4 py-3.5">
                <div className="min-w-0">
                  <dt className="text-xs text-[var(--ls-muted)]">
                    {t('newGrievance.complaintTitleLabel')}
                  </dt>
                  <dd translate="no" className="notranslate mt-0.5 text-sm font-semibold text-[var(--ls-ink)]">
                    {title.trim() || '-'}
                  </dd>
                </div>
                <button
                  type="button"
                  onClick={() => jumpToStep(1)}
                  className="shrink-0 text-xs font-medium text-[var(--ls-brand)] hover:underline"
                >
                  {t('newGrievance.editIssueButton')}
                </button>
              </div>

              <div className="flex items-start justify-between gap-4 py-3.5">
                <div className="min-w-0">
                  <dt className="text-xs text-[var(--ls-muted)]">
                    {t('grievanceDetail.responsibleDepartment')}
                  </dt>
                  <dd translate="no" className="notranslate mt-0.5 text-sm font-medium text-[var(--ls-ink)]">
                    {selectedEntry
                      ? `${resolveCategoryLabel(selectedEntry.category_id, selectedEntry.category_name, nativeLanguage)} / ${resolveSubcategoryLabel(selectedEntry.category_id, selectedEntry.subcategory, nativeLanguage)} · ${selectedEntry.responsible_department_name}`
                      : catalogLoading && selectedCategoryId
                        ? 'Loading responsible department...'
                        : '-'}
                  </dd>
                </div>
                <button
                  type="button"
                  onClick={() => jumpToStep(1)}
                  className="shrink-0 text-xs font-medium text-[var(--ls-brand)] hover:underline"
                >
                  Edit
                </button>
              </div>

              <div className="flex items-start justify-between gap-4 py-3.5">
                <div className="min-w-0">
                  <dt className="text-xs text-[var(--ls-muted)]">
                    {t('newGrievance.descriptionLabel')}
                  </dt>
                  <dd translate="no" className="notranslate mt-0.5 whitespace-pre-wrap text-sm text-[var(--ls-ink)]">
                    {description.trim() || '-'}
                  </dd>
                </div>
                <button
                  type="button"
                  onClick={() => jumpToStep(1)}
                  className="shrink-0 text-xs font-medium text-[var(--ls-brand)] hover:underline"
                >
                  Edit
                </button>
              </div>

              <div className="flex items-start justify-between gap-4 py-3.5">
                <div className="min-w-0">
                  <dt className="text-xs text-[var(--ls-muted)]">
                    {t('grievanceDetail.talukaLocality')}
                  </dt>
                  <dd translate="no" className="notranslate mt-0.5 text-sm font-medium text-[var(--ls-ink)]">
                    {[
                      locality.trim(),
                      selectedJurisdiction
                        ? resolveJurisdictionLabel(selectedJurisdiction, nativeLanguage)
                        : '',
                    ]
                      .filter(Boolean)
                      .join(', ') || '-'}
                    {geolocation.state.status === 'pin_confirmed' && geolocation.state.pinCoords
                      ? ` · ${geolocation.state.pinCoords.lat.toFixed(5)}, ${geolocation.state.pinCoords.lng.toFixed(5)} (Location confirmed)`
                      : ''}
                  </dd>
                </div>
                <button
                  type="button"
                  onClick={() => jumpToStep(2)}
                  className="shrink-0 text-xs font-medium text-[var(--ls-brand)] hover:underline"
                >
                  {t('newGrievance.editLocationButton')}
                </button>
              </div>

              <div className="flex items-start justify-between gap-4 py-3.5">
                <div className="min-w-0">
                  <dt className="text-xs text-[var(--ls-muted)]">
                    {t('newGrievance.reviewEvidenceLabel')}
                  </dt>
                  <dd className="mt-0.5 text-sm text-[var(--ls-ink)]">
                    {stagedEvidence.length > 0
                      ? `${stagedEvidence.map((f) => f.file.name).join(', ')} (${t('newGrievance.reviewEvidenceCount', { count: stagedEvidence.length })})`
                      : t('newGrievance.reviewNoEvidence')}
                  </dd>
                </div>
                <button
                  type="button"
                  onClick={() => jumpToStep(3)}
                  className="shrink-0 text-xs font-medium text-[var(--ls-brand)] hover:underline"
                >
                  {t('newGrievance.editDetailsButton')}
                </button>
              </div>

              {incidentDate || incidentDuration || referenceNumber.trim() || desiredOutcome.trim() ? (
                <div className="flex items-start justify-between gap-4 py-3.5">
                  <div className="min-w-0 space-y-1 text-xs text-[var(--ls-ink)]">
                    <dt className="text-[var(--ls-muted)]">{t('newGrievance.additionalDetails')}</dt>
                    {incidentDate ? <p className="font-mono">Incident date: {incidentDate}</p> : null}
                    {incidentDuration ? (
                      <p>
                        Duration:{' '}
                        {t(`newGrievance.durationOptions.${incidentDuration}` as Parameters<typeof t>[0])}
                      </p>
                    ) : null}
                    {referenceNumber.trim() ? (
                      <p className="font-mono">Reference: {referenceNumber.trim()}</p>
                    ) : null}
                    {desiredOutcome.trim() ? <p>Desired outcome: {desiredOutcome.trim()}</p> : null}
                  </div>
                  <button
                    type="button"
                    onClick={() => {
                      setShowOptionalDetails(true)
                      jumpToStep(3)
                    }}
                    className="shrink-0 text-xs font-medium text-[var(--ls-brand)] hover:underline"
                  >
                    Edit
                  </button>
                </div>
              ) : null}

              {profile ? (
                <div className="py-3.5">
                  <dt className="text-xs text-[var(--ls-muted)]">
                    {t('newGrievance.reviewContactSummaryLabel')}
                  </dt>
                  <dd translate="no" className="notranslate mt-0.5 text-xs text-[var(--ls-ink)]">
                    {[profile.display_name, profile.email, profile.contact_phone]
                      .filter(Boolean)
                      .join(' · ') || '-'}
                  </dd>
                </div>
              ) : null}
            </dl>

            {selectedEntry ? (
              <div className="flex items-start gap-2.5 rounded-xl border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-4 text-xs text-[var(--ls-ink)]">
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
                  className="mt-0.5 h-4 w-4 shrink-0 accent-[var(--ls-brand)]"
                />
                <label htmlFor={confirmId} className="cursor-pointer">
                  <ConfirmRoutingLabel entry={selectedEntry} />
                </label>
              </div>
            ) : null}

            <CivicRightsPanel
              report={{
                title: title.trim(),
                description: description.trim(),
                category_id: selectedEntry?.category_id ?? null,
                category_name: selectedEntry?.category_name ?? null,
                subcategory: selectedEntry?.subcategory ?? null,
                department_name: selectedEntry?.responsible_department_name ?? null,
                taluka_name: selectedJurisdiction?.name ?? null,
                locality: locality.trim() || null,
                sla_days: selectedEntry?.sla_days ?? null,
              }}
            />
          </section>
          ) : null}

          <div className="flex flex-wrap items-center justify-between gap-3 border-t border-[var(--ls-divider)] pt-4">
            <div className="flex flex-wrap items-center gap-2 text-xs text-[var(--ls-muted)]">
              {activeStep > 1 ? (
                <button
                  type="button"
                  onClick={() => jumpToStep((activeStep - 1) as 1 | 2 | 3)}
                  className="rounded-lg border border-[var(--ls-divider)] bg-[var(--ls-surface)] px-3.5 py-2 text-xs font-medium text-[var(--ls-ink)] hover:bg-[var(--ls-hover)]"
                >
                  ← Back
                </button>
              ) : citizenUserId ? (
                <span>
                  {saveState === 'unavailable'
                    ? t('offlineDraft.storageUnavailable')
                    : saveState === 'saving'
                      ? t('offlineDraft.savingLocal')
                      : saveState === 'saved' && lastSavedAt
                        ? t('offlineDraft.savedLocal', { time: formatDateTime(lastSavedAt) })
                        : t('offlineDraft.localOnlyNotice')}
                </span>
              ) : null}

              {citizenUserId && lastSavedAt ? (
                confirmingDiscard ? (
                  <span className="inline-flex items-center gap-1.5">
                    <span>{t('newGrievance.discardDraftQuestion')}</span>
                    <button
                      type="button"
                      onClick={() => {
                        setConfirmingDiscard(false)
                        void handleDiscardActiveDraft()
                      }}
                      className="font-semibold text-[var(--ls-state-danger-fg)] underline"
                    >
                      Confirm discard
                    </button>
                    <button
                      type="button"
                      onClick={() => setConfirmingDiscard(false)}
                      className="text-[var(--ls-ink)] underline"
                    >
                      Keep
                    </button>
                  </span>
                ) : (
                  <button
                    type="button"
                    onClick={() => setConfirmingDiscard(true)}
                    className="font-medium text-[var(--ls-ink)] underline"
                  >
                    {t('offlineDraft.discardButton')}
                  </button>
                )
              ) : null}
            </div>

            <div className="flex flex-wrap items-center gap-3">
              <button
                type="button"
                onClick={() => void handleSaveAndExit()}
                className="text-xs font-medium text-[var(--ls-ink)] hover:text-[var(--ls-brand)] hover:underline"
              >
                Save and exit
              </button>
              {activeStep < 4 ? (
                <button
                  key="step-continue-btn"
                  type="button"
                  onClick={() => handleContinueStep((activeStep + 1) as 2 | 3 | 4)}
                  className="rounded-lg bg-[var(--ls-brand)] px-4 py-2 text-sm font-semibold text-[var(--ls-on-brand)] hover:bg-[var(--ls-brand-hover)]"
                >
                  → Continue
                </button>
              ) : (
                <button
                  key="step-submit-btn"
                  type="submit"
                  data-support-target="citizen.grievance.submit"
                  disabled={isSubmitting}
                  aria-busy={isSubmitting}
                  className="rounded-lg bg-[var(--ls-brand)] px-5 py-2 text-sm font-semibold text-[var(--ls-on-brand)] hover:bg-[var(--ls-brand-hover)] disabled:opacity-50"
                >
                  {isSubmitting
                    ? t('newGrievance.submitting')
                    : !connectivity.isOnline
                      ? 'Queue to send when online'
                      : t('newGrievance.submit')}
                </button>
              )}
            </div>
          </div>
        </form>
      )}
    </section>
  )
}
