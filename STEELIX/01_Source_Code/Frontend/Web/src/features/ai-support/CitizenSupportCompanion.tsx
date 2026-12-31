import React, { useEffect, useMemo, useRef, useState } from 'react'
import { Bot, PanelLeft } from 'lucide-react'
import {
  dedupeSavedConversations,
  deleteSavedConversation,
  loadSavedConversations,
  purgeUserChatHistory,
  upsertSavedConversation,
  type SavedSahayakConversation,
} from './chatHistoryStorage'
import {
  getCurrentAccessToken,
  getCurrentCitizenSession,
} from '../../services/authService'
import {
  fetchCategoryCatalog,
  fetchJurisdictionCatalog,
  forwardGeocodeAddress,
} from '../../services/loksunoApi'
import type {
  CategoryMasterItem,
  IncidentDurationCode,
  JurisdictionItem,
} from '../../types/citizen'
import {
  EVIDENCE_INPUT_ACCEPT,
  MAX_EVIDENCE_FILES_PER_GRIEVANCE,
  validateClientEvidenceFile,
} from '../evidence/evidence-utils'
import { CitizenVoiceActionCard } from '../voice/VoicePortalWidgets'
import {
  cleanCitizenIssueStatement,
  extractAiDraftFromMessages,
  extractCitizenIssueText,
  generateStructuredDraftText,
  isGenericPlaceholderTitle,
  isBoilerplateDraftDescription,
  looksLikeCivicProblem,
  looksLikeDraftOfferReply,
  matchCategoryFromCatalog,
  matchJurisdictionFromText,
  sanitizeLocalityText,
  tryAutoDetectCurrentAddress,
} from './agentDraftEngine'
import {
  type AgentGpsPayload,
  DRAFT_PATCH_CONFIRM_EVENT,
  DRAFT_PATCHED_EVENT,
  getActiveBoundFormSnapshot,
  loadCitizenDraftMemory,
  publishAgentPrefillDraft,
  requestCitizenPortalNewGrievance,
  saveCitizenDraftMemory,
} from './grievanceDraftBridge'
import { ActiveDraftSwitcherBar } from './ActiveDraftSwitcherBar'
import { MiniBotLauncher } from './MiniBotLauncher'
import { SupportHandoffPanel } from './SupportHandoffPanel'
import { SupportMessageBubbleList } from './SupportMessageBubbleList'
import { attemptAssistantAudioPlay } from './voicePlayback'
import {
  type AgentDraftFlowState,
  type ChatEntry,
  INITIAL_DRAFT_FLOW,
  SESSION_STORAGE_KEY,
  type SpeechFallbackPlaybackState,
  type VoiceAudioPlaybackState,
} from './supportCompanionTypes'
import {
  clearActiveHighlight,
  executeDynamicGuideAction,
} from './dynamicGuideEngine'
import {
  classifyEvidenceChoice,
  isEvidenceUploadDoneIntent,
} from './evidenceDecision'
import { resolveCurrentPageMetadata } from './pageContext'
import { captureSafePageObservation, observeLivePage } from './pageObserver'
import { navigateSpa } from './tourEngine'
import {
  isLikelyNetworkError,
  mergeOfflineDraftUpdate,
  reportNetworkFailure,
} from '../offline-drafts'
import { createHandsFreeVoiceAgent, type HandsFreeVoiceHandle } from './voiceAgent'
import {
  cancelHandoffTicket,
  controlGuidanceSession,
  createSupportSession,
  listSupportSessions,
  observeGuidanceProgress,
  proposeDraftEdit,
  requestCallback,
  requestHumanHandoff,
  resumeSupportSession,
  sendSupportMessage,
  sendSupportMessageWithAttachments,
  sendVoiceTurn,
} from './supportApi'
import type {
  ClientSupportContext,
  GrievanceDraftSummary,
  TaskTransitionKind,
  DynamicGuideAction,
  GrievanceDraftProgressState,
  GuidanceSessionState,
  HandoffTicketResponse,
  PrefilledGrievanceDraft,
  SessionAttachmentSummary,
  SupportClientAction,
  SupportedLocale,
} from './supportTypes'

const VALID_INCIDENT_DURATIONS = new Set<IncidentDurationCode>([
  'today_new',
  'days_1_7',
  'weeks_1_4',
  'months_1_6',
  'months_6_plus',
  'ongoing',
  'unknown',
])

function buildHydratedDraftFlow(
  base: AgentDraftFlowState,
  draftState: GrievanceDraftProgressState,
): { flow: AgentDraftFlowState; confirmedGps: AgentGpsPayload | null } {
  const hasConfirmedLiveGps =
    draftState.location_source === 'live_gps_confirmed' &&
    draftState.location_confirmed === true &&
    typeof draftState.latitude === 'number' &&
    typeof draftState.longitude === 'number' &&
    Number.isFinite(draftState.latitude) &&
    Number.isFinite(draftState.longitude)

  const confirmedGps: AgentGpsPayload | null = hasConfirmedLiveGps
    ? {
        latitude: draftState.latitude as number,
        longitude: draftState.longitude as number,
        accuracyMetres:
          typeof draftState.accuracy_metres === 'number' && Number.isFinite(draftState.accuracy_metres)
            ? draftState.accuracy_metres
            : null,
        capturedAt: draftState.location_captured_at ?? '',
        displayAddress: draftState.locality?.trim() || null,
      }
    : null

  const rawDuration = draftState.incident_duration ?? ''
  const incidentDuration = VALID_INCIDENT_DURATIONS.has(rawDuration as IncidentDurationCode)
    ? (rawDuration as IncidentDurationCode)
    : undefined

  return {
    confirmedGps,
    flow: {
      ...base,
      categoryId: draftState.category_id?.trim() || base.categoryId,
      categoryName: draftState.category_name?.trim() || base.categoryName,
      ...(draftState.department_name?.trim()
        ? { departmentHint: draftState.department_name.trim() }
        : {}),
      jurisdictionId: draftState.jurisdiction_id?.trim() || base.jurisdictionId,
      talukaName: draftState.taluka_name?.trim() || base.talukaName,
      locality: draftState.locality?.trim() || base.locality,
      ...(draftState.incident_date?.trim()
        ? { incidentDate: draftState.incident_date.trim() }
        : {}),
      ...(incidentDuration ? { incidentDuration } : {}),
      ...(draftState.reference_number?.trim()
        ? { referenceNumber: draftState.reference_number.trim() }
        : {}),
      ...(draftState.desired_outcome?.trim()
        ? { desiredOutcome: draftState.desired_outcome.trim() }
        : {}),
      gpsLocation: confirmedGps,
    },
  }
}

export interface CitizenSupportCompanionProps {
  authToken?: string | null
  userId?: string | null
  initialLocale?: SupportedLocale
  variant?: 'floating' | 'inline'
  initialVoiceMode?: boolean
  onStartTour?: (tourId: string, locale: SupportedLocale) => void
  onNavigateRoute?: (route: string) => void
  onOpenManualForm?: () => void
  belowComposerSlot?: React.ReactNode
  heroTitle?: string
  heroSubtitle?: React.ReactNode
  hideLauncherButton?: boolean
}

export const CitizenSupportCompanion: React.FC<CitizenSupportCompanionProps> = ({
  authToken = null,
  userId = null,
  initialLocale = 'en',
  variant = 'floating',
  onNavigateRoute,
  onOpenManualForm,
  belowComposerSlot,
  heroTitle = 'How can we help you?',
  heroSubtitle = 'Report a civic issue in your own words.',
  hideLauncherButton = false,
}) => {
  const [isOpen, setIsOpen] = useState(false)
  const [locale, setLocale] = useState<SupportedLocale>(initialLocale)
  const [sessionId, setSessionId] = useState<string | null>(null)
  const [anonToken, setAnonToken] = useState<string | null>(null)
  const [messages, setMessages] = useState<ChatEntry[]>([])
  const [input, setInput] = useState('')
  const [pendingAttachments, setPendingAttachments] = useState<File[]>([])
  const [attachmentInputError, setAttachmentInputError] = useState<string | null>(null)
  const [loading, setLoading] = useState(false)
  const [recording, setRecording] = useState(false)
  useEffect(() => {
    recordingRef.current = recording
  }, [recording])
  const [audioUrl, setAudioUrl] = useState<string | null>(null)
  const [audioTurnId, setAudioTurnId] = useState(0)

  // A06 Human Support / Callback state
  const [showHandoff, setShowHandoff] = useState(false)
  const [consentChecked, setConsentChecked] = useState(false)
  const [callbackPhone, setCallbackPhone] = useState('')
  const [callbackWindow, setCallbackWindow] = useState<
    'MORNING_9_12' | 'AFTERNOON_12_16' | 'EVENING_16_19' | 'ANYTIME'
  >('ANYTIME')
  const [activeTicket, setActiveTicket] = useState<HandoffTicketResponse | null>(null)
  const [handoffError, setHandoffError] = useState<string | null>(null)
  const [guidanceState, setGuidanceState] = useState<GuidanceSessionState | null>(null)
  const [draftFlow, setDraftFlow] = useState<AgentDraftFlowState>(INITIAL_DRAFT_FLOW)
  const draftFlowRef = useRef<AgentDraftFlowState>(draftFlow)
  useEffect(() => {
    draftFlowRef.current = draftFlow
  }, [draftFlow])
  const [draftSummaries, setDraftSummaries] = useState<GrievanceDraftSummary[]>([])
  const [activeDraftId, setActiveDraftId] = useState<string | null>(null)
  const draftEpochRef = useRef(0)
  const activeSessionIdRef = useRef<string | null>(null)
  const activeDraftIdRef = useRef<string | null>(null)
  const activeDraftVersionRef = useRef<number | null>(null)
  const draftSummariesRef = useRef<GrievanceDraftSummary[]>([])
  const savedAddressDeclinedRef = useRef(false)
  const [resolvedSessionUserId, setResolvedSessionUserId] = useState<string | null>(null)
  const activeUserId = userId ?? resolvedSessionUserId
  const prevUserIdRef = useRef<string | null>(activeUserId)

  const syncSessionId = React.useCallback((nextSid: string | null) => {
    activeSessionIdRef.current = nextSid
    setSessionId(nextSid)
  }, [])

  const syncDraftMeta = React.useCallback(
    (
      nextSummaries?: GrievanceDraftSummary[] | null,
      nextActiveId?: string | null,
      nextVersion?: number | null,
    ) => {
      if (Array.isArray(nextSummaries)) {
        draftSummariesRef.current = nextSummaries
        setDraftSummaries(nextSummaries)
      }
      if (nextActiveId !== undefined) {
        activeDraftIdRef.current = nextActiveId ?? null
        setActiveDraftId(nextActiveId ?? null)
      }
      if (nextVersion !== undefined) {
        const normalized =
          typeof nextVersion === 'number' && nextVersion >= 1 ? nextVersion : null
        activeDraftVersionRef.current = normalized
      }
    },
    [],
  )

  useEffect(() => {
    if (userId) return
    let cancelled = false
    void getCurrentCitizenSession()
      .then((session) => {
        if (!cancelled) {
          const nextUid = session?.userId ?? null
          if (
            prevUserIdRef.current &&
            nextUid &&
            prevUserIdRef.current !== nextUid
          ) {
            setMessages([])
            syncSessionId(null)
            setAnonToken(null)
            setPendingAttachments([])
            setDraftFlow(INITIAL_DRAFT_FLOW)
            syncDraftMeta([], null, null)
            latestGpsRef.current = null
            gpsRejectedRef.current = null
            savedAddressDeclinedRef.current = false
            sessionAttachableFilesRef.current = []
            draftEpochRef.current += 1
            if (typeof window !== 'undefined') {
              window.sessionStorage.removeItem(SESSION_STORAGE_KEY)
            }
          }
          prevUserIdRef.current = nextUid
          setResolvedSessionUserId(nextUid)
        }
      })
      .catch(() => {
        if (!cancelled) setResolvedSessionUserId(null)
      })
    return () => {
      cancelled = true
    }
  }, [authToken, userId, syncDraftMeta, syncSessionId])

  const draftFileInputRef = useRef<HTMLInputElement | null>(null)
  const latestGpsRef = useRef<AgentGpsPayload | null>(null)
  const gpsRejectedRef = useRef<boolean | null>(null)
  const evidenceDecisionRef = useRef<'pending' | 'attached' | 'declined'>('pending')
  const getEffectiveEvidenceDecision = (
    history: ChatEntry[] = messages,
  ): 'pending' | 'attached' | 'declined' => {
    if (evidenceDecisionRef.current !== 'pending') return evidenceDecisionRef.current
    if (typeof window !== 'undefined' && activeSessionIdRef.current) {
      const stored = window.sessionStorage.getItem(
        `loksuno_sahayak_ev_decision:${activeSessionIdRef.current}`,
      )
      if (stored === 'declined' || stored === 'attached') {
        evidenceDecisionRef.current = stored
        return stored
      }
    }
    if (
      history.some(
        (m) => m.role === 'citizen' && /^no,\s*(continue without file|fill form now)/i.test(m.content.trim()),
      )
    ) {
      evidenceDecisionRef.current = 'declined'
      return 'declined'
    }
    if (
      history.some(
        (m) => m.role === 'citizen' && /^yes,\s*upload photo/i.test(m.content.trim()),
      )
    ) {
      evidenceDecisionRef.current = 'attached'
      return 'attached'
    }
    return 'pending'
  }
  const setEvidenceDecision = (next: 'pending' | 'attached' | 'declined') => {
    evidenceDecisionRef.current = next
    if (typeof window !== 'undefined' && activeSessionIdRef.current) {
      const key = `loksuno_sahayak_ev_decision:${activeSessionIdRef.current}`
      if (next === 'pending') {
        window.sessionStorage.removeItem(key)
      } else {
        window.sessionStorage.setItem(key, next)
      }
    }
  }
  const pinnedSpeechVoiceNameRef = useRef<string | null>(null)
  const micResumeTimerRef = useRef<number | null>(null)
  const recordingRef = useRef(false)
  const mediaRecorderRef = useRef<MediaRecorder | null>(null)
  const chunksRef = useRef<Blob[]>([])
  const voiceHandleRef = useRef<HandsFreeVoiceHandle | null>(null)
  const audioPlayerRef = useRef<HTMLAudioElement | null>(null)
  const audioPlaybackRef = useRef<VoiceAudioPlaybackState | null>(null)
  const speechPlaybackRef = useRef<SpeechFallbackPlaybackState | null>(null)
  const activeUtteranceTokenRef = useRef<{ cancelled: boolean } | null>(null)
  const prevAudioTurnIdRef = useRef(0)
  const prevPanelVisibleRef = useRef(false)
  const chatAttachmentInputRef = useRef<HTMLInputElement | null>(null)
  const sessionAttachableFilesRef = useRef<File[]>([])
  const [voiceStatus, setVoiceStatus] = useState<'idle' | 'initializing' | 'listening' | 'speaking'>(
    'idle',
  )
  const [assistantSpeaking, setAssistantSpeaking] = useState(false)
  const [autoplayBlocked, setAutoplayBlocked] = useState(false)
  const [autoSpeakEnabled, setAutoSpeakEnabled] = useState<boolean>(() => {
    if (typeof window === 'undefined') return true
    try {
      return window.localStorage.getItem('loksuno_voice_auto_speak') !== 'false'
    } catch {
      return true
    }
  })
  const autoSpeakEnabledRef = useRef(autoSpeakEnabled)
  useEffect(() => {
    autoSpeakEnabledRef.current = autoSpeakEnabled
  }, [autoSpeakEnabled])
  const [showVoiceCallCard, setShowVoiceCallCard] = useState(false)
  const idCounterRef = useRef(0)
  const nextId = (prefix: string) => {
    idCounterRef.current += 1
    return `${prefix}-${idCounterRef.current}`
  }

  const [locationState, setLocationState] = useState(() => ({
    pathname: typeof window !== 'undefined' ? window.location.pathname : '/',
    search: typeof window !== 'undefined' ? window.location.search : '',
  }))
  useEffect(() => {
    if (typeof window === 'undefined') return
    const sync = () =>
      setLocationState({
        pathname: window.location.pathname,
        search: window.location.search,
      })
    window.addEventListener('popstate', sync)
    return () => window.removeEventListener('popstate', sync)
  }, [])
  const { pathname, search } = locationState
  const pageMeta = useMemo(
    () => resolveCurrentPageMetadata(pathname, search, locale),
    [pathname, search, locale],
  )

  const resolveActiveAuthToken = React.useCallback(async (): Promise<string | null> => {
    if (authToken) return authToken
    return getCurrentAccessToken().catch(() => null)
  }, [authToken])

  const micIdleTimeoutRef = useRef<number | null>(null)
  const voiceSessionActiveRef = useRef(false)
  const startVoiceTurnRef = useRef<(() => Promise<void>) | null>(null)

  const clearMicIdleTimeout = React.useCallback(() => {
    if (typeof window !== 'undefined' && micIdleTimeoutRef.current !== null) {
      window.clearTimeout(micIdleTimeoutRef.current)
      micIdleTimeoutRef.current = null
    }
  }, [])

  const stopVoiceMic = React.useCallback(
    (endSession = true) => {
      clearMicIdleTimeout()
      if (endSession) {
        voiceSessionActiveRef.current = false
      }
      if (typeof window !== 'undefined' && micResumeTimerRef.current !== null) {
        window.clearTimeout(micResumeTimerRef.current)
        micResumeTimerRef.current = null
      }
      const handle = voiceHandleRef.current
      voiceHandleRef.current = null
      if (handle) {
        void handle.destroy()
      }
      setRecording(false)
      setVoiceStatus('idle')
    },
    [clearMicIdleTimeout],
  )

  const pauseVoiceMic = React.useCallback(() => {
    if (typeof window !== 'undefined' && micResumeTimerRef.current !== null) {
      window.clearTimeout(micResumeTimerRef.current)
      micResumeTimerRef.current = null
    }
    if (voiceHandleRef.current) {
      void voiceHandleRef.current.pause()
    }
  }, [])

  const scheduleResumeVoiceMic = React.useCallback(() => {
    if (typeof window === 'undefined') return
    if (micResumeTimerRef.current !== null) {
      window.clearTimeout(micResumeTimerRef.current)
    }
    micResumeTimerRef.current = window.setTimeout(() => {
      micResumeTimerRef.current = null
      if (voiceHandleRef.current && recordingRef.current) {
        void voiceHandleRef.current.resume()
        return
      }
      // Hands-free conversation loop: once the agent finishes speaking,
      // automatically re-open the mic for the user's next reply (with the
      // 15s idle safety timeout so it never stays open indefinitely).
      if (
        voiceSessionActiveRef.current &&
        autoSpeakEnabledRef.current &&
        !voiceHandleRef.current &&
        startVoiceTurnRef.current
      ) {
        void startVoiceTurnRef.current()
      }
    }, 300)
  }, [])

  // Restore session on mount so minimize/reopen & page navigation preserve conversation
  const resumeReqSeqRef = useRef(0)

  const applyAuthoritativeSession = React.useCallback(
    (
      res: Awaited<ReturnType<typeof resumeSupportSession>>,
      tok: string | null,
    ) => {
      syncSessionId(res.session_id)
      setAnonToken(tok)
      setLocale(res.preferred_language)
      if (typeof window !== 'undefined') {
        window.sessionStorage.setItem(
          SESSION_STORAGE_KEY,
          JSON.stringify({ sessionId: res.session_id, anonToken: tok }),
        )
      }
      const savedGuidance = res.conversation_state?.guidance_state
      if (
        savedGuidance &&
        ['GUIDING', 'WAITING_FOR_USER', 'REPLANNING', 'PAUSED'].includes(savedGuidance.status)
      ) {
        setGuidanceState(savedGuidance)
      } else {
        setGuidanceState(null)
      }
      const convState = res.conversation_state ?? null
      const resumedSummaries = Array.isArray(res.draft_summaries)
        ? res.draft_summaries
        : []
      const resolvedActiveDraftId =
        res.active_draft_id !== undefined
          ? res.active_draft_id
          : (convState?.active_draft_id ?? null)

      const activeDraftState =
        (resolvedActiveDraftId && convState?.drafts?.[resolvedActiveDraftId]) ||
        convState?.draft_state ||
        null
      const activeSummary = resolvedActiveDraftId
        ? resumedSummaries.find((s) => s.draft_id === resolvedActiveDraftId)
        : undefined
      const hasActiveOrNonIdleDraft = Boolean(
        resolvedActiveDraftId ||
          activeDraftState?.active ||
          (activeDraftState?.stage && activeDraftState.stage !== 'idle'),
      )
      const resolvedDraftVersion =
        res.draft_version !== undefined
          ? res.draft_version
          : hasActiveOrNonIdleDraft
            ? (activeDraftState?.version ?? activeSummary?.version ?? null)
            : null
      syncDraftMeta(
        resumedSummaries,
        resolvedActiveDraftId,
        typeof resolvedDraftVersion === 'number' && resolvedDraftVersion >= 1
          ? resolvedDraftVersion
          : null,
      )

      if (activeDraftState && hasActiveOrNonIdleDraft) {
        const { flow, confirmedGps } = buildHydratedDraftFlow(
          INITIAL_DRAFT_FLOW,
          activeDraftState,
        )
        latestGpsRef.current = confirmedGps
        setDraftFlow((prev) => ({
          ...flow,
          categories: prev.categories,
          jurisdictions: prev.jurisdictions,
        }))
      } else {
        latestGpsRef.current = null
        setDraftFlow((prev) => ({
          ...INITIAL_DRAFT_FLOW,
          categories: prev.categories,
          jurisdictions: prev.jurisdictions,
        }))
      }

      const lastAssistantIdx = (() => {
        for (let i = res.messages.length - 1; i >= 0; i -= 1) {
          if (res.messages[i].role !== 'citizen') return i
        }
        return -1
      })()

      const restoredMessages: ChatEntry[] = res.messages.map((m, idx) => {
        const isLatestAssistant = idx === lastAssistantIdx
        const attachActiveCard =
          isLatestAssistant &&
          activeDraftState &&
          hasActiveOrNonIdleDraft &&
          activeDraftState.lifecycle_stage !== 'submitted' &&
          activeDraftState.lifecycle_stage !== 'cancelled'
        const promptKind =
          attachActiveCard && activeDraftState.stage === 'gathering_info'
            ? !activeDraftState.location_confirmed &&
              activeDraftState.missing_fields?.some((f) =>
                ['locality', 'taluka_name', 'location', 'jurisdiction_id'].includes(f),
              )
              ? ('address' as const)
              : undefined
            : attachActiveCard &&
                activeDraftState.stage === 'ready_to_prefill' &&
                activeDraftState.evidence_status === 'not_decided' &&
                (activeDraftState.attachment_ids?.length ?? 0) === 0
              ? ('photo_choice' as const)
              : undefined
        return {
          id: m.message_id,
          role: m.role === 'citizen' ? 'citizen' : 'assistant',
          content: m.content,
          intent: m.intent ?? undefined,
          citations: m.citations,
          draftActiveQa: Boolean(
            attachActiveCard && activeDraftState.stage === 'gathering_info',
          ),
          draftPromptKind: promptKind,
          grievanceDraft:
            attachActiveCard && activeDraftState.stage === 'ready_to_prefill'
              ? {
                  title: !isGenericPlaceholderTitle(activeDraftState.known_facts?.title)
                    ? (activeDraftState.known_facts?.title as string).trim()
                    : !isGenericPlaceholderTitle(activeDraftState.label)
                      ? (activeDraftState.label ?? '').trim()
                      : '',
                  description:
                    activeDraftState.known_facts?.description &&
                    !isBoilerplateDraftDescription(activeDraftState.known_facts.description)
                      ? activeDraftState.known_facts.description.trim()
                      : '',
                  category_id: activeDraftState.category_id || undefined,
                  category_name: activeDraftState.category_name || undefined,
                  category_hint: activeDraftState.category_name || undefined,
                  department_name: activeDraftState.department_name || undefined,
                  jurisdiction_id: activeDraftState.jurisdiction_id || undefined,
                  taluka_name: activeDraftState.taluka_name || undefined,
                  locality: activeDraftState.locality || undefined,
                  location_source: activeDraftState.location_source,
                  location_confirmed: activeDraftState.location_confirmed,
                  incident_date: activeDraftState.incident_date ?? undefined,
                  incident_duration: activeDraftState.incident_duration ?? undefined,
                  reference_number: activeDraftState.reference_number || undefined,
                  desired_outcome: activeDraftState.desired_outcome || undefined,
                  ready_to_prefill: true,
                }
              : undefined,
          attachments: m.attachments?.map((att) => ({
            filename: att.filename,
            fileKind: att.file_kind,
            status: att.analysis_status,
            errorReason: att.error_reason,
          })),
        }
      })
      setMessages(restoredMessages)
    },
    [syncDraftMeta, syncSessionId],
  )

  // Restore session on mount so minimize/reopen & page navigation preserve conversation
  useEffect(() => {
    let cancelled = false
    const reqSeq = ++resumeReqSeqRef.current
    const raw =
      typeof window !== 'undefined' ? window.sessionStorage.getItem(SESSION_STORAGE_KEY) : null
    if (!raw) return
    try {
      const saved = JSON.parse(raw) as { sessionId: string; anonToken?: string | null }
      if (!saved.sessionId) return
      void (async () => {
        const jwt = await resolveActiveAuthToken()
        // If user signed in after an earlier anonymous session, don't restore the stale anonymous session
        if (saved.anonToken && jwt) {
          window.sessionStorage.removeItem(SESSION_STORAGE_KEY)
          return
        }
        try {
          const res = await resumeSupportSession(saved.sessionId, jwt, saved.anonToken)
          if (cancelled || reqSeq !== resumeReqSeqRef.current) return
          currentHistoryIdRef.current = `srv-${res.session_id}`
          applyAuthoritativeSession(res, saved.anonToken ?? null)
        } catch {
          if (!cancelled && reqSeq === resumeReqSeqRef.current) {
            window.sessionStorage.removeItem(SESSION_STORAGE_KEY)
          }
        }
      })()
    } catch {
      // Ignore malformed local storage
    }
    return () => {
      cancelled = true
    }
  }, [applyAuthoritativeSession, resolveActiveAuthToken])

  useEffect(() => {
    if (typeof window === 'undefined') return
    const handleOpenEvent = (event: Event) => {
      const detail = (
        event as CustomEvent<{
          prompt?: string
          draftId?: string | null
          draftVersion?: number | null
          sessionId?: string | null
        }>
      ).detail
      setIsOpen(true)
      if (detail?.sessionId && detail.sessionId !== activeSessionIdRef.current) {
        const reqSeq = ++resumeReqSeqRef.current
        void resolveActiveAuthToken().then((jwt) => {
          if (!jwt) return
          void resumeSupportSession(detail.sessionId!, jwt, null)
            .then((res) => {
              if (reqSeq !== resumeReqSeqRef.current) return
              applyAuthoritativeSession(res, null)
              if (detail.draftId) {
                syncDraftMeta(res.draft_summaries ?? [], detail.draftId, detail.draftVersion ?? null)
              }
            })
            .catch(() => {
              // Keep current state safely
            })
        })
      } else if (detail?.draftId) {
        syncDraftMeta(
          undefined,
          detail.draftId,
          typeof detail.draftVersion === 'number' ? detail.draftVersion : undefined,
        )
      }
      if (detail?.prompt) {
        setInput(detail.prompt)
      }
    }
    const handleEscape = (event: KeyboardEvent) => {
      if (event.key === 'Escape' && variant !== 'inline' && isOpen) {
        setIsOpen(false)
      }
    }
    window.addEventListener('loksuno:open-sahayak', handleOpenEvent)
    window.addEventListener('keydown', handleEscape)
    return () => {
      window.removeEventListener('loksuno:open-sahayak', handleOpenEvent)
      window.removeEventListener('keydown', handleEscape)
    }
  }, [applyAuthoritativeSession, isOpen, resolveActiveAuthToken, syncDraftMeta, variant])

  const ensureSession = async (
    forceNew = false,
  ): Promise<{ sid: string; tok: string | null; jwt: string | null }> => {
    const jwt = await resolveActiveAuthToken()
    // Upgrade anonymous support session to an authenticated session once signed in
    if (sessionId && !forceNew && !(anonToken && jwt)) {
      return { sid: sessionId, tok: anonToken, jwt }
    }
    const created = await createSupportSession(locale, jwt)
    const tok = created.anonymous_session_token ?? null
    syncSessionId(created.session_id)
    setAnonToken(tok)
    if (typeof window !== 'undefined') {
      window.sessionStorage.setItem(
        SESSION_STORAGE_KEY,
        JSON.stringify({ sessionId: created.session_id, anonToken: tok }),
      )
    }
    return { sid: created.session_id, tok, jwt }
  }

  const handleGuidanceControl = React.useCallback(
    async (action: 'pause' | 'resume' | 'cancel' | 'clear') => {
      if (action === 'clear' || action === 'cancel') {
        clearActiveHighlight()
      }
      if (!sessionId) {
        setGuidanceState(null)
        return
      }
      try {
        const jwt = await resolveActiveAuthToken()
        const next = await controlGuidanceSession(sessionId, action, jwt, anonToken)
        setGuidanceState(next)
      } catch {
        setGuidanceState(null)
      }
    },
    [sessionId, resolveActiveAuthToken, anonToken],
  )

  const activeHighlightedTargetRef = useRef<string | null>(null)
  const pendingClickSyncRef = useRef(false)
  const runGuideActionRef = useRef<
    (
      action: NonNullable<Awaited<ReturnType<typeof sendSupportMessage>>['dynamic_guide_action']>,
      activeSid: string | null,
      activeTok: string | null,
    ) => void
  >(() => {})

  const cancelSpeechWithState = React.useCallback((markCompleted: boolean) => {
    if (activeUtteranceTokenRef.current) {
      activeUtteranceTokenRef.current.cancelled = true
      activeUtteranceTokenRef.current = null
    }
    if (typeof window !== 'undefined' && 'speechSynthesis' in window) {
      try {
        window.speechSynthesis.cancel()
      } catch {
        // Ignore TTS cancel errors
      }
    }
    if (markCompleted && speechPlaybackRef.current) {
      speechPlaybackRef.current.completed = true
      speechPlaybackRef.current.hasUnspoken = false
    }
    setAssistantSpeaking(false)
  }, [])

  const speakTextWithProgress = React.useCallback(
    (fullText: string, lang: string, startOffset = 0, existingKey?: string) => {
      if (typeof window === 'undefined' || !('speechSynthesis' in window)) return
      const cleanFull = fullText.trim()
      if (!cleanFull) return
      const safeOffset = Math.max(0, Math.min(startOffset, cleanFull.length))
      const slice = cleanFull.slice(safeOffset).trimStart()
      const trimDelta = cleanFull.slice(safeOffset).length - slice.length
      const effectiveOffset = safeOffset + trimDelta
      if (!slice) {
        if (speechPlaybackRef.current && speechPlaybackRef.current.messageKey === existingKey) {
          speechPlaybackRef.current.completed = true
          speechPlaybackRef.current.hasUnspoken = false
          speechPlaybackRef.current.spokenCharOffset = cleanFull.length
        }
        return
      }
      cancelSpeechWithState(false)
      const messageKey = existingKey ?? `tts-${Date.now()}-${Math.random()}`
      speechPlaybackRef.current = {
        messageKey,
        fullText: cleanFull,
        spokenCharOffset: effectiveOffset,
        lang,
        hasUnspoken: true,
        completed: false,
      }
      const token = { cancelled: false }
      activeUtteranceTokenRef.current = token
      try {
        pauseVoiceMic()
        setAssistantSpeaking(true)
        const utter = new SpeechSynthesisUtterance(slice)
        utter.lang = lang
        if (typeof window.speechSynthesis.getVoices === 'function') {
          const voices = window.speechSynthesis.getVoices()
          if (voices.length > 0) {
            const langPrefix = lang.split('-')[0].toLowerCase()
            const pinned = pinnedSpeechVoiceNameRef.current
              ? voices.find((v) => v.name === pinnedSpeechVoiceNameRef.current)
              : undefined
            const localeMatches = voices.filter((v) =>
              v.lang.toLowerCase().startsWith(langPrefix),
            )
            const pool = localeMatches.length > 0 ? localeMatches : voices
            const consistentPersona =
              pinned && pinned.lang.toLowerCase().startsWith(langPrefix)
                ? pinned
                : pool.find((v) =>
                    /heera|swara|neerja|zira|aria|jenny|samantha|female|woman/i.test(v.name),
                  ) ?? pool[0]
            if (consistentPersona) {
              utter.voice = consistentPersona
              pinnedSpeechVoiceNameRef.current = consistentPersona.name
            }
          }
        }
        utter.onboundary = (ev) => {
          if (token.cancelled) return
          const cur = speechPlaybackRef.current
          if (cur && cur.messageKey === messageKey && typeof ev.charIndex === 'number') {
            cur.spokenCharOffset = Math.min(
              cleanFull.length,
              Math.max(cur.spokenCharOffset, effectiveOffset + ev.charIndex),
            )
          }
        }
        utter.onend = () => {
          if (token.cancelled) return
          if (activeUtteranceTokenRef.current === token) {
            activeUtteranceTokenRef.current = null
          }
          const cur = speechPlaybackRef.current
          if (cur && cur.messageKey === messageKey) {
            cur.spokenCharOffset = cleanFull.length
            cur.completed = true
            cur.hasUnspoken = false
          }
          setAssistantSpeaking(false)
          scheduleResumeVoiceMic()
        }
        utter.onerror = () => {
          if (token.cancelled) return
          if (activeUtteranceTokenRef.current === token) {
            activeUtteranceTokenRef.current = null
          }
          const cur = speechPlaybackRef.current
          if (cur && cur.messageKey === messageKey) {
            cur.completed = true
            cur.hasUnspoken = false
          }
          setAssistantSpeaking(false)
          scheduleResumeVoiceMic()
        }
        window.speechSynthesis.speak(utter)
      } catch {
        speechPlaybackRef.current = null
        setAssistantSpeaking(false)
        scheduleResumeVoiceMic()
      }
    },
    [cancelSpeechWithState, pauseVoiceMic, scheduleResumeVoiceMic],
  )

  const snapshotVoicePlaybackBeforeHide = React.useCallback(() => {
    const el = audioPlayerRef.current
    const st = audioPlaybackRef.current
    if (el && st) {
      const cur = Number.isFinite(el.currentTime) ? el.currentTime : st.currentTime
      const dur = Number.isFinite(el.duration) && el.duration > 0 ? el.duration : st.duration
      st.currentTime = cur
      st.duration = dur
      if (el.ended || (dur > 0 && cur >= dur - 0.05)) {
        st.completed = true
        st.hasUnspoken = false
      } else {
        st.completed = false
        st.hasUnspoken = true
      }
      try {
        el.pause()
      } catch {
        // Ignore pause errors in non-media environments
      }
    }
    if (speechPlaybackRef.current && speechPlaybackRef.current.hasUnspoken && !speechPlaybackRef.current.completed) {
      cancelSpeechWithState(false)
    }
  }, [cancelSpeechWithState])

  const speakStepHint = React.useCallback(
    (text: string) => {
      if (!recording) return
      const lang = locale === 'hi' ? 'hi-IN' : locale === 'mr' ? 'mr-IN' : 'en-IN'
      speakTextWithProgress(text, lang, 0)
    },
    [recording, locale, speakTextWithProgress],
  )

  const runGuideAction = React.useCallback(
    (
      action: NonNullable<Awaited<ReturnType<typeof sendSupportMessage>>['dynamic_guide_action']>,
      activeSid: string | null,
      activeTok: string | null,
    ) => {
      if (
        action.action === 'clear_highlight' ||
        action.action === 'stop' ||
        action.action === 'complete'
      ) {
        activeHighlightedTargetRef.current = null
      } else if (action.target_id) {
        activeHighlightedTargetRef.current = action.target_id
      }
      void executeDynamicGuideAction(action, {
        onClear: () => {
          activeHighlightedTargetRef.current = null
          setGuidanceState(null)
        },
        onExitGuideMode: () => {
          activeHighlightedTargetRef.current = null
          void handleGuidanceControl('cancel')
        },
        onTargetClick: (targetId) => {
          if (!activeSid) return
          pendingClickSyncRef.current = true
          activeHighlightedTargetRef.current = null
          setGuidanceState((prev) =>
            prev ? { ...prev, status: 'GUIDING', highlighted_target: null } : prev,
          )
          window.setTimeout(() => {
            const obs = captureSafePageObservation()
            void resolveActiveAuthToken()
              .then((jwt) =>
                observeGuidanceProgress(
                  activeSid,
                  obs,
                  jwt,
                  activeTok,
                  `clicked:${targetId}`,
                ),
              )
              .then((res) => {
                setGuidanceState(res.guidance_state)
                if (res.dynamic_guide_action) {
                  if (res.dynamic_guide_action.action === 'complete') {
                    const doneMsg = res.dynamic_guide_action.explanation || 'Guided steps completed.'
                    setMessages((prev) => [
                      ...prev,
                      {
                        id: nextId('gdone'),
                        role: 'assistant',
                        content: doneMsg,
                      },
                    ])
                    speakStepHint(doneMsg)
                  } else if (res.dynamic_guide_action.action !== 'stop') {
                    const msgText = `Good! Next: ${res.dynamic_guide_action.explanation}`
                    setMessages((prev) => [
                      ...prev,
                      {
                        id: nextId('gstep'),
                        role: 'assistant',
                        content: msgText,
                      },
                    ])
                    speakStepHint(msgText)
                  }
                  runGuideActionRef.current(res.dynamic_guide_action, activeSid, activeTok)
                }
              })
              .catch(() => {
                // Keep state ready for observer sync on next DOM frame
              })
              .finally(() => {
                pendingClickSyncRef.current = false
              })
          }, 450)
        },
      })
    },
    [handleGuidanceControl, resolveActiveAuthToken, speakStepHint],
  )

  const submitSpotlightTimerRef = useRef<number | null>(null)

  useEffect(() => {
    runGuideActionRef.current = runGuideAction
  }, [runGuideAction])

  useEffect(() => {
    return () => {
      if (typeof window !== 'undefined' && submitSpotlightTimerRef.current !== null) {
        window.clearTimeout(submitSpotlightTimerRef.current)
        submitSpotlightTimerRef.current = null
      }
    }
  }, [])

  const finalizeAndFillRaiseGrievance = async (flow: AgentDraftFlowState) => {
    clearActiveHighlight()
    setGuidanceState(null)

    const validFiles: File[] = []
    const rejectedFiles: { name: string; reason: string }[] = []
    const seenKeys = new Set<string>()
    for (const file of flow.stagedFiles) {
      const key = `${file.name}:${file.size}:${file.lastModified}`
      if (seenKeys.has(key)) continue
      seenKeys.add(key)
      if (validFiles.length >= MAX_EVIDENCE_FILES_PER_GRIEVANCE) {
        rejectedFiles.push({
          name: file.name,
          reason: `Exceeds the ${MAX_EVIDENCE_FILES_PER_GRIEVANCE}-file evidence limit`,
        })
        continue
      }
      const err = validateClientEvidenceFile(file)
      if (err) {
        rejectedFiles.push({ name: file.name, reason: err })
        continue
      }
      validFiles.push(file)
    }

    saveCitizenDraftMemory(
      {
        ...(flow.jurisdictionId ? { jurisdictionId: flow.jurisdictionId } : {}),
        ...(flow.talukaName ? { talukaName: flow.talukaName } : {}),
        ...(flow.locality ? { locality: flow.locality } : {}),
        ...(flow.gpsLocation?.displayAddress
          ? { lastAddress: flow.gpsLocation.displayAddress }
          : {}),
      },
      activeUserId,
    )

    const publishRes = await publishAgentPrefillDraft(
      {
        createdAt: new Date().toISOString(),
        source: 'sahayak_agent',
        ...(activeUserId ? { userId: activeUserId } : {}),
        ...(activeSessionIdRef.current ? { sessionId: activeSessionIdRef.current } : {}),
        ...(activeDraftIdRef.current ? { draftId: activeDraftIdRef.current } : {}),
        ...(typeof activeDraftVersionRef.current === 'number'
          ? { draftVersion: activeDraftVersionRef.current }
          : {}),
        title: flow.title,
        description: flow.description,
        categoryName: flow.categoryName,
        categoryId: flow.categoryId,
        categoryHint: flow.categoryHint,
        departmentHint: flow.departmentHint,
        jurisdictionId: flow.jurisdictionId,
        talukaName: flow.talukaName,
        locality: flow.locality,
        ...(flow.incidentDate ? { incidentDate: flow.incidentDate } : {}),
        ...(flow.incidentDuration ? { incidentDuration: flow.incidentDuration } : {}),
        ...(flow.referenceNumber ? { referenceNumber: flow.referenceNumber } : {}),
        ...(flow.desiredOutcome ? { desiredOutcome: flow.desiredOutcome } : {}),
        confirmedRouting: true,
        gpsLocation: flow.gpsLocation,
      },
      validFiles,
      activeUserId,
    )
    const allFailed = [...rejectedFiles, ...publishRes.failedFiles]

    const liveObs = captureSafePageObservation()
    const liveSearch = typeof window !== 'undefined' ? window.location.search : search
    const onNewGrievancePage =
      new URLSearchParams(liveSearch).get('view') === 'new_grievance' ||
      liveObs?.workflow_stage === 'grievance_submission_form'

    const photoNote =
      validFiles.length > 0
        ? ` and automatically attached ${validFiles.length} file(s) (${validFiles.map((f) => f.name).join(', ')}) to Evidence Attachments`
        : ''
    const cleanLocality = sanitizeLocalityText(flow.locality)
    const locationPart = cleanLocality
      ? `address (${cleanLocality})`
      : 'Locality / Area left blank (please fill your street/area manually)'
    const section3Parts: string[] = []
    if (flow.incidentDate) section3Parts.push(`incident date (${flow.incidentDate})`)
    if (flow.incidentDuration) section3Parts.push(`duration (${flow.incidentDuration})`)
    if (flow.referenceNumber) section3Parts.push(`reference (${flow.referenceNumber})`)
    if (flow.desiredOutcome) section3Parts.push('requested resolution')
    const section3Summary =
      section3Parts.length > 0 ? `, ${section3Parts.join(', ')}` : ''
    const failureNote =
      allFailed.length > 0
        ? ` Note: Could not auto-attach ${allFailed.map((f) => `${f.name} (${f.reason})`).join('; ')}. Please upload those file(s) manually in the Evidence Attachments section.`
        : ''
    setMessages((prev) => [
      ...prev,
      {
        id: nextId('draft-done'),
        role: 'assistant',
        content: onNewGrievancePage
          ? `I have pre-filled the Raise Grievance form right here with your title, category, description, Taluka (${flow.talukaName || 'matched'}), ${locationPart}${section3Summary}${photoNote}.${failureNote} Please review and click Submit Grievance.`
          : `I have pre-filled the Raise Grievance form with your title, category, description, Taluka (${flow.talukaName || 'matched'}), ${locationPart}${section3Summary}${photoNote}.${failureNote} Please review and click Submit Grievance.`,
        attachmentWarning:
          allFailed.length > 0
            ? `Manual upload needed for: ${allFailed.map((f) => f.name).join(', ')}`
            : undefined,
      },
    ])
    latestGpsRef.current = null
    gpsRejectedRef.current = null
    evidenceDecisionRef.current = 'pending'
    sessionAttachableFilesRef.current = []
    setDraftFlow(INITIAL_DRAFT_FLOW)
    if (!onNewGrievancePage) {
      requestCitizenPortalNewGrievance(onNavigateRoute)
      if (typeof window !== 'undefined') {
        if (submitSpotlightTimerRef.current !== null) {
          window.clearTimeout(submitSpotlightTimerRef.current)
        }
        submitSpotlightTimerRef.current = window.setTimeout(() => {
          submitSpotlightTimerRef.current = null
          runGuideActionRef.current(
            {
              action: 'highlight_element',
              target_id: 'citizen.grievance.submit',
              explanation:
                'All grievance details are pre-filled. Please review them and click Submit Grievance.',
              expected_outcome: 'Your grievance is submitted.',
              language: locale,
              candidate_targets: [],
            },
            sessionId,
            anonToken,
          )
        }, 150)
      }
    }
  }

  const applyAuthoritativeDraftResponse = React.useCallback(
    (
      resp: {
        draft_summaries?: GrievanceDraftSummary[]
        active_draft_id?: string | null
        draft_version?: number | null
        draft_state?: GrievanceDraftProgressState | null
        stale_ignored?: boolean
      },
      requestEpoch: number,
      requestSessionId: string,
    ): { applied: boolean; staleLocal: boolean } => {
      if (requestEpoch !== draftEpochRef.current) {
        return { applied: false, staleLocal: true }
      }
      if (
        requestSessionId &&
        activeSessionIdRef.current &&
        requestSessionId !== activeSessionIdRef.current
      ) {
        return { applied: false, staleLocal: true }
      }
      const prevActiveId = activeDraftIdRef.current
      const nextSummaries = Array.isArray(resp.draft_summaries)
        ? resp.draft_summaries
        : undefined
      const nextActiveId =
        resp.active_draft_id !== undefined ? (resp.active_draft_id ?? null) : undefined
      const effectiveActiveId =
        nextActiveId !== undefined ? nextActiveId : activeDraftIdRef.current
      let nextVersion: number | null | undefined =
        resp.draft_version !== undefined ? (resp.draft_version ?? null) : undefined
      if (nextVersion === undefined && effectiveActiveId && Array.isArray(resp.draft_summaries)) {
        const matched = resp.draft_summaries.find((s) => s.draft_id === effectiveActiveId)
        if (matched && typeof matched.version === 'number') {
          nextVersion = matched.version
        }
      }
      if (
        nextVersion === undefined &&
        resp.draft_state &&
        typeof resp.draft_state.version === 'number' &&
        (!effectiveActiveId || resp.draft_state.draft_id === effectiveActiveId)
      ) {
        nextVersion = resp.draft_state.version
      }
      syncDraftMeta(nextSummaries, nextActiveId, nextVersion)

      // Never leak confirmed GPS across a draft switch or into a manual-location draft.
      if (nextActiveId !== undefined && nextActiveId !== prevActiveId) {
        latestGpsRef.current = null
        if (resp.draft_state) {
          const { flow, confirmedGps } = buildHydratedDraftFlow(
            INITIAL_DRAFT_FLOW,
            resp.draft_state,
          )
          latestGpsRef.current = confirmedGps
          setDraftFlow((prev) => ({
            ...flow,
            categories: prev.categories,
            jurisdictions: prev.jurisdictions,
          }))
        }
      } else if (
        resp.draft_state &&
        resp.draft_state.location_confirmed &&
        resp.draft_state.location_source === 'current_turn_text'
      ) {
        latestGpsRef.current = null
      }
      return { applied: true, staleLocal: false }
    },
    [syncDraftMeta],
  )

  const refreshAuthoritativeSession = React.useCallback(
    async (targetSid: string, targetTok: string | null, expectedEpoch: number) => {
      try {
        const jwt = await resolveActiveAuthToken()
        const resumed = await resumeSupportSession(targetSid, jwt, targetTok)
        if (
          expectedEpoch !== draftEpochRef.current ||
          (activeSessionIdRef.current && targetSid !== activeSessionIdRef.current)
        ) {
          return
        }
        const convState = resumed.conversation_state ?? null
        const resumedSummaries = Array.isArray(resumed.draft_summaries)
          ? resumed.draft_summaries
          : []
        const resolvedActiveId =
          resumed.active_draft_id !== undefined
            ? (resumed.active_draft_id ?? null)
            : (convState?.active_draft_id ?? null)
        const activeDraftState =
          (resolvedActiveId && convState?.drafts?.[resolvedActiveId]) ||
          convState?.draft_state ||
          null
        const activeSummary = resolvedActiveId
          ? resumedSummaries.find((s) => s.draft_id === resolvedActiveId)
          : undefined
        const resolvedVer =
          resumed.draft_version !== undefined
            ? (resumed.draft_version ?? null)
            : (activeDraftState?.version ?? activeSummary?.version ?? null)
        syncDraftMeta(resumedSummaries, resolvedActiveId, resolvedVer)
        if (activeDraftState) {
          const { flow, confirmedGps } = buildHydratedDraftFlow(
            INITIAL_DRAFT_FLOW,
            activeDraftState,
          )
          latestGpsRef.current = confirmedGps
          setDraftFlow((prev) => ({
            ...flow,
            categories: prev.categories,
            jurisdictions: prev.jurisdictions,
          }))
        }
      } catch {
        // Keep reconciled metadata from the stale response itself if resume is unavailable.
      }
    },
    [resolveActiveAuthToken, syncDraftMeta],
  )

  const detectExplicitLocationRefusal = (text: string): { declineGps: boolean; declineSaved: boolean } => {
    const low = text.toLowerCase()
    const declineGps =
      /\b(?:do\s+not|don'?t|no|skip|without|never|avoid|refuse|decline)\b.{0,28}\b(?:gps|live\s+location|current\s+location|device\s+location|location\s+permission|geo\s*-?location)\b/i.test(
        low,
      ) ||
      /(?:जीपीएस|लाईव्ह\s*लोकेशन|लाइव\s*लोकेशन).{0,12}(?:नको|मत|वापरू\s*नका|बंद|नहीं)/i.test(text)
    const declineSaved =
      /\b(?:do\s+not|don'?t|no|skip|without|never|avoid|ignore|not)\b.{0,28}\b(?:saved|stored|previous|old|profile|home)\s+(?:address|location|area)\b/i.test(
        low,
      ) ||
      /(?:जतन\s*केलेला|सेव\s*किया\s*गया|पुराना).{0,12}(?:पत्ता|लोकेशन).{0,12}(?:नको|मत|वापरू\s*नका|नहीं)/i.test(
        text,
      )
    return { declineGps, declineSaved }
  }

  const buildClientSupportContext = (): ClientSupportContext => {
    const memory = savedAddressDeclinedRef.current ? null : loadCitizenDraftMemory(activeUserId)
    const currentManualGeo =
      (latestGpsRef.current?.locationSource === 'GEOCODED_SEARCH_CONFIRMED'
        ? latestGpsRef.current
        : null) ??
      (draftFlow.gpsLocation?.locationSource === 'GEOCODED_SEARCH_CONFIRMED'
        ? draftFlow.gpsLocation
        : null)
    const activeGps = currentManualGeo ?? (gpsRejectedRef.current ? null : (latestGpsRef.current ?? draftFlow.gpsLocation))
    const savedLoc = memory ? sanitizeLocalityText(memory.locality) || null : null
    const hasSuggestion = Boolean(memory?.talukaName || savedLoc)
    return {
      saved_jurisdiction_id: memory?.jurisdictionId ?? null,
      saved_taluka_name: memory?.talukaName ?? null,
      saved_locality: savedLoc,
      location_suggestion_source: hasSuggestion ? 'prior_draft_suggestion' : 'none',
      location_suggestion_confirmed: false,
      gps_available: activeGps ? true : gpsRejectedRef.current ? false : null,
      gps_latitude: activeGps?.latitude ?? null,
      gps_longitude: activeGps?.longitude ?? null,
      gps_address: activeGps?.displayAddress ?? null,
      has_staged_evidence:
        draftFlow.stagedFiles.length > 0 || sessionAttachableFilesRef.current.length > 0,
    }
  }

  const mergeUniqueFiles = (primary: File[], extra: File[]): File[] => {
    const combined: File[] = []
    const seen = new Set<string>()
    for (const file of [...primary, ...extra]) {
      const key = `${file.name}:${file.size}:${file.lastModified}`
      if (seen.has(key)) continue
      seen.add(key)
      combined.push(file)
    }
    return combined.slice(0, MAX_EVIDENCE_FILES_PER_GRIEVANCE)
  }

  const buildFlowFromBackendDraft = async (
    draft: PrefilledGrievanceDraft,
    gpsOverride?: AgentGpsPayload | null,
    attachSessionFiles = true,
  ): Promise<AgentDraftFlowState> => {
    const token = await resolveActiveAuthToken()
    const hasToken = Boolean(token)
    let categories = draftFlow.categories
    let jurisdictions = draftFlow.jurisdictions
    if (hasToken && (categories.length === 0 || jurisdictions.length === 0)) {
      const [loadedCats, loadedJurs] = await Promise.all([
        categories.length > 0 ? Promise.resolve(categories) : fetchCategoryCatalog().catch(() => [] as CategoryMasterItem[]),
        jurisdictions.length > 0 ? Promise.resolve(jurisdictions) : fetchJurisdictionCatalog().catch(() => [] as JurisdictionItem[]),
      ])
      categories = loadedCats
      jurisdictions = loadedJurs
    }

    const matchedCategory =
      (draft.category_id ? categories.find((c) => c.category_id === draft.category_id) : null) ??
      matchCategoryFromCatalog(`${draft.title} ${draft.description}`, categories, {
        categoryHint: draft.category_name || draft.category_hint || draft.subcategory,
        departmentHint: draft.department_name,
      })

    const session = activeUserId ? null : await getCurrentCitizenSession().catch(() => null)
    const effectiveUserId = activeUserId ?? session?.userId ?? null
    const memory = savedAddressDeclinedRef.current ? null : loadCitizenDraftMemory(effectiveUserId)
    const manualGeo =
      (latestGpsRef.current?.locationSource === 'GEOCODED_SEARCH_CONFIRMED'
        ? latestGpsRef.current
        : null) ??
      (draftFlow.gpsLocation?.locationSource === 'GEOCODED_SEARCH_CONFIRMED'
        ? draftFlow.gpsLocation
        : null)
    const allowStoredGps =
      !gpsRejectedRef.current && draft.location_source === 'live_gps_confirmed'
    const activeGps =
      gpsOverride !== undefined
        ? gpsOverride
        : manualGeo ?? (allowStoredGps ? (latestGpsRef.current ?? draftFlow.gpsLocation) : null)
    const draftLocationIsConfirmedSuggestion =
      !savedAddressDeclinedRef.current &&
      draft.location_confirmed === true &&
      draft.location_source === 'user_confirmed_suggestion'
    const resolvedLocality =
      sanitizeLocalityText(draft.locality) ||
      sanitizeLocalityText(activeGps?.displayAddress) ||
      sanitizeLocalityText(draftFlow.locality) ||
      (draftLocationIsConfirmedSuggestion ? sanitizeLocalityText(memory?.locality) : '') ||
      ''

    const matchedJurisdiction =
      (draft.jurisdiction_id ? jurisdictions.find((j) => j.id === draft.jurisdiction_id) : null) ??
      matchJurisdictionFromText(
        `${draft.taluka_name ?? ''} ${resolvedLocality} ${activeGps?.displayAddress ?? ''}`,
        jurisdictions,
      ) ??
      (draftLocationIsConfirmedSuggestion && memory?.jurisdictionId
        ? jurisdictions.find((j) => j.id === memory.jurisdictionId) ?? null
        : null)

    const mergedFiles = attachSessionFiles
      ? mergeUniqueFiles(draftFlow.stagedFiles, sessionAttachableFilesRef.current)
      : draftFlow.stagedFiles

    // Guard against corrupt location-only strings leaking into title
    const rawTitle = (draft.title ?? '').trim()
    const isCorruptTitle =
      !rawTitle ||
      /^(issue location:|the issue is located at:|use my live gps location:|location:)/i.test(
        rawTitle,
      )
    const fallbackIssueMsg = messages.find(
      (m) =>
        m.role === 'citizen' &&
        m.content.trim().length >= 4 &&
        !/^(issue location:|the issue is located at:|use my live gps location:|location:|started today|2–3 days|about a week|more than 2 weeks|yes, upload|no, fill)/i.test(
          m.content.trim(),
        ),
    )
    const safeTitle = isCorruptTitle
      ? fallbackIssueMsg?.content.trim().slice(0, 100) ||
        draft.category_name ||
        draft.category_hint ||
        rawTitle
      : rawTitle
    const safeCategoryMatch =
      matchedCategory ??
      matchCategoryFromCatalog(`${safeTitle} ${draft.description}`, categories, {
        categoryHint: draft.category_name || draft.category_hint || draft.subcategory,
        departmentHint: draft.department_name,
      })

    return {
      step: 'idle',
      title: safeTitle,
      description: draft.description,
      categoryName:
        safeCategoryMatch?.category_name ?? draft.category_name ?? draft.category_hint ?? '',
      categoryId: safeCategoryMatch?.category_id ?? draft.category_id ?? '',
      categoryHint: draft.subcategory || draft.category_hint || safeCategoryMatch?.subcategory,
      departmentHint: draft.department_name || safeCategoryMatch?.responsible_department_name,
      jurisdictionId:
        matchedJurisdiction?.id ??
        draft.jurisdiction_id ??
        (draftLocationIsConfirmedSuggestion ? memory?.jurisdictionId ?? '' : ''),
      talukaName:
        matchedJurisdiction?.name ??
        draft.taluka_name ??
        (draftLocationIsConfirmedSuggestion ? memory?.talukaName ?? '' : ''),
      locality: resolvedLocality,
      ...(draft.incident_date ? { incidentDate: draft.incident_date } : {}),
      ...(draft.incident_duration
        ? { incidentDuration: draft.incident_duration as AgentDraftFlowState['incidentDuration'] }
        : {}),
      ...(draft.reference_number ? { referenceNumber: draft.reference_number } : {}),
      ...(draft.desired_outcome ? { desiredOutcome: draft.desired_outcome } : {}),
      gpsLocation: activeGps ?? null,
      stagedFiles: mergedFiles,
      photoError: null,
      categories,
      jurisdictions,
    }
  }

  const handleOpenInlineReview = (flow: AgentDraftFlowState) => {
    clearActiveHighlight()
    setGuidanceState(null)
    setDraftFlow({ ...flow, step: 'reviewing_draft', photoError: null })
    setMessages((prev) => {
      if (prev.length > 0 && prev[prev.length - 1]?.draftPromptKind === 'review_draft') {
        return prev
      }
      return [
        ...prev,
        {
          id: nextId('review-draft'),
          role: 'assistant',
          content: 'Please review your grievance details below and confirm to submit.',
          draftPromptKind: 'review_draft',
        },
      ]
    })
  }

  const handleOpenPrefilledDraft = async (draft: PrefilledGrievanceDraft) => {
    const flow = await buildFlowFromBackendDraft(draft)
    if (flow.stagedFiles.length === 0 && getEffectiveEvidenceDecision() === 'pending') {
      setDraftFlow({ ...flow, step: 'asking_photo_choice' })
      setMessages((prev) => {
        if (prev.some((m) => m.draftPromptKind === 'photo_choice')) {
          return prev
        }
        return [
          ...prev,
          {
            id: nextId('ask-photo-opt'),
            role: 'assistant',
            content:
              'Before we review your grievance, would you like to attach an optional evidence photo or PDF document?',
            draftPromptKind: 'photo_choice',
          },
        ]
      })
      return
    }
    handleOpenInlineReview(flow)
  }

  const handleSubmitManualLocation = async (locationText: string) => {
    const clean = locationText.trim()
    if (!clean || loading) return
    // Explicit manual location overrides any earlier live GPS or cached address.
    gpsRejectedRef.current = true
    savedAddressDeclinedRef.current = true
    latestGpsRef.current = null

    let geocodedPin: AgentGpsPayload | null = null
    try {
      const geo = await forwardGeocodeAddress({
        query: clean,
        language: locale,
        limit: 1,
      })
      const match = geo.results?.[0]
      if (
        match &&
        Number.isFinite(match.latitude) &&
        Number.isFinite(match.longitude)
      ) {
        geocodedPin = {
          latitude: match.latitude,
          longitude: match.longitude,
          accuracyMetres: null,
          capturedAt: new Date().toISOString(),
          displayAddress: match.display_address || clean,
          locationSource: 'GEOCODED_SEARCH_CONFIRMED',
        }
        latestGpsRef.current = geocodedPin
      }
    } catch {
      // Keep manual text gracefully if geocoding is unavailable or returns no match.
      geocodedPin = null
    }

    setDraftFlow((prev) => ({
      ...prev,
      locality: clean,
      gpsLocation: geocodedPin,
    }))
    await handleSend(`The issue is located at: ${clean}`)
  }

  const handleShareLiveLocation = async () => {
    if (loading) return
    // Explicit user click always requests a fresh device GPS fix — never reuse an old chat/cached location.
    gpsRejectedRef.current = false
    savedAddressDeclinedRef.current = false
    latestGpsRef.current = null
    setDraftFlow((prev) => ({
      ...prev,
      gpsLocation: null,
    }))
    setLoading(true)
    let followUpPrompt: string | null = null
    try {
      const token = await resolveActiveAuthToken()
      const detected = await tryAutoDetectCurrentAddress(locale, Boolean(token))
      if (detected.locationOn && detected.gpsLocation) {
        const freshGps = detected.gpsLocation
        const accuracy =
          typeof freshGps.accuracyMetres === 'number' &&
          Number.isFinite(freshGps.accuracyMetres)
            ? freshGps.accuracyMetres
            : null
        const coordFallback = `${freshGps.latitude.toFixed(5)}, ${freshGps.longitude.toFixed(5)}`
        const autoLocality = detected.addressText || coordFallback
        gpsRejectedRef.current = false
        if (detected.addressText) {
          saveCitizenDraftMemory({ locality: detected.addressText }, activeUserId)
        }
        latestGpsRef.current = freshGps
        setDraftFlow((prev) => ({
          ...prev,
          locality: autoLocality,
          gpsLocation: freshGps,
        }))
        const acc = accuracy !== null ? ` (±${Math.round(accuracy)}m)` : ''
        followUpPrompt = `Use my live GPS location: ${detected.fullDisplayAddress || autoLocality}${acc}`
      } else {
        gpsRejectedRef.current = true
        latestGpsRef.current = null
        setMessages((prev) => [
          ...prev,
          {
            id: nextId('gps-off'),
            role: 'assistant',
            content:
              detected.permissionState === 'denied'
                ? 'Location permission is blocked in your browser. Please allow location access in the address bar and click Use Live Location again, or type your Taluka and locality manually.'
                : 'Could not obtain a fresh live GPS location right now. Please type your Taluka and street/landmark manually.',
          },
        ])
      }
    } finally {
      setLoading(false)
    }
    if (followUpPrompt) {
      await handleSend(followUpPrompt)
    }
  }

  const handleAgentResponseArbitration = async (
    outcome: {
      intent: string
      replyText: string
      dynamicGuideAction?: DynamicGuideAction | null
      guidanceState?: GuidanceSessionState | null
      grievanceDraft?: PrefilledGrievanceDraft | null
      draftState?: GrievanceDraftProgressState | null
      clientAction?: SupportClientAction
      attachUploadedFilesToForm?: boolean
    },
    activeSid: string,
    activeTok: string | null,
    suppressUiSideEffects = false,
    targetDraft?: {
      draftId: string | null
      draftVersion: number | null
      sessionId: string
      epoch: number
    },
    evidenceAlreadyPrompted = false,
  ): Promise<{ draftPromptKind?: ChatEntry['draftPromptKind'] }> => {
    const isDraftMode = Boolean(
      outcome.draftState?.active ||
        outcome.grievanceDraft?.ready_to_prefill ||
        (outcome.clientAction && outcome.clientAction !== 'none'),
    )

    if (isDraftMode) {
      clearActiveHighlight()
      setGuidanceState(null)
    } else {
      if (outcome.guidanceState) {
        setGuidanceState(outcome.guidanceState)
      }
      if (outcome.dynamicGuideAction) {
        runGuideAction(outcome.dynamicGuideAction, activeSid, activeTok)
      }
    }

    if (suppressUiSideEffects) {
      return {}
    }

    if (outcome.clientAction === 'request_live_location') {
      const gpsEpoch = targetDraft?.epoch ?? draftEpochRef.current
      const gpsSessionId = targetDraft?.sessionId ?? activeSid
      const gpsDraftId =
        targetDraft !== undefined ? targetDraft.draftId : activeDraftIdRef.current
      const gpsDraftVer =
        targetDraft !== undefined ? targetDraft.draftVersion : activeDraftVersionRef.current

      // Respect explicit prior GPS decline/dismissal — never re-prompt repeatedly.
      if (gpsRejectedRef.current === true) {
        setMessages((prev) => [
          ...prev,
          {
            id: nextId('gps-skip'),
            role: 'assistant',
            content:
              'I will not request browser GPS access again. Please share the exact Taluka and area/landmark manually.',
          },
        ])
        return {}
      }

      const token = await resolveActiveAuthToken()
      const detected = await tryAutoDetectCurrentAddress(locale, Boolean(token))
      // Fence after async browser permission prompt so a rapid draft/session switch never gets clobbered.
      if (
        draftEpochRef.current !== gpsEpoch ||
        (activeSessionIdRef.current && gpsSessionId !== activeSessionIdRef.current)
      ) {
        return {}
      }
      if (detected.locationOn && (detected.addressText || detected.gpsLocation)) {
        const autoLocality =
          detected.addressText ||
          `${detected.gpsLocation!.latitude.toFixed(5)}, ${detected.gpsLocation!.longitude.toFixed(5)}`
        gpsRejectedRef.current = false
        // Only save human-readable addresses into persistent memory (never raw lat, lng).
        if (detected.addressText) {
          saveCitizenDraftMemory({ locality: detected.addressText }, activeUserId)
        }
        latestGpsRef.current = detected.gpsLocation ?? latestGpsRef.current
        setDraftFlow((prev) => ({
          ...prev,
          locality: autoLocality,
          gpsLocation: detected.gpsLocation ?? prev.gpsLocation,
        }))
        const liveObs = captureSafePageObservation()
        const ctxUpdate: ClientSupportContext = {
          ...buildClientSupportContext(),
          saved_locality: savedAddressDeclinedRef.current ? null : autoLocality,
          gps_available: true,
          gps_latitude: detected.gpsLocation?.latitude ?? null,
          gps_longitude: detected.gpsLocation?.longitude ?? null,
          gps_address: detected.fullDisplayAddress ?? autoLocality,
        }
        try {
          const nextResp = await sendSupportMessage(
            activeSid,
            `Detected live GPS location: ${detected.fullDisplayAddress || autoLocality}`,
            locale,
            pageMeta.context,
            token,
            activeTok,
            liveObs,
            ctxUpdate,
            {
              requestId: nextId('gps'),
              targetDraftId: gpsDraftId,
              expectedDraftVersion: gpsDraftVer,
            },
          )
          const reconciled = applyAuthoritativeDraftResponse(nextResp, gpsEpoch, gpsSessionId)
          if (!reconciled.applied) return {}
          if (nextResp.stale_ignored) {
            setMessages((prev) => [
              ...prev,
              {
                id: nextResp.message_id,
                role: 'assistant',
                content: nextResp.reply,
                intent: nextResp.intent,
              },
            ])
            await refreshAuthoritativeSession(activeSid, activeTok, gpsEpoch)
            return {}
          }
          setMessages((prev) => [
            ...prev,
            {
              id: nextResp.message_id,
              role: 'assistant',
              content: nextResp.reply,
              intent: nextResp.intent,
              citations: nextResp.citations,
              suggestedActions: nextResp.suggested_actions,
              grievanceDraft: nextResp.grievance_draft,
              publicInformation: nextResp.public_information ?? null,
              draftActiveQa: Boolean(
                nextResp.draft_state?.active && nextResp.draft_state.stage === 'gathering_info',
              ),
            },
          ])
          if (nextResp.grievance_draft?.ready_to_prefill) {
            const readyFlow = await buildFlowFromBackendDraft(
              nextResp.grievance_draft,
              detected.gpsLocation,
              nextResp.attach_uploaded_files_to_form ?? true,
            )
            if (
              nextResp.client_action === 'prompt_evidence_upload' &&
              readyFlow.stagedFiles.length === 0
            ) {
              setDraftFlow({ ...readyFlow, step: 'asking_photo_choice' })
              return { draftPromptKind: 'photo_choice' }
            }
            await finalizeAndFillRaiseGrievance(readyFlow)
            return {}
          }
        } catch {
          // Keep user message state cleanly usable if follow-up failed
        }
      } else {
        gpsRejectedRef.current = true
        latestGpsRef.current = null
        const liveObs = captureSafePageObservation()
        const deniedCtx: ClientSupportContext = {
          ...buildClientSupportContext(),
          gps_available: false,
          gps_latitude: null,
          gps_longitude: null,
          gps_address: null,
        }
        try {
          const deniedResp = await sendSupportMessage(
            activeSid,
            detected.permissionState === 'denied'
              ? 'User rejected browser location permission.'
              : 'Device location is unavailable.',
            locale,
            pageMeta.context,
            token,
            activeTok,
            liveObs,
            deniedCtx,
            {
              requestId: nextId('gps-deny'),
              targetDraftId: gpsDraftId,
              expectedDraftVersion: gpsDraftVer,
            },
          )
          const reconciled = applyAuthoritativeDraftResponse(deniedResp, gpsEpoch, gpsSessionId)
          if (!reconciled.applied) return {}
          if (deniedResp.stale_ignored) {
            setMessages((prev) => [
              ...prev,
              {
                id: deniedResp.message_id,
                role: 'assistant',
                content: deniedResp.reply,
                intent: deniedResp.intent,
              },
            ])
            await refreshAuthoritativeSession(activeSid, activeTok, gpsEpoch)
            return {}
          }
          const reminderText = /manual|blank|allow|access/i.test(deniedResp.reply)
            ? deniedResp.reply
            : `${deniedResp.reply} You need to grant location access for auto-location, so I kept Locality / Area blank for you to fill manually.`
          setMessages((prev) => [
            ...prev,
            {
              id: deniedResp.message_id,
              role: 'assistant',
              content: reminderText,
              intent: deniedResp.intent,
              grievanceDraft: deniedResp.grievance_draft,
            },
          ])
          if (
            deniedResp.grievance_draft?.ready_to_prefill &&
            deniedResp.client_action === 'prefill_grievance_form'
          ) {
            const readyFlow = await buildFlowFromBackendDraft(deniedResp.grievance_draft, null)
            await finalizeAndFillRaiseGrievance(readyFlow)
          }
        } catch {
          setMessages((prev) => [
            ...prev,
            {
              id: nextId('gps-deny'),
              role: 'assistant',
              content:
                'You need to give browser location permission to auto-fill your location. Since location access was declined, I have left Locality / Area blank so you can fill it manually.',
            },
          ])
        }
      }
      return {}
    }

    if (outcome.grievanceDraft?.ready_to_prefill) {
      const readyFlow = await buildFlowFromBackendDraft(
        outcome.grievanceDraft,
        undefined,
        outcome.attachUploadedFilesToForm ?? true,
      )
      const hasEvidence = readyFlow.stagedFiles.length > 0
      const currentEvDecision = getEffectiveEvidenceDecision()
      const alreadyDecided = currentEvDecision !== 'pending' || hasEvidence
      if (hasEvidence && currentEvDecision === 'pending') {
        setEvidenceDecision('attached')
      }
      if (!alreadyDecided) {
        setDraftFlow({ ...readyFlow, step: 'asking_photo_choice' })
        if (!evidenceAlreadyPrompted) {
          setMessages((prev) => {
            if (prev.length > 0 && prev[prev.length - 1]?.draftPromptKind === 'photo_choice') {
              return prev
            }
            return [
              ...prev,
              {
                id: nextId('ask-photo-opt'),
                role: 'assistant',
                content:
                  'Before we review your grievance, would you like to attach an optional evidence photo or PDF document?',
                draftPromptKind: 'photo_choice',
              },
            ]
          })
        }
        return { draftPromptKind: 'photo_choice' }
      }
      handleOpenInlineReview(readyFlow)
      return { draftPromptKind: 'review_draft' }
    }

    return {}
  }

  const advanceDraftWizard = (nextFlow: AgentDraftFlowState) => {
    if (!nextFlow.jurisdictionId && !nextFlow.talukaName) {
      const updated = { ...nextFlow, step: 'asking_taluka' as const }
      setDraftFlow(updated)
      setMessages((prev) => [
        ...prev,
        {
          id: nextId('ask-taluka'),
          role: 'assistant',
          content: `${nextFlow.locality ? `Address detected: ${nextFlow.locality}. ` : ''}Which Taluka / Jurisdiction does this issue belong to? (I will save this for your future grievances.)`,
          draftPromptKind: 'taluka',
        },
      ])
      return
    }

    if (!nextFlow.locality.trim()) {
      const updated = { ...nextFlow, step: 'asking_address' as const }
      setDraftFlow(updated)
      setMessages((prev) => [
        ...prev,
        {
          id: nextId('ask-addr'),
          role: 'assistant',
          content:
            'Your current location is off or unavailable, and I do not have a saved address yet. Please share your street, ward, or landmark address (I will store it for future needs).',
          draftPromptKind: 'address',
        },
      ])
      return
    }

    saveCitizenDraftMemory(
      {
        ...(nextFlow.jurisdictionId ? { jurisdictionId: nextFlow.jurisdictionId } : {}),
        ...(nextFlow.talukaName ? { talukaName: nextFlow.talukaName } : {}),
        ...(nextFlow.locality ? { locality: nextFlow.locality } : {}),
      },
      activeUserId,
    )

    const updated = { ...nextFlow, step: 'asking_photo_choice' as const }
    const categoryDisplay =
      updated.categoryName ||
      updated.categoryHint ||
      'Not matched yet (please select on the form)'
    setDraftFlow(updated)
    setMessages((prev) => [
      ...prev,
      {
        id: nextId('ask-photo'),
        role: 'assistant',
        content:
          `I have prepared all details:\n` +
          `• Title: ${updated.title}\n` +
          `• Category: ${categoryDisplay}\n` +
          `• Taluka: ${updated.talukaName}\n` +
          `• Address: ${updated.locality}\n\n` +
          `Do you want to upload a photo?`,
        draftPromptKind: 'photo_choice',
      },
    ])
  }

  const runAutoDraftWithIssue = async (
    issueOverride?: string,
    messagesSnapshot?: ChatEntry[],
    seedDraft?: PrefilledGrievanceDraft | null,
  ) => {
    const activeMessages = messagesSnapshot ?? messages
    const resolvedSeed =
      seedDraft ??
      [...activeMessages].reverse().find((m) => Boolean(m.grievanceDraft))?.grievanceDraft ??
      null
    const rawIssueText = (issueOverride ?? extractCitizenIssueText(activeMessages)).trim()
    const issueText = cleanCitizenIssueStatement(rawIssueText)
    if (!issueText || !looksLikeCivicProblem(issueText)) {
      setDraftFlow({ ...INITIAL_DRAFT_FLOW, step: 'collecting_issue' })
      setMessages((prev) => [
        ...prev,
        {
          id: nextId('ask-issue'),
          role: 'assistant',
          content: issueOverride
            ? 'That does not look like a civic grievance description. Please describe the specific civic issue you want to report (for example: fallen electric pole, water leak, or deep pothole).'
            : 'Please briefly describe the civic issue you want to report (for example: fallen electric pole, water leak, or pothole), and I will fill out the Raise Grievance form for you.',
        },
      ])
      return
    }

    setLoading(true)
    try {
      const token = authToken ?? (await getCurrentAccessToken().catch(() => null))
      const hasToken = Boolean(token)

      const existingAiDraft = extractAiDraftFromMessages(activeMessages)
      const hasLangGraphSeed = Boolean(
        resolvedSeed?.title &&
          resolvedSeed.title.trim().length >= 5 &&
          resolvedSeed?.description &&
          resolvedSeed.description.trim().length >= 40 &&
          !isBoilerplateDraftDescription(resolvedSeed.description),
      )
      const fetchAiDraftPromise =
        hasLangGraphSeed ||
        (existingAiDraft.title &&
          existingAiDraft.description &&
          !isBoilerplateDraftDescription(existingAiDraft.description))
          ? Promise.resolve<{ reply: string | null; draft: PrefilledGrievanceDraft | null }>({
              reply: null,
              draft: null,
            })
          : ensureSession()
              .then(({ sid, tok, jwt: sessToken }) =>
                sendSupportMessage(
                  sid,
                  `Draft a formal grievance for this civic issue: "${issueText}". Format strictly with **Title:** <specific title>, **Description:** <detailed 2-3 sentence formal complaint describing safety/impact and urgent action requested>, and **Suggested Department:** <department name>.`,
                  locale,
                  pageMeta.context,
                  sessToken ?? token,
                  tok,
                  captureSafePageObservation(),
                ),
              )
              .then((res) =>
                res.error
                  ? { reply: null, draft: null }
                  : { reply: res.reply, draft: res.grievance_draft ?? null },
              )
              .catch(() => ({ reply: null, draft: null }))

      const hasManualSeedLocation = Boolean(
        resolvedSeed?.taluka_name?.trim() ||
          resolvedSeed?.taluka_hint?.trim() ||
          resolvedSeed?.locality?.trim(),
      )
      const [categories, jurisdictions, detected, aiDraftRes] = await Promise.all([
        hasToken
          ? fetchCategoryCatalog().catch(() => [] as CategoryMasterItem[])
          : Promise.resolve([] as CategoryMasterItem[]),
        hasToken
          ? fetchJurisdictionCatalog().catch(() => [] as JurisdictionItem[])
          : Promise.resolve([] as JurisdictionItem[]),
        hasManualSeedLocation
          ? Promise.resolve({ addressText: undefined as string | undefined, fullDisplayAddress: undefined as string | undefined, gpsLocation: null })
          : tryAutoDetectCurrentAddress(locale, hasToken),
        fetchAiDraftPromise,
      ])
      const effectiveSeed = resolvedSeed ?? aiDraftRes.draft
      const aiDraftReplyText = aiDraftRes.reply

      // Prioritize citizen-supplied manual locality over auto-detected GPS.
      const locality =
        effectiveSeed?.locality?.trim() ||
        detected.addressText?.trim() ||
        ''

      const talukaSearchCorpus = [
        detected.fullDisplayAddress ?? '',
        locality,
        effectiveSeed?.taluka_name ?? '',
        effectiveSeed?.taluka_hint ?? '',
        issueText,
      ]
        .filter(Boolean)
        .join(' ')
      const matchedJurisdiction = matchJurisdictionFromText(talukaSearchCorpus, jurisdictions)

      const resolvedTalukaName =
        matchedJurisdiction?.name ??
        (effectiveSeed?.taluka_name?.trim() || effectiveSeed?.taluka_hint?.trim() || '')
      const resolvedJurisdictionId = matchedJurisdiction?.id ?? ''

      const structured = await generateStructuredDraftText({
        messages: activeMessages,
        issueOverride: issueText,
        addressHint: locality || detected.fullDisplayAddress,
        language: locale,
        hasAuthToken: hasToken,
        aiDraftReplyText,
        langGraphDraft: effectiveSeed,
      })

      const matchedCategory =
        (effectiveSeed?.category_id
          ? categories.find((c) => c.category_id === effectiveSeed.category_id)
          : undefined) ??
        matchCategoryFromCatalog(issueText, categories, {
          categoryHint:
            structured.categoryHint ??
            effectiveSeed?.subcategory ??
            effectiveSeed?.category_name ??
            effectiveSeed?.category_hint,
          departmentHint: structured.departmentHint ?? effectiveSeed?.department_name,
        })

      advanceDraftWizard({
        step: 'idle',
        title: structured.title,
        description: structured.description,
        categoryName: matchedCategory?.category_name ?? effectiveSeed?.category_name ?? '',
        categoryId: matchedCategory?.category_id ?? effectiveSeed?.category_id ?? '',
        categoryHint: structured.categoryHint ?? matchedCategory?.subcategory,
        departmentHint:
          structured.departmentHint ??
          matchedCategory?.responsible_department_name ??
          effectiveSeed?.department_name,
        jurisdictionId: resolvedJurisdictionId,
        talukaName: resolvedTalukaName,
        locality,
        gpsLocation: detected.gpsLocation ?? null,
        stagedFiles: [],
        photoError: null,
        categories,
        jurisdictions,
      })
    } finally {
      setLoading(false)
    }
  }

  const handleSelectTalukaAnswer = (talukaText: string) => {
    const clean = talukaText.trim()
    if (!clean) return
    const matched = matchJurisdictionFromText(clean, draftFlow.jurisdictions)
    const jurisdictionId = matched?.id ?? ''
    const talukaName = matched?.name ?? clean
    saveCitizenDraftMemory(
      {
        ...(jurisdictionId ? { jurisdictionId } : {}),
        talukaName,
      },
      activeUserId,
    )
    setMessages((prev) => [...prev, { id: nextId('u-taluka'), role: 'citizen', content: talukaName }])
    advanceDraftWizard({
      ...draftFlow,
      jurisdictionId,
      talukaName,
    })
  }

  const handleAddressAnswer = (addressText: string) => {
    const clean = addressText.trim().slice(0, 200)
    if (clean.length < 2) {
      setMessages((prev) => [
        ...prev,
        {
          id: nextId('addr-err'),
          role: 'assistant',
          content: 'Please enter a valid street, ward, or landmark (at least 2 characters).',
          draftPromptKind: 'address',
        },
      ])
      return
    }
    saveCitizenDraftMemory({ locality: clean }, activeUserId)
    advanceDraftWizard({
      ...draftFlow,
      locality: clean,
    })
  }

  const handleRetryLocationForAddress = async () => {
    setLoading(true)
    try {
      const token = authToken ?? (await getCurrentAccessToken().catch(() => null))
      const detected = await tryAutoDetectCurrentAddress(locale, Boolean(token))
      if (detected.locationOn && (detected.addressText || detected.gpsLocation)) {
        const autoLocality =
          detected.addressText ||
          `${detected.gpsLocation!.latitude.toFixed(5)}, ${detected.gpsLocation!.longitude.toFixed(5)}`
        // Only save human-readable addresses into persistent memory (never raw lat, lng).
        if (detected.addressText) {
          saveCitizenDraftMemory({ locality: detected.addressText }, activeUserId)
        }
        setMessages((prev) => [
          ...prev,
          { id: nextId('u-gps'), role: 'citizen', content: `Detected address: ${autoLocality}` },
        ])
        advanceDraftWizard({
          ...draftFlow,
          locality: autoLocality,
          gpsLocation: detected.gpsLocation ?? draftFlow.gpsLocation,
        })
      } else {
        setMessages((prev) => [
          ...prev,
          {
            id: nextId('gps-fail'),
            role: 'assistant',
            content:
              'Location permission is still off or unavailable. Please type your street/ward address below.',
            draftPromptKind: 'address',
          },
        ])
      }
    } finally {
      setLoading(false)
    }
  }

  const handlePhotoChoice = async (wantsPhoto: boolean) => {
    setMessages((prev) => [
      ...prev,
      {
        id: nextId('u-photo'),
        role: 'citizen',
        content: wantsPhoto ? 'Yes, upload photo' : 'No, continue without file',
      },
    ])
    if (!wantsPhoto) {
      setEvidenceDecision('declined')
      handleOpenInlineReview(draftFlow)
      return
    }
    setDraftFlow((prev) => ({ ...prev, step: 'uploading_photo', photoError: null }))
    setMessages((prev) => [
      ...prev,
      {
        id: nextId('prompt-upload'),
        role: 'assistant',
        content:
          'Please upload your photo(s) or PDF document(s) below (JPG, PNG, WEBP, or PDF up to 10 MB). When ready, click "Continue to Review".',
        draftPromptKind: 'upload_photo',
      },
    ])
  }

  const handleDraftPhotoSelected = (event: React.ChangeEvent<HTMLInputElement>) => {
    const chosen = Array.from(event.target.files ?? [])
    event.target.value = ''
    if (chosen.length === 0) return
    setEvidenceDecision('attached')

    setDraftFlow((prev) => {
      const remaining = Math.max(0, MAX_EVIDENCE_FILES_PER_GRIEVANCE - prev.stagedFiles.length)
      if (remaining <= 0) {
        return {
          ...prev,
          photoError: `Maximum ${MAX_EVIDENCE_FILES_PER_GRIEVANCE} files allowed per grievance.`,
        }
      }
      const nextFiles = [...prev.stagedFiles]
      let errMsg: string | null = null
      for (const file of chosen.slice(0, remaining)) {
        const errCode = validateClientEvidenceFile(file)
        if (errCode) {
          errMsg =
            errCode === 'too_large'
              ? `${file.name} exceeds 10 MB.`
              : `${file.name} is not a supported JPG/PNG/WEBP/PDF file.`
          continue
        }
        nextFiles.push(file)
      }
      return { ...prev, stagedFiles: nextFiles, photoError: errMsg }
    })
  }

  // Keep assistant overlay draft summary title/version in sync with parent form patch & Undo receipts.
  useEffect(() => {
    if (typeof window === 'undefined') return
    const onFormSynced = (ev: Event) => {
      const d = (
        ev as CustomEvent<{
          session_id: string
          draft_id: string
          draft_version: number
          title: string | null
          changed_fields: string[]
        }>
      ).detail
      if (!d || !d.draft_id) return
      setDraftSummaries((prev) =>
        prev.map((item) => {
          if (item.draft_id !== d.draft_id) return item
          return {
            ...item,
            draft_version: d.draft_version,
            ...(d.changed_fields.includes('title') && d.title ? { title: d.title } : {}),
          }
        }),
      )
      setDraftFlow((prev) =>
        d.changed_fields.includes('title') && d.title ? { ...prev, title: d.title } : prev,
      )
    }
    window.addEventListener('loksuno:draft-form-synced', onFormSynced)
    return () => window.removeEventListener('loksuno:draft-form-synced', onFormSynced)
  }, [])

  const triggerDraftWorkflowFromButton = (seedDraft?: PrefilledGrievanceDraft | null) => {
    if (loading) return
    const persistedReady = Boolean(
      seedDraft &&
        seedDraft.ready_to_prefill === true &&
        seedDraft.title &&
        seedDraft.title.trim().length >= 3 &&
        seedDraft.description &&
        seedDraft.description.trim().length >= 20 &&
        !isBoilerplateDraftDescription(seedDraft.description),
    )
    if (persistedReady && seedDraft) {
      // Reopen exact persisted ready draft directly without calling GPS or re-running the LLM,
      // preserving Section 3 optional fields, staged session attachments, and catalogs.
      void buildFlowFromBackendDraft(seedDraft, null).then((flow) =>
        finalizeAndFillRaiseGrievance(flow),
      )
      return
    }
    const entry: ChatEntry = {
      id: nextId('u-draft'),
      role: 'citizen',
      content: 'Draft the grievance for me',
    }
    const snapshot = [...messages, entry]
    setMessages(snapshot)
    void runAutoDraftWithIssue(undefined, snapshot, seedDraft)
  }

  const handleChatFilesSelected = (e: React.ChangeEvent<HTMLInputElement>) => {
    const picked = Array.from(e.target.files ?? [])
    e.target.value = ''
    if (picked.length === 0) return

    const accepted: File[] = [...pendingAttachments]
    const errors: string[] = []
    for (const file of picked) {
      if (accepted.length >= MAX_EVIDENCE_FILES_PER_GRIEVANCE) {
        errors.push(`${file.name}: max ${MAX_EVIDENCE_FILES_PER_GRIEVANCE} files allowed per message.`)
        continue
      }
      const err = validateClientEvidenceFile(file)
      if (err) {
        errors.push(`${file.name}: ${err}`)
        continue
      }
      const dup = accepted.some(
        (existing) => existing.name === file.name && existing.size === file.size,
      )
      if (!dup) {
        accepted.push(file)
      }
    }
    setPendingAttachments(accepted)
    setAttachmentInputError(
      errors.length > 0
        ? `${errors.join(' ')} You can still upload valid evidence manually on the grievance form.`
        : null,
    )
  }

  const handleRemovePendingAttachment = (index: number) => {
    setPendingAttachments((prev) => prev.filter((_, idx) => idx !== index))
    setAttachmentInputError(null)
  }

  const handleSend = async (
    textToSend?: string,
    tourHint?: string,
    options?: { isRetry?: boolean },
  ) => {
    const trimmed = (textToSend ?? input).trim()
    const filesToSend = textToSend ? [] : pendingAttachments
    if ((!trimmed && filesToSend.length === 0) || loading) return
    if (!textToSend) {
      setInput('')
      if (filesToSend.length > 0) {
        setPendingAttachments([])
        setAttachmentInputError(null)
      }
    }

    const displayMessage =
      trimmed || `Uploaded ${filesToSend.length} attachment(s) for review.`
    const userEntry: ChatEntry = {
      id: nextId('u'),
      role: 'citizen',
      content: displayMessage,
      draftId: activeDraftIdRef.current,
      attachments:
        filesToSend.length > 0
          ? filesToSend.map((file) => ({
              filename: file.name,
              fileKind:
                file.type === 'application/pdf' || file.name.toLowerCase().endsWith('.pdf')
                  ? 'pdf'
                  : 'image',
            }))
          : undefined,
    }
    const snapshot = options?.isRetry ? messages : [...messages, userEntry]
    if (!options?.isRetry) {
      setMessages(snapshot)
    }

    const locRefusal = detectExplicitLocationRefusal(trimmed)
    if (locRefusal.declineGps) {
      gpsRejectedRef.current = true
      latestGpsRef.current = null
      setDraftFlow((prev) => ({ ...prev, gpsLocation: null }))
    }
    if (locRefusal.declineSaved) {
      savedAddressDeclinedRef.current = true
    }

    if (filesToSend.length === 0) {
      if (draftFlow.step === 'collecting_issue') {
        if (/^(cancel|stop|abort|never\s*mind|skip|रद्द|थांबा)$/i.test(trimmed)) {
          setDraftFlow((prev) => ({ ...prev, step: 'idle' }))
          setMessages((prev) => [
            ...prev,
            {
              id: nextId('a-cancel-issue'),
              role: 'assistant',
              content: 'Okay, I cancelled drafting the grievance.',
            },
          ])
          return
        }
        await runAutoDraftWithIssue(trimmed, snapshot)
        return
      }
      if (draftFlow.step === 'asking_taluka') {
        if (/^(cancel|stop|abort|never\s*mind|skip|रद्द|थांबा)$/i.test(trimmed)) {
          setDraftFlow((prev) => ({ ...prev, step: 'idle' }))
          setMessages((prev) => [
            ...prev,
            {
              id: nextId('a-cancel'),
              role: 'assistant',
              content: 'Okay, I cancelled the location step without saving that text.',
            },
          ])
          return
        }
        const userOptedOutOfSaving = /\b(?:don['’]?t|do\s+not|never)\s+save\b/i.test(trimmed)
        const cleanedTaluka = sanitizeLocalityText(trimmed)
        const matched = matchJurisdictionFromText(cleanedTaluka || trimmed, draftFlow.jurisdictions)
        const jurisdictionId = matched?.id ?? ''
        const talukaName = matched?.name ?? (cleanedTaluka || trimmed)
        if (!userOptedOutOfSaving) {
          saveCitizenDraftMemory(
            {
              ...(jurisdictionId ? { jurisdictionId } : {}),
              talukaName,
            },
            activeUserId,
          )
        }
        advanceDraftWizard({ ...draftFlow, jurisdictionId, talukaName })
        return
      }
      if (draftFlow.step === 'asking_address') {
        if (/^(cancel|stop|abort|never\s*mind|skip|रद्द|थांबा)$/i.test(trimmed)) {
          setDraftFlow((prev) => ({ ...prev, step: 'idle' }))
          setMessages((prev) => [
            ...prev,
            {
              id: nextId('a-cancel'),
              role: 'assistant',
              content: 'Okay, I cancelled the address step without saving that text.',
            },
          ])
          return
        }
        handleAddressAnswer(trimmed)
        return
      }
      if (draftFlow.step === 'asking_photo_choice') {
        const decision = classifyEvidenceChoice(trimmed)
        if (decision === 'accept') {
          if (!textToSend) {
            // Already appended citizen bubble in snapshot; transition straight to upload prompt
            setDraftFlow((prev) => ({ ...prev, step: 'uploading_photo', photoError: null }))
            setMessages((prev) => [
              ...prev,
              {
                id: nextId('prompt-upload'),
                role: 'assistant',
                content:
                  'Please upload your photo(s) or PDF document(s) below (JPG, PNG, WEBP, or PDF up to 10 MB). When ready, click "Fill Grievance Form".',
                draftPromptKind: 'upload_photo',
              },
            ])
          } else {
            await handlePhotoChoice(true)
          }
          return
        }
        if (decision === 'decline') {
          await finalizeAndFillRaiseGrievance(draftFlow)
          return
        }
        if (decision === 'question_or_edit') {
          // Exit the local photo trap so the backend LangGraph agent answers the question or edit!
          setDraftFlow((prev) => ({ ...prev, step: 'idle' }))
        } else {
          setMessages((prev) => [
            ...prev,
            {
              id: nextId('clarify-photo'),
              role: 'assistant',
              content:
                'Would you like to attach a supporting photo before reviewing the form? Reply Yes to upload, No to continue without one, or ask a question.',
              draftPromptKind: 'photo_choice',
            },
          ])
          return
        }
      }
      if (draftFlow.step === 'uploading_photo') {
        if (isEvidenceUploadDoneIntent(trimmed)) {
          await finalizeAndFillRaiseGrievance(draftFlow)
          return
        }
      }
      if (/^(please )?(draft|fill)( the)? grievance/i.test(trimmed)) {
        await runAutoDraftWithIssue(undefined, snapshot)
        return
      }
      const lastAssistant = [...messages].reverse().find((m) => m.role === 'assistant')
      if (
        lastAssistant?.canDraftGrievance &&
        /^(yes|yeah|yep|sure|ok|okay|haan|ha|ho|please do|draft it|yes please)\b/i.test(trimmed)
      ) {
        await runAutoDraftWithIssue(undefined, snapshot)
        return
      }
    }

    const persistMidChatOfflineDraft = async (
      pendingText: string,
      pendingFiles: File[],
    ): Promise<boolean> => {
      if (!activeUserId) return false
      const latestDraftFromMsgs = extractAiDraftFromMessages(snapshot)
      const latestMsgDraft =
        [...snapshot].reverse().find((m) => m.grievanceDraft)?.grievanceDraft ?? null
      const combinedDescription =
        draftFlow.description.trim() ||
        latestMsgDraft?.description?.trim() ||
        latestDraftFromMsgs?.description?.trim() ||
        snapshot
          .filter((m) => m.role === 'citizen' && m.content.trim().length >= 8)
          .map((m) => m.content.trim())
          .join('\n')
          .slice(0, 4500)
      const combinedTitle =
        draftFlow.title.trim() ||
        latestMsgDraft?.title?.trim() ||
        latestDraftFromMsgs?.title?.trim() ||
        (looksLikeCivicProblem(pendingText) ? pendingText.slice(0, 120) : '')
      const allFiles = mergeUniqueFiles(
        draftFlow.stagedFiles,
        mergeUniqueFiles(sessionAttachableFilesRef.current, pendingFiles),
      )
      const saved = await mergeOfflineDraftUpdate(
        activeUserId,
        {
          title: combinedTitle,
          description: combinedDescription,
          categoryId: draftFlow.categoryId || latestMsgDraft?.category_id || '',
          categoryName:
            draftFlow.categoryName ||
            latestMsgDraft?.category_name ||
            latestMsgDraft?.category_hint ||
            '',
          jurisdictionId: draftFlow.jurisdictionId || latestMsgDraft?.jurisdiction_id || '',
          locality: draftFlow.locality || latestMsgDraft?.locality || '',
          incidentDate: draftFlow.incidentDate || latestMsgDraft?.incident_date || '',
          incidentDuration: (draftFlow.incidentDuration ||
            latestMsgDraft?.incident_duration ||
            '') as IncidentDurationCode | '',
          referenceNumber:
            draftFlow.referenceNumber || latestMsgDraft?.reference_number || '',
          desiredOutcome:
            draftFlow.desiredOutcome || latestMsgDraft?.desired_outcome || '',
          locationPin: draftFlow.gpsLocation
            ? {
                lat: draftFlow.gpsLocation.latitude,
                lng: draftFlow.gpsLocation.longitude,
                accuracyMetres: draftFlow.gpsLocation.accuracyMetres,
                capturedAt: draftFlow.gpsLocation.capturedAt,
                displayAddress: draftFlow.gpsLocation.displayAddress ?? null,
              }
            : undefined,
          offlineState: 'incomplete_offline',
          pendingChatMessages: pendingText
            ? [{ id: nextId('off-msg'), text: pendingText, createdAt: new Date().toISOString() }]
            : undefined,
        },
        'chat',
        allFiles,
      ).catch(() => null)
      return Boolean(saved)
    }

    if (typeof navigator !== 'undefined' && navigator.onLine === false) {
      reportNetworkFailure('navigator_offline')
      const savedLocally = await persistMidChatOfflineDraft(trimmed, filesToSend)
      setMessages((prev) => [
        ...prev,
        {
          id: nextId('offline'),
          role: 'assistant',
          intent: 'offline_saved',
          content: savedLocally
            ? 'You are offline. Your chat details and this message were saved on this device as an incomplete draft. Open the manual form to continue or retry once connection returns.'
            : 'You are offline. Live assistant replies are paused until connection returns. Please use the manual form to save a draft locally.',
          canDraftGrievance: false,
          errorRetryText: trimmed,
        },
      ])
      return
    }

    const inFlightId = nextId('inflight')
    let handledOfflineAbort = false
    const onOfflineDuringSend = () => {
      if (handledOfflineAbort) return
      handledOfflineAbort = true
      reportNetworkFailure('navigator_offline')
      setLoading(false)
      void persistMidChatOfflineDraft(trimmed, filesToSend).then((savedLocally) => {
        setMessages((prev) => {
          if (prev.some((m) => m.id === `${inFlightId}-off`)) return prev
          return [
            ...prev,
            {
              id: `${inFlightId}-off`,
              role: 'assistant',
              intent: 'offline_saved',
              content: savedLocally
                ? 'Connection dropped mid-chat. Every detail entered so far and this message were saved locally as an incomplete draft. Open the manual form to continue or retry once connection returns.'
                : 'Connection dropped mid-chat. Please open the manual form to save your draft locally or retry when back online.',
              canDraftGrievance: false,
              errorRetryText: trimmed,
            },
          ]
        })
      })
    }
    if (typeof window !== 'undefined') {
      window.addEventListener('offline', onOfflineDuringSend, { once: true })
    }

    setLoading(true)

    try {
      const { sid, tok, jwt } = await ensureSession()
      let activeSid = sid
      let activeTok = tok
      const liveObs = captureSafePageObservation()

      // When a grievance draft is bound to the open NewGrievanceScreen form, route natural-language
      // messages through the typed selective edit proposal endpoint FIRST so requested single-field
      // edits never trigger full re-prefill or overwrite unrequested fields.
      const boundSnap = getActiveBoundFormSnapshot(activeUserId)
      const isOnReportForm =
        typeof window !== 'undefined' &&
        (window.location.pathname.startsWith('/portal/report') ||
          new URLSearchParams(window.location.search).get('view') === 'new_grievance')
      if (
        isOnReportForm &&
        boundSnap &&
        boundSnap.sessionId === activeSid &&
        filesToSend.length === 0
      ) {
        const editRes = await proposeDraftEdit(
          boundSnap.sessionId,
          boundSnap.draftId,
          {
            expected_version: boundSnap.draftVersion,
            instruction: trimmed,
            current_form_snapshot: boundSnap.fields,
            language_hint: locale,
          },
          jwt,
          activeTok,
        )
        if (editRes.is_selective_edit) {
          syncDraftMeta(editRes.draft_summaries, editRes.draft_id, editRes.draft_version)
          if (editRes.applied) {
            window.dispatchEvent(new CustomEvent(DRAFT_PATCHED_EVENT, { detail: editRes }))
          } else if (editRes.requires_confirmation) {
            window.dispatchEvent(new CustomEvent(DRAFT_PATCH_CONFIRM_EVENT, { detail: editRes }))
          }
          setMessages((prev) => [
            ...prev,
            {
              id: nextId('edit-reply'),
              role: 'assistant',
              content:
                editRes.assistant_reply ||
                (editRes.applied
                  ? 'Draft updated selectively.'
                  : 'No fields were changed.'),
              intent: 'support.draft_field_patch',
            },
          ])
          return
        }
      }

      let resp: Awaited<ReturnType<typeof sendSupportMessage>>
      const clientCtx = buildClientSupportContext()
      const requestEpoch = draftEpochRef.current
      const requestId = nextId('req')
      const requestExtras = {
        requestId,
        targetDraftId: activeDraftIdRef.current,
        expectedDraftVersion: activeDraftVersionRef.current,
      }
      const sendRequest = (targetSid: string, targetJwt: string | null, targetTok: string | null) =>
        filesToSend.length > 0
          ? sendSupportMessageWithAttachments(
              targetSid,
              trimmed,
              filesToSend,
              locale,
              pageMeta.context,
              targetJwt,
              targetTok,
              liveObs,
              clientCtx,
              requestExtras,
            )
          : sendSupportMessage(
              targetSid,
              trimmed,
              locale,
              pageMeta.context,
              targetJwt,
              targetTok,
              liveObs,
              clientCtx,
              requestExtras,
            )

      try {
        resp = await sendRequest(sid, jwt, tok)
      } catch (err) {
        const msg = err instanceof Error ? err.message.toLowerCase() : ''
        if (msg.includes('404') || msg.includes('not found') || msg.includes('session_not_found')) {
          const fresh = await ensureSession(true)
          activeSid = fresh.sid
          activeTok = fresh.tok
          resp = await sendRequest(fresh.sid, fresh.jwt, fresh.tok)
        } else {
          throw err
        }
      }

      // Reconcile authoritative draft metadata across ALL responses (including stale_ignored),
      // while strictly discarding late responses after a newer local draft/session transition.
      const prevActiveDraftId = activeDraftIdRef.current
      const reconciled = applyAuthoritativeDraftResponse(resp, requestEpoch, activeSid)
      if (!reconciled.applied) {
        return
      }
      // If the backend forked/switched to a brand-new draft, clear any stale inline review card
      // and photo decision so the previous completed draft never leaks into the new issue.
      if (
        prevActiveDraftId &&
        resp.active_draft_id &&
        resp.active_draft_id !== prevActiveDraftId
      ) {
        setDraftFlow(INITIAL_DRAFT_FLOW)
        evidenceDecisionRef.current = 'pending'
      }
      if (resp.stale_ignored) {
        setMessages((prev) => [
          ...prev,
          {
            id: resp.message_id,
            role: 'assistant',
            content: `${resp.reply} Your message was kept below so you can retry against the latest draft.`,
            intent: resp.intent,
            errorRetryText: trimmed,
          },
        ])
        await refreshAuthoritativeSession(activeSid, activeTok, requestEpoch)
        return
      }

      if (filesToSend.length > 0) {
        const attMetaByName = new Map<string, SessionAttachmentSummary>(
          (resp.attachments ?? []).map((att) => [att.filename, att]),
        )
        const attachableLocal = filesToSend.filter((file) => {
          const meta = attMetaByName.get(file.name)
          if (!meta) return !validateClientEvidenceFile(file)
          return meta.attachable_to_form && meta.attachment_purpose !== 'receipt_status'
        })
        if (attachableLocal.length > 0) {
          sessionAttachableFilesRef.current = mergeUniqueFiles(
            sessionAttachableFilesRef.current,
            attachableLocal,
          )
        }
      }

      const failedAttachmentNotices = (resp.attachments ?? [])
        .filter((att) => att.analysis_status === 'failed' || att.analysis_status === 'rejected')
        .map((att) => `${att.filename}: ${att.error_reason || 'could not be processed'}`)
      // B05: Never fall back to the first registered quickAction tour when backend gave no tourId.
      const detectedTour = resp.guide_instruction?.tour_id ?? tourHint ?? undefined

      const isActiveQa = Boolean(
        resp.draft_state?.active && resp.draft_state.stage === 'gathering_info',
      )
      const offersLocation = Boolean(
        isActiveQa &&
          !draftFlow.gpsLocation &&
          resp.draft_state?.missing_fields?.some((f) => /loc|gps|address|taluka/i.test(f)),
      )
      const canOfferDraft =
        !isActiveQa &&
        !resp.grievance_draft?.ready_to_prefill &&
        resp.intent !== 'support.personal_grievance_status' &&
        resp.intent !== 'support.emergency' &&
        (Boolean(resp.grievance_draft) ||
          resp.intent === 'support.submission_guidance' ||
          resp.suggested_actions?.some((a) => a.topic_id === 'submit_grievance') ||
          looksLikeDraftOfferReply(resp.reply) ||
          looksLikeCivicProblem(trimmed))
      const entryId = resp.message_id
      const currentDraftIdForTurn = resp.active_draft_id ?? activeDraftIdRef.current ?? null
      const draftCitizenMessages = messages
        .filter((m) => m.role === 'citizen')
        .filter((m) => !currentDraftIdForTurn || !m.draftId || m.draftId === currentDraftIdForTurn)
      const citizenHistoryText = `${trimmed} ${draftCitizenMessages
        .map((m) => m.content)
        .join(' ')}`
      const hasDurationAnswer =
        /\b(started\s+today|2\s*[–-]\s*3\s*days|about\s+a\s+week|more\s+than\s+2\s+weeks|\d+\s*(?:day|week|month|hour)s?\b|yesterday|last\s+(?:night|week|month))\b/i.test(
          citizenHistoryText,
        )
      const draftNeedsDurationFirst = Boolean(
        resp.grievance_draft?.ready_to_prefill && !hasDurationAnswer,
      )
      const shouldPromptEvidence = Boolean(
        resp.grievance_draft?.ready_to_prefill &&
          !draftNeedsDurationFirst &&
          getEffectiveEvidenceDecision() === 'pending' &&
          sessionAttachableFilesRef.current.length === 0 &&
          draftFlow.stagedFiles.length === 0,
      )
      setMessages((prev) => [
        ...prev,
        {
          id: entryId,
          role: 'assistant',
          content: draftNeedsDurationFirst
            ? 'How long has this issue been happening?'
            : resp.reply,
          intent: resp.intent,
          citations: resp.citations,
          suggestedActions: resp.suggested_actions,
          grievanceDraft: resp.grievance_draft,
          publicInformation: resp.public_information ?? null,
          tourId: detectedTour,
          canDraftGrievance: canOfferDraft,
          draftActiveQa: draftNeedsDurationFirst ? true : isActiveQa,
          draftId: currentDraftIdForTurn,
          draftVersion: resp.draft_state?.version ?? null,
          draftOfferLiveLocation: draftNeedsDurationFirst ? false : offersLocation,
          attachmentWarning:
            failedAttachmentNotices.length > 0
              ? `Could not attach/process: ${failedAttachmentNotices.join('; ')}. Please upload manually on the grievance form.`
              : undefined,
          draftPromptKind: shouldPromptEvidence ? 'photo_choice' : undefined,
          errorRetryText: resp.error?.retryable ? trimmed : undefined,
        },
      ])

      if (draftNeedsDurationFirst) {
        return
      }

      await handleAgentResponseArbitration(
        {
          intent: resp.intent,
          replyText: resp.reply,
          dynamicGuideAction: resp.dynamic_guide_action,
          guidanceState: resp.guidance_state,
          grievanceDraft: resp.grievance_draft,
          draftState: resp.draft_state,
          clientAction: resp.client_action,
          attachUploadedFilesToForm: resp.attach_uploaded_files_to_form,
        },
        activeSid,
        activeTok,
        false,
        {
          draftId: resp.active_draft_id ?? activeDraftIdRef.current,
          draftVersion: resp.draft_version ?? activeDraftVersionRef.current,
          sessionId: activeSid,
          epoch: requestEpoch,
        },
        shouldPromptEvidence,
      )
    } catch (err) {
      if (handledOfflineAbort) {
        return
      }
      if (isLikelyNetworkError(err)) {
        reportNetworkFailure(
          typeof navigator !== 'undefined' && navigator.onLine === false
            ? 'navigator_offline'
            : 'network_error',
        )
        const savedLocally = await persistMidChatOfflineDraft(trimmed, filesToSend)
        setMessages((prev) => {
          if (prev.some((m) => m.id === `${inFlightId}-off`)) return prev
          return [
            ...prev,
            {
              id: `${inFlightId}-off`,
              role: 'assistant',
              intent: 'offline_saved',
              content: savedLocally
                ? 'Connection dropped or the authentication service is unreachable offline. Every detail entered so far and this message were saved locally as an incomplete draft. Open the manual form to continue or retry once connection returns.'
                : 'You appear to be offline and live support is temporarily paused. Open the manual form to save a draft locally or retry once connection returns.',
              canDraftGrievance: false,
              errorRetryText: trimmed,
            },
          ]
        })
        return
      }
      const detail = err instanceof Error && err.message.trim() ? ` (${err.message.trim()})` : ''
      setMessages((prev) => [
        ...prev,
        {
          id: nextId('err'),
          role: 'assistant',
          content: `Unable to reach the support service right now${detail}. Please retry or use the navigation menu.`,
          canDraftGrievance: looksLikeCivicProblem(trimmed),
          errorRetryText: trimmed,
        },
      ])
    } finally {
      if (typeof window !== 'undefined') {
        window.removeEventListener('offline', onOfflineDuringSend)
      }
      setLoading(false)
    }
  }

  const currentHistoryIdRef = useRef<string>(`chat-${Date.now()}`)
  const [savedChats, setSavedChats] = useState<SavedSahayakConversation[]>([])
  const [showHistoryMenu, setShowHistoryMenu] = useState(false)

  useEffect(() => {
    let active = true
    // Purge previous user's local chat cache on account switch
    if (prevUserIdRef.current && prevUserIdRef.current !== activeUserId) {
      purgeUserChatHistory(prevUserIdRef.current)
    }
    setSavedChats(loadSavedConversations(activeUserId))
    // Rehydrate recent conversations from canonical backend even when localStorage is empty
    void (async () => {
      const jwt = await resolveActiveAuthToken()
      if (!jwt || !active) return
      try {
        const serverSessions = await listSupportSessions(jwt, 20)
        if (!active || !Array.isArray(serverSessions)) return
        setSavedChats((localList) => {
          const merged: SavedSahayakConversation[] = []
          for (const s of serverSessions) {
            merged.push({
              id: `srv-${s.session_id}`,
              sessionId: s.session_id,
              title: s.title || 'Conversation',
              activeDraftId: s.active_draft_id ?? null,
              draftVersion: s.draft_version ?? null,
              messageCount: s.message_count,
              messages: [],
              updatedAt: new Date(s.last_activity_at).getTime() || Date.now(),
              expiresAt: new Date(s.expires_at).getTime() || Date.now() + 86_400_000,
            })
          }
          return dedupeSavedConversations([...merged, ...localList])
        })
      } catch {
        // Offline or unauthenticated; keep expiring local cache only
      }
    })()
    return () => {
      active = false
    }
  }, [activeUserId, resolveActiveAuthToken])

  useEffect(() => {
    if (messages.length === 0) return
    if (sessionId) {
      currentHistoryIdRef.current = `srv-${sessionId}`
    }
    const updated = upsertSavedConversation(activeUserId, {
      id: currentHistoryIdRef.current,
      sessionId: sessionId,
      activeDraftId: activeDraftIdRef.current,
      draftVersion: activeDraftVersionRef.current,
      messages,
    })
    setSavedChats(updated)
  }, [activeUserId, activeDraftId, messages, sessionId])

  const handleResumeConversation = async (conv: SavedSahayakConversation) => {
    const reqSeq = ++resumeReqSeqRef.current
    cancelSpeechWithState(true)
    currentHistoryIdRef.current = conv.id
    setShowHandoff(false)
    setShowHistoryMenu(false)

    if (conv.sessionId) {
      setLoading(true)
      try {
        const jwt = await resolveActiveAuthToken()
        const res = await resumeSupportSession(conv.sessionId, jwt, null)
        if (reqSeq !== resumeReqSeqRef.current) return
        currentHistoryIdRef.current = `srv-${res.session_id}`
        applyAuthoritativeSession(res, null)
        return
      } catch {
        if (reqSeq !== resumeReqSeqRef.current) return
        // Fall back honestly to preview cache if server resume fails temporarily
      } finally {
        if (reqSeq === resumeReqSeqRef.current) {
          setLoading(false)
        }
      }
    }

    syncSessionId(conv.sessionId)
    setMessages(conv.messages)
    latestGpsRef.current = null
    gpsRejectedRef.current = null
    evidenceDecisionRef.current = 'pending'
    setDraftFlow(INITIAL_DRAFT_FLOW)
  }

  const handleNewConversation = () => {
    if (messages.length > 0) {
      const updated = upsertSavedConversation(activeUserId, {
        id: currentHistoryIdRef.current,
        sessionId: sessionId,
        messages,
      })
      setSavedChats(updated)
    }
    currentHistoryIdRef.current = `chat-${Date.now()}-${Math.random().toString(36).slice(2, 7)}`
    setShowHistoryMenu(false)
    cancelSpeechWithState(true)
    speechPlaybackRef.current = null
    audioPlaybackRef.current = null
    syncSessionId(null)
    setAnonToken(null)
    setMessages([])
    setActiveTicket(null)
    setShowHandoff(false)
    setAudioUrl(null)
    latestGpsRef.current = null
    gpsRejectedRef.current = null
    evidenceDecisionRef.current = 'pending'
    savedAddressDeclinedRef.current = false
    sessionAttachableFilesRef.current = []
    setPendingAttachments([])
    setAttachmentInputError(null)
    setDraftFlow(INITIAL_DRAFT_FLOW)
    syncDraftMeta([], null, null)
    draftEpochRef.current += 1
    if (typeof window !== 'undefined') {
      window.sessionStorage.removeItem(SESSION_STORAGE_KEY)
    }
  }

  const handleDraftTransition = async (transition: TaskTransitionKind, targetDraftId?: string) => {
    if (loading) return
    const labelMap: Partial<Record<TaskTransitionKind, string>> = {
      new_draft: 'Start another grievance.',
      switch_draft: 'Continue the selected grievance draft.',
      cancel_current: 'Cancel this grievance draft.',
    }
    const text = labelMap[transition] ?? 'Continue drafting.'
    // Fence off any in-flight message or pending GPS prompt BEFORE awaiting the transition.
    const transitionEpoch = draftEpochRef.current + 1
    draftEpochRef.current = transitionEpoch
    const resolvedTargetId = targetDraftId ?? activeDraftIdRef.current
    const targetSummaryVer = resolvedTargetId
      ? draftSummariesRef.current.find((s) => s.draft_id === resolvedTargetId)?.version
      : undefined
    setLoading(true)
    try {
      const { sid, tok, jwt } = await ensureSession()
      const resp = await sendSupportMessage(
        sid,
        text,
        locale,
        pageMeta.context,
        jwt,
        tok,
        captureSafePageObservation(),
        buildClientSupportContext(),
        {
          requestId: nextId('tr'),
          targetDraftId: resolvedTargetId,
          expectedDraftVersion:
            targetSummaryVer ??
            (resolvedTargetId === activeDraftIdRef.current
              ? activeDraftVersionRef.current
              : null),
          taskTransition: transition,
        },
      )
      if (draftEpochRef.current !== transitionEpoch) return
      latestGpsRef.current = null
      gpsRejectedRef.current = null
      savedAddressDeclinedRef.current = false
      if (
        transition === 'new_draft' ||
        transition === 'cancel_current' ||
        transition === 'switch_draft'
      ) {
        if (transition === 'switch_draft' && resp.draft_state) {
          const { flow, confirmedGps } = buildHydratedDraftFlow(
            INITIAL_DRAFT_FLOW,
            resp.draft_state,
          )
          latestGpsRef.current = confirmedGps
          setDraftFlow((prev) => ({
            ...flow,
            categories: prev.categories,
            jurisdictions: prev.jurisdictions,
          }))
        } else {
          setDraftFlow(INITIAL_DRAFT_FLOW)
        }
        sessionAttachableFilesRef.current = []
        setPendingAttachments([])
      }
      applyAuthoritativeDraftResponse(resp, transitionEpoch, sid)
      setMessages((prev) => [
        ...prev,
        { id: nextId('u-trans'), role: 'citizen', content: text },
        { id: resp.message_id, role: 'assistant', content: resp.reply, intent: resp.intent },
      ])
    } catch (err) {
      setMessages((prev) => [
        ...prev,
        {
          id: nextId('e-trans'),
          role: 'assistant',
          content:
            err instanceof Error && err.message.trim()
              ? err.message
              : 'Could not update the active draft right now. Your local draft was preserved — please retry.',
        },
      ])
    } finally {
      setLoading(false)
    }
  }

  const processVoiceBlob = async (blob: Blob) => {
    setLoading(true)
    pauseVoiceMic()
    let startedSpeech = false
    try {
      const { sid, tok, jwt } = await ensureSession()
      let activeSid = sid
      let activeTok = tok
      const liveObs = captureSafePageObservation()
      let voiceRes: Awaited<ReturnType<typeof sendVoiceTurn>>
      const clientCtx = buildClientSupportContext()
      const voiceEpoch = draftEpochRef.current
      const voiceExtras = {
        requestId: nextId('vreq'),
        targetDraftId: activeDraftIdRef.current,
        expectedDraftVersion: activeDraftVersionRef.current,
      }
      try {
        voiceRes = await sendVoiceTurn(
          sid,
          { audioBlob: blob, pageObservation: liveObs, clientContext: clientCtx, ...voiceExtras },
          jwt,
          tok,
        )
      } catch (err) {
        const msg = err instanceof Error ? err.message.toLowerCase() : ''
        if (msg.includes('404') || msg.includes('not found') || msg.includes('session_not_found')) {
          const fresh = await ensureSession(true)
          activeSid = fresh.sid
          activeTok = fresh.tok
          voiceRes = await sendVoiceTurn(
            fresh.sid,
            { audioBlob: blob, pageObservation: liveObs, clientContext: clientCtx, ...voiceExtras },
            fresh.jwt,
            fresh.tok,
          )
        } else {
          throw err
        }
      }
      if (!voiceRes.transcript && !voiceRes.assistant_reply) {
        return
      }
      const voiceReconciled = applyAuthoritativeDraftResponse(voiceRes, voiceEpoch, activeSid)
      if (!voiceReconciled.applied) {
        return
      }
      if (voiceRes.stale_ignored) {
        if (voiceRes.transcript) {
          setMessages((prev) => [
            ...prev,
            { id: nextId('vu'), role: 'citizen', content: voiceRes.transcript },
          ])
        }
        setMessages((prev) => [
          ...prev,
          {
            id: nextId('va-stale'),
            role: 'assistant',
            content: `${voiceRes.assistant_reply} Your message was kept below so you can retry against the latest draft.`,
            intent: voiceRes.intent,
            errorRetryText: voiceRes.transcript || undefined,
          },
        ])
        await refreshAuthoritativeSession(activeSid, activeTok, voiceEpoch)
        return
      }
      if (voiceRes.needs_confirmation && voiceRes.transcript) {
        setInput(voiceRes.transcript)
      }
      if (voiceRes.transcript) {
        setMessages((prev) => [
          ...prev,
          { id: nextId('vu'), role: 'citizen', content: voiceRes.transcript },
        ])
        // Handle voice confirmation during local photo prompt using unified negation-aware parser (B01)
        const liveDraftFlow = draftFlowRef.current
        if (liveDraftFlow.step === 'asking_photo_choice') {
          const decision = classifyEvidenceChoice(voiceRes.transcript)
          if (decision === 'accept') {
            await handlePhotoChoice(true)
            return
          }
          if (decision === 'decline') {
            await finalizeAndFillRaiseGrievance(liveDraftFlow)
            return
          }
          if (decision === 'question_or_edit') {
            setDraftFlow((prev) => ({ ...prev, step: 'idle' }))
          }
        }
        if (
          liveDraftFlow.step === 'uploading_photo' &&
          isEvidenceUploadDoneIntent(voiceRes.transcript)
        ) {
          await finalizeAndFillRaiseGrievance(liveDraftFlow)
          return
        }
      }

      const isActiveVoiceQa = Boolean(
        voiceRes.draft_state?.active && voiceRes.draft_state.stage === 'gathering_info',
      )
      const offersVoiceLocation = Boolean(
        isActiveVoiceQa &&
          !draftFlowRef.current.gpsLocation &&
          voiceRes.draft_state?.missing_fields?.some((f) => /loc|gps|address|taluka/i.test(f)),
      )
      if (voiceRes.assistant_reply) {
        const canOfferVoiceDraft =
          voiceRes.intent !== 'support.personal_grievance_status' &&
          voiceRes.intent !== 'support.emergency' &&
          (Boolean(voiceRes.grievance_draft) ||
            voiceRes.intent === 'support.submission_guidance' ||
            voiceRes.suggested_actions?.some((a) => a.topic_id === 'submit_grievance') ||
            looksLikeDraftOfferReply(voiceRes.assistant_reply) ||
            looksLikeCivicProblem(voiceRes.transcript))
        setMessages((prev) => [
          ...prev,
          {
            id: nextId('va'),
            role: 'assistant',
            content: voiceRes.assistant_reply,
            intent: voiceRes.intent,
            suggestedActions: voiceRes.suggested_actions,
            grievanceDraft: voiceRes.grievance_draft,
            canDraftGrievance: canOfferVoiceDraft,
            draftActiveQa: isActiveVoiceQa,
            draftOfferLiveLocation: offersVoiceLocation,
            draftPromptKind:
              voiceRes.client_action === 'prompt_evidence_upload' &&
              voiceRes.grievance_draft?.ready_to_prefill
                ? 'photo_choice'
                : undefined,
          },
        ])
      }
      if (voiceRes.audio_base64 && voiceRes.audio_content_type) {
        cancelSpeechWithState(true)
        const nextUrl = `data:${voiceRes.audio_content_type};base64,${voiceRes.audio_base64}`
        const lang = locale === 'hi' ? 'hi-IN' : locale === 'mr' ? 'mr-IN' : 'en-IN'
        const shouldAutoSpeak = autoSpeakEnabledRef.current
        audioPlaybackRef.current = {
          messageKey: nextId('vaud'),
          url: nextUrl,
          currentTime: 0,
          duration: 0,
          hasUnspoken: shouldAutoSpeak,
          completed: !shouldAutoSpeak,
          fallbackText: voiceRes.assistant_reply || undefined,
          fallbackLang: lang,
        }
        setAutoplayBlocked(false)
        setAudioUrl(nextUrl)
        if (shouldAutoSpeak) {
          startedSpeech = true
          setAudioTurnId((prev) => prev + 1)
        }
      } else if (voiceRes.assistant_reply) {
        audioPlaybackRef.current = null
        setAutoplayBlocked(false)
        const lang = locale === 'hi' ? 'hi-IN' : locale === 'mr' ? 'mr-IN' : 'en-IN'
        if (autoSpeakEnabledRef.current) {
          startedSpeech = true
          speakTextWithProgress(voiceRes.assistant_reply, lang, 0, nextId('vtts'))
        } else {
          speechPlaybackRef.current = {
            messageKey: nextId('vtts'),
            fullText: voiceRes.assistant_reply,
            lang,
            spokenCharOffset: 0,
            hasUnspoken: true,
            completed: false,
          }
        }
      }

      await handleAgentResponseArbitration(
        {
          intent: voiceRes.intent,
          replyText: voiceRes.assistant_reply,
          dynamicGuideAction: voiceRes.dynamic_guide_action,
          guidanceState: voiceRes.guidance_state,
          grievanceDraft: voiceRes.grievance_draft,
          draftState: voiceRes.draft_state,
          clientAction: voiceRes.client_action,
        },
        activeSid,
        activeTok,
        false,
        {
          draftId: voiceRes.active_draft_id ?? activeDraftIdRef.current,
          draftVersion: voiceRes.draft_version ?? activeDraftVersionRef.current,
          sessionId: activeSid,
          epoch: voiceEpoch,
        },
      )
    } catch (err) {
      const detail = err instanceof Error && err.message.trim() ? ` (${err.message.trim()})` : ''
      setMessages((prev) => [
        ...prev,
        {
          id: nextId('verr'),
          role: 'assistant',
          content: `Voice request could not be completed${detail}. You can continue typing below.`,
        },
      ])
    } finally {
      setLoading(false)
      if (!startedSpeech) {
        scheduleResumeVoiceMic()
      }
    }
  }

  const handleAudioLoadedMetadata = (e: React.SyntheticEvent<HTMLAudioElement>) => {
    const el = e.currentTarget
    const st = audioPlaybackRef.current
    if (!st || !audioUrl || st.url !== audioUrl) return
    if (Number.isFinite(el.duration) && el.duration > 0) {
      st.duration = el.duration
    }
    if (st.hasUnspoken && !st.completed && st.currentTime > 0 && Math.abs(el.currentTime - st.currentTime) > 0.15) {
      try {
        el.currentTime = st.currentTime
      } catch {
        // Ignore seek failures before buffer ready
      }
    }
  }

  const handleAudioTimeUpdate = (e: React.SyntheticEvent<HTMLAudioElement>) => {
    const el = e.currentTarget
    const st = audioPlaybackRef.current
    if (!st || !audioUrl || st.url !== audioUrl) return
    const cur = Number.isFinite(el.currentTime) ? el.currentTime : st.currentTime
    const dur = Number.isFinite(el.duration) && el.duration > 0 ? el.duration : st.duration
    st.currentTime = cur
    st.duration = dur
    if (dur > 0 && cur >= dur - 0.05) {
      st.completed = true
      st.hasUnspoken = false
    }
  }

  const handleAudioEnded = (e: React.SyntheticEvent<HTMLAudioElement>) => {
    const el = e.currentTarget
    const st = audioPlaybackRef.current
    if (!st || !audioUrl || st.url !== audioUrl) return
    const dur = Number.isFinite(el.duration) && el.duration > 0 ? el.duration : st.duration
    st.duration = dur
    st.currentTime = dur || el.currentTime || st.currentTime
    st.completed = true
    st.hasUnspoken = false
    setAssistantSpeaking(false)
    scheduleResumeVoiceMic()
  }

  const handleAudioError = () => {
    const st = audioPlaybackRef.current
    if (st) {
      st.completed = true
      st.hasUnspoken = false
    }
    setAssistantSpeaking(false)
    setAutoplayBlocked(false)
    if (st?.fallbackText && typeof window !== 'undefined' && 'speechSynthesis' in window) {
      speakTextWithProgress(
        st.fallbackText,
        st.fallbackLang ?? 'en-IN',
        0,
        `${st.messageKey}-fallback`,
      )
      return
    }
    scheduleResumeVoiceMic()
  }

  const playAssistantAudioElement = React.useCallback(
    (el: HTMLAudioElement, st: VoiceAudioPlaybackState) => {
      pauseVoiceMic()
      void attemptAssistantAudioPlay({
        element: el,
        onStarted: () => {
          setAutoplayBlocked(false)
          setAssistantSpeaking(true)
        },
        onAutoplayBlocked: () => {
          // Never silently swallow NotAllowedError: keep unspoken flag so explicit
          // "Enable voice playback" replays the reply inside a real user gesture.
          setAutoplayBlocked(true)
          setAssistantSpeaking(false)
          scheduleResumeVoiceMic()
        },
        onPlaybackError: () => {
          setAutoplayBlocked(false)
          setAssistantSpeaking(false)
          if (st.fallbackText && typeof window !== 'undefined' && 'speechSynthesis' in window) {
            speakTextWithProgress(
              st.fallbackText,
              st.fallbackLang ?? 'en-IN',
              0,
              `${st.messageKey}-fallback`,
            )
            return
          }
          scheduleResumeVoiceMic()
        },
      })
    },
    [pauseVoiceMic, scheduleResumeVoiceMic, speakTextWithProgress],
  )

  const handleEnableAudioPlayback = React.useCallback(() => {
    const el = audioPlayerRef.current
    const st = audioPlaybackRef.current
    if (!el || !st) {
      setAutoplayBlocked(false)
      return
    }
    st.hasUnspoken = true
    st.completed = false
    playAssistantAudioElement(el, st)
  }, [playAssistantAudioElement])

  const handleInterruptAssistantSpeech = React.useCallback(() => {
    if (audioPlayerRef.current && !audioPlayerRef.current.paused) {
      audioPlayerRef.current.pause()
    }
    if (audioPlaybackRef.current) {
      audioPlaybackRef.current.hasUnspoken = false
      audioPlaybackRef.current.completed = true
    }
    setAutoplayBlocked(false)
    cancelSpeechWithState(true)
    scheduleResumeVoiceMic()
  }, [cancelSpeechWithState, scheduleResumeVoiceMic])

  const handleToggleAutoSpeak = React.useCallback(() => {
    const next = !autoSpeakEnabledRef.current
    autoSpeakEnabledRef.current = next
    setAutoSpeakEnabled(next)
    try {
      window.localStorage.setItem('loksuno_voice_auto_speak', next ? 'true' : 'false')
    } catch {
      // Ignore storage quota / privacy mode failures
    }
    if (!next) {
      // Pause active speech immediately, end any active auto-listen loop,
      // and keep subsequent replies paused until toggled back to Play.
      stopVoiceMic(true)
      if (audioPlayerRef.current && !audioPlayerRef.current.paused) {
        audioPlayerRef.current.pause()
      }
      if (audioPlaybackRef.current) {
        audioPlaybackRef.current.hasUnspoken = false
      }
      setAutoplayBlocked(false)
      cancelSpeechWithState(false)
      return
    }
    // Resume / play current reply immediately inside user click gesture
    setAutoplayBlocked(false)
    const el = audioPlayerRef.current
    const st = audioPlaybackRef.current
    if (el && st && audioUrl && st.url === audioUrl) {
      if (st.completed && el.duration > 0 && st.currentTime >= el.duration - 0.1) {
        st.currentTime = 0
        try {
          el.currentTime = 0
        } catch {
          // Ignore seek errors before ready
        }
      }
      st.hasUnspoken = true
      st.completed = false
      playAssistantAudioElement(el, st)
      return
    }
    const sp = speechPlaybackRef.current
    if (sp && sp.fullText) {
      speakTextWithProgress(sp.fullText, sp.lang, sp.completed ? 0 : sp.spokenCharOffset, sp.messageKey)
    }
  }, [audioUrl, cancelSpeechWithState, playAssistantAudioElement, speakTextWithProgress, stopVoiceMic])

  useEffect(() => {
    const panelVisible = (variant === 'inline' || isOpen) && !showHandoff
    const panelJustOpened = panelVisible && !prevPanelVisibleRef.current
    const newAudioArrived = audioTurnId !== prevAudioTurnIdRef.current
    prevPanelVisibleRef.current = panelVisible
    prevAudioTurnIdRef.current = audioTurnId

    if (!panelVisible) return

    const el = audioPlayerRef.current
    const st = audioPlaybackRef.current
    if (el && audioUrl && st && st.url === audioUrl && st.hasUnspoken && !st.completed) {
      if (newAudioArrived) {
        if (el.getAttribute('src') !== audioUrl) {
          el.src = audioUrl
        }
        try {
          el.currentTime = 0
        } catch {
          // Ignore seek errors on initial load
        }
        playAssistantAudioElement(el, st)
      } else if (panelJustOpened) {
        if (st.currentTime > 0 && el.readyState >= 1) {
          try {
            el.currentTime = st.currentTime
          } catch {
            // Will sync in loadedmetadata
          }
        }
        playAssistantAudioElement(el, st)
      }
    }

    if (panelJustOpened) {
      const sp = speechPlaybackRef.current
      if (sp && sp.hasUnspoken && !sp.completed) {
        speakTextWithProgress(sp.fullText, sp.lang, sp.spokenCharOffset, sp.messageKey)
      }
    }
  }, [
    variant,
    isOpen,
    showHandoff,
    audioUrl,
    audioTurnId,
    playAssistantAudioElement,
    speakTextWithProgress,
  ])

  useEffect(() => {
    return () => {
      voiceSessionActiveRef.current = false
      clearMicIdleTimeout()
      cancelSpeechWithState(false)
      if (voiceHandleRef.current) {
        void voiceHandleRef.current.destroy()
        voiceHandleRef.current = null
      }
    }
  }, [cancelSpeechWithState, clearMicIdleTimeout])

  const handleToggleOpen = () => {
    if (isOpen) {
      snapshotVoicePlaybackBeforeHide()
      setIsOpen(false)
    } else {
      setIsOpen(true)
    }
  }

  const handleToggleVoice = async () => {
    if (voiceHandleRef.current) {
      stopVoiceMic()
      setAutoplayBlocked(false)
      audioPlayerRef.current?.pause()
      if (audioPlaybackRef.current) {
        audioPlaybackRef.current.hasUnspoken = false
      }
      cancelSpeechWithState(true)
      return
    }
    if (recording && mediaRecorderRef.current) {
      mediaRecorderRef.current.stop()
      setRecording(false)
      setVoiceStatus('idle')
      return
    }
    if (typeof navigator === 'undefined' || !navigator.mediaDevices?.getUserMedia) {
      setMessages((prev) => [
        ...prev,
        {
          id: nextId('mic'),
          role: 'assistant',
          content: 'Microphone access is unavailable in this browser. Please type your question.',
        },
      ])
      return
    }
    try {
      // Unlock HTMLAudioElement playback inside the real click gesture so async
      // assistant audio replies can auto-play without browser NotAllowedError.
      if (autoSpeakEnabledRef.current && audioPlayerRef.current) {
        const el = audioPlayerRef.current
        const prevSrc = el.currentSrc
        if (!prevSrc) {
          const silentWav =
            'data:audio/wav;base64,UklGRigAAABXQVZFZm10IBIAAAABAAEARKwAAIhYAQACABAAAABkYXRhAgAAAAEA'
          el.src = silentWav
          const unlockPromise = el.play?.()
          if (unlockPromise && typeof unlockPromise.then === 'function') {
            unlockPromise
              .then(() => {
                el.pause()
                el.currentTime = 0
              })
              .catch(() => {})
          }
        }
      }
      const handle = await createHandsFreeVoiceAgent({
        onStatusChange: (st) => {
          setVoiceStatus(st === 'error' ? 'idle' : st)
        },
        onUserSpeechStart: () => {
          // User started speaking — cancel the idle no-speech auto-stop timer.
          clearMicIdleTimeout()
          if (audioPlayerRef.current && !audioPlayerRef.current.paused) {
            audioPlayerRef.current.pause()
          }
          if (audioPlaybackRef.current) {
            audioPlaybackRef.current.hasUnspoken = false
          }
          setAutoplayBlocked(false)
          cancelSpeechWithState(true)
        },
        onUserUtterance: async (wavBlob) => {
          // Stop & release the mic while the agent thinks and speaks so zero
          // echo or background noise is picked up; keep voiceSessionActiveRef
          // true so the mic automatically re-arms after the agent finishes speaking.
          stopVoiceMic(false)
          await processVoiceBlob(wavBlob)
        },
      })
      voiceHandleRef.current = handle
      voiceSessionActiveRef.current = true
      setRecording(true)
      // Safety net: auto-stop AND end the voice loop if no human speech is
      // detected within 15 seconds so the mic never stays open indefinitely.
      clearMicIdleTimeout()
      if (typeof window !== 'undefined') {
        micIdleTimeoutRef.current = window.setTimeout(() => {
          micIdleTimeoutRef.current = null
          if (voiceHandleRef.current === handle) {
            stopVoiceMic(true)
          }
        }, 15_000)
      }
      return
    } catch (err) {
      const errName = err instanceof Error ? err.name : ''
      // Do NOT re-prompt microphone permission on explicit denial or missing device!
      if (
        errName === 'NotAllowedError' ||
        errName === 'PermissionDeniedError' ||
        errName === 'NotFoundError'
      ) {
        setMessages((prev) => [
          ...prev,
          {
            id: nextId('mic-deny'),
            role: 'assistant',
            content:
              errName === 'NotFoundError'
                ? 'No microphone was detected. You can continue using text chat.'
                : 'Microphone permission was declined. You can continue using text chat.',
          },
        ])
        return
      }
      try {
        const stream = await navigator.mediaDevices.getUserMedia({
          audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true },
        })
        const recorder = new MediaRecorder(stream)
        chunksRef.current = []
        recorder.ondataavailable = (e) => {
          if (e.data.size > 0) chunksRef.current.push(e.data)
        }
        recorder.onstop = async () => {
          stream.getTracks().forEach((t) => t.stop())
          const blob = new Blob(chunksRef.current, { type: 'audio/webm' })
          await processVoiceBlob(blob)
        }
        mediaRecorderRef.current = recorder
        recorder.start()
        setRecording(true)
        setVoiceStatus('listening')
      } catch {
        setMessages((prev) => [
          ...prev,
          {
            id: nextId('mic-deny'),
            role: 'assistant',
            content: 'Microphone permission was declined. You can continue using text chat.',
          },
        ])
      }
    }
  }

  startVoiceTurnRef.current = async () => {
    if (voiceHandleRef.current || !voiceSessionActiveRef.current) return
    await handleToggleVoice()
  }

  const handleJoinHumanQueue = async () => {
    setHandoffError(null)
    if (!consentChecked) {
      setHandoffError('Please confirm consent to share your conversation summary.')
      return
    }
    try {
      const { sid, tok, jwt } = await ensureSession()
      const ticket = await requestHumanHandoff(
        {
          session_id: sid,
          consent_to_share_summary: true,
          preferred_language: locale,
          idempotency_key: nextId(`handoff-${sid}`),
        },
        jwt,
        tok,
      )
      setActiveTicket(ticket)
    } catch {
      setHandoffError('Unable to create support request right now.')
    }
  }

  const handleScheduleCallback = async () => {
    setHandoffError(null)
    if (!consentChecked) {
      setHandoffError('Please confirm consent to share your conversation summary.')
      return
    }
    if (callbackPhone.trim().length < 7) {
      setHandoffError('Please enter a valid contact number (at least 7 digits).')
      return
    }
    try {
      const { sid, tok, jwt } = await ensureSession()
      const ticket = await requestCallback(
        {
          session_id: sid,
          consent_to_share_summary: true,
          contact_phone_or_hint: callbackPhone.trim(),
          preferred_time_window: callbackWindow,
          preferred_language: locale,
          idempotency_key: nextId(`callback-${sid}`),
        },
        jwt,
        tok,
      )
      setActiveTicket(ticket)
    } catch {
      setHandoffError('Unable to schedule callback request right now.')
    }
  }

  const handleCancelTicket = async () => {
    if (!activeTicket) return
    try {
      const jwt = await resolveActiveAuthToken()
      const updated = await cancelHandoffTicket(activeTicket.ticket_id, jwt, anonToken)
      setActiveTicket(updated)
    } catch {
      setHandoffError('Unable to cancel ticket right now.')
    }
  }

  const navigateSafe = (route: string) => {
    if (onNavigateRoute) {
      onNavigateRoute(route)
      return
    }
    navigateSpa(route)
  }

  const guidanceStatus = guidanceState?.status ?? null
  useEffect(() => {
    if (
      !sessionId ||
      !guidanceStatus ||
      !['GUIDING', 'WAITING_FOR_USER', 'REPLANNING'].includes(guidanceStatus)
    ) {
      return
    }
    const handleObservationResult = (res: Awaited<ReturnType<typeof observeGuidanceProgress>>) => {
      setGuidanceState(res.guidance_state)
      const nextAct = res.dynamic_guide_action
      if (!nextAct) return
      const isTerminal =
        nextAct.action === 'complete' ||
        nextAct.action === 'stop' ||
        nextAct.action === 'clear_highlight'
      if (!isTerminal && nextAct.target_id && nextAct.target_id === activeHighlightedTargetRef.current) {
        return
      }
      if (nextAct.action === 'complete') {
        const doneMsg = nextAct.explanation || 'Guided steps completed.'
        setMessages((prev) => [
          ...prev,
          {
            id: nextId('gdone'),
            role: 'assistant',
            content: doneMsg,
          },
        ])
        speakStepHint(doneMsg)
      } else if (!isTerminal && nextAct.target_id) {
        const msgText = `Next: ${nextAct.explanation}`
        setMessages((prev) => [
          ...prev,
          {
            id: nextId('gstep'),
            role: 'assistant',
            content: msgText,
          },
        ])
        speakStepHint(msgText)
      }
      runGuideActionRef.current(nextAct, sessionId, anonToken)
    }
    const syncGuidance = () => {
      if (pendingClickSyncRef.current) return
      const obs = captureSafePageObservation()
      void resolveActiveAuthToken()
        .then((jwt) => observeGuidanceProgress(sessionId, obs, jwt, anonToken))
        .then(handleObservationResult)
        .catch(() => {
          // Ignore transient observer sync failures
        })
    }
    const routeTimer = window.setTimeout(syncGuidance, 500)
    const replanPoll =
      guidanceStatus === 'REPLANNING'
        ? window.setInterval(() => {
            if (!pendingClickSyncRef.current) syncGuidance()
          }, 750)
        : null
    const stopObserver = observeLivePage((obs) => {
      if (pendingClickSyncRef.current) return
      void resolveActiveAuthToken()
        .then((jwt) => observeGuidanceProgress(sessionId, obs, jwt, anonToken))
        .then(handleObservationResult)
        .catch(() => {
          // Ignore transient observer sync failures
        })
    }, 300)
    return () => {
      window.clearTimeout(routeTimer)
      if (replanPoll !== null) window.clearInterval(replanPoll)
      stopObserver()
    }
  }, [sessionId, guidanceStatus, resolveActiveAuthToken, anonToken, pathname, search, speakStepHint])

  if (variant === 'inline') {
    const hasConversation =
      messages.length > 0 || draftSummaries.length > 0 || showHandoff || recording
    return (
      <div
        data-support-companion-root="true"
        data-private-content="true"
        className={`notranslate mx-auto w-full space-y-4 ${
          hasConversation && showHistoryMenu ? 'max-w-[1060px]' : 'max-w-[780px]'
        }`}
      >
        {!hasConversation ? (
          <>
            <div className="space-y-2 pt-2 text-center">
              <h1 className="ls-serif text-3xl font-bold tracking-tight text-[var(--ls-ink)] sm:text-4xl">
                {heroTitle}
              </h1>
              <p className="text-sm text-[var(--ls-muted)] sm:text-base">{heroSubtitle}</p>
            </div>

            <div className="rounded-2xl border border-[var(--ls-border)] bg-[var(--ls-surface)] p-4 shadow-xs transition-colors focus-within:border-[var(--ls-brand)] focus-within:ring-1 focus-within:ring-[var(--ls-brand)]/20">
              {(pendingAttachments.length > 0 || attachmentInputError) && (
                <div className="mb-3 space-y-1.5">
                  {pendingAttachments.length > 0 && (
                    <div className="flex flex-wrap gap-1.5" aria-label="Selected attachments">
                      {pendingAttachments.map((file, idx) => (
                        <span
                          key={`${file.name}-${file.size}-${idx}`}
                          className="inline-flex items-center gap-1 rounded border border-[#D4E2E7] bg-[var(--ls-surface-subtle)] px-2.5 py-1 text-xs text-[var(--ls-ink)]"
                        >
                          <span className="max-w-[160px] truncate">{file.name}</span>
                          <button
                            type="button"
                            onClick={() => handleRemovePendingAttachment(idx)}
                            aria-label={`Remove ${file.name}`}
                            className="ml-0.5 text-[var(--ls-muted)] hover:text-[var(--ls-state-danger-fg)]"
                          >
                            ×
                          </button>
                        </span>
                      ))}
                    </div>
                  )}
                  {attachmentInputError && (
                    <p role="alert" className="text-xs text-[var(--ls-state-warning-fg)]">
                      {attachmentInputError}
                    </p>
                  )}
                </div>
              )}

              <form
                onSubmit={(e) => {
                  e.preventDefault()
                  void handleSend()
                }}
                className="space-y-3"
              >
                <input
                  ref={chatAttachmentInputRef}
                  type="file"
                  multiple
                  accept={EVIDENCE_INPUT_ACCEPT}
                  aria-label="Attach photos or PDF documents"
                  onChange={handleChatFilesSelected}
                  className="hidden"
                />
                <label htmlFor="inline-sahayak-input" className="sr-only">
                  Describe your issue
                </label>
                <textarea
                  id="inline-sahayak-input"
                  rows={3}
                  value={input}
                  onChange={(e) => setInput(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter' && !e.shiftKey) {
                      e.preventDefault()
                      if (input.trim() || pendingAttachments.length > 0) {
                        void handleSend()
                      }
                    }
                  }}
                  placeholder="Describe your issue..."
                  className="ls-no-inner-outline w-full resize-none bg-transparent text-sm text-[var(--ls-ink)] placeholder:text-[var(--ls-muted)] focus:outline-none sm:text-base"
                />
                <div className="flex flex-wrap items-center justify-between gap-2 border-t border-[var(--ls-divider)] pt-2.5">
                  <div className="flex flex-wrap items-center gap-1.5">
                    <button
                      type="button"
                      onClick={() => chatAttachmentInputRef.current?.click()}
                      disabled={loading}
                      aria-label="Attach photos or PDF"
                      title="Attach photos or PDF receipt (up to 5 files, 10 MB each)"
                      className="inline-flex h-8 w-8 items-center justify-center rounded-lg border border-[var(--ls-divider)] bg-[var(--ls-surface)] text-[var(--ls-ink-secondary)] transition hover:border-[var(--ls-brand)] hover:text-[var(--ls-brand)] disabled:opacity-45"
                    >
                      <svg viewBox="0 0 20 20" className="h-4 w-4" fill="none" stroke="currentColor" strokeWidth="1.75" aria-hidden="true">
                        <path
                          d="M14.5 9.5 8.8 15.2a3.2 3.2 0 1 1-4.5-4.5l6.4-6.4a2.2 2.2 0 1 1 3.1 3.1l-6.4 6.4a1.1 1.1 0 1 1-1.6-1.6l5.7-5.7"
                          strokeLinecap="round"
                          strokeLinejoin="round"
                        />
                      </svg>
                    </button>
                    <button
                      type="button"
                      onClick={() => void handleShareLiveLocation()}
                      disabled={loading}
                      aria-label="Use Live Location"
                      title="Share device location for Sahayak draft"
                      className="inline-flex h-8 w-8 items-center justify-center rounded-lg border border-[var(--ls-divider)] bg-[var(--ls-surface)] text-[var(--ls-ink-secondary)] transition hover:border-[var(--ls-brand)] hover:text-[var(--ls-brand)] disabled:opacity-45"
                    >
                      <svg viewBox="0 0 20 20" className="h-4 w-4" fill="none" stroke="currentColor" strokeWidth="1.75" aria-hidden="true">
                        <path d="M10 17s5-4.5 5-8.5a5 5 0 1 0-10 0C5 12.5 10 17 10 17Z" />
                        <circle cx="10" cy="8.5" r="1.75" />
                      </svg>
                    </button>
                    <button
                      type="button"
                      onClick={() => void handleToggleVoice()}
                      aria-label={recording ? 'Stop voice agent' : 'Start hands-free voice agent'}
                      className={`inline-flex h-8 w-8 items-center justify-center rounded-lg border transition ${
                        recording
                          ? 'border-red-600 bg-red-600 text-white'
                          : 'border-[var(--ls-divider)] bg-[var(--ls-surface)] text-[var(--ls-ink-secondary)] hover:border-[var(--ls-brand)] hover:text-[var(--ls-brand)]'
                      }`}
                    >
                      <svg viewBox="0 0 20 20" className="h-4 w-4" fill="none" stroke="currentColor" strokeWidth="1.75" aria-hidden="true">
                        <rect x="7" y="2.5" width="6" height="9" rx="3" />
                        <path d="M4.5 9.5a5.5 5.5 0 0 0 11 0M10 15v2.5M7.5 17.5h5" strokeLinecap="round" />
                      </svg>
                    </button>
                    <button
                      type="button"
                      onClick={() => setShowVoiceCallCard((prev) => !prev)}
                      className="ml-1 text-xs font-medium text-[var(--ls-muted)] underline-offset-2 hover:text-[var(--ls-brand)] hover:underline"
                    >
                      {showVoiceCallCard ? 'Hide voice call' : 'Voice call'}
                    </button>
                    <button
                      type="button"
                      onClick={() => {
                        snapshotVoicePlaybackBeforeHide()
                        setShowHandoff(true)
                      }}
                      className="ml-1 text-xs font-medium text-[var(--ls-muted)] underline-offset-2 hover:text-[var(--ls-brand)] hover:underline"
                    >
                      Talk to a person / Callback
                    </button>
                  </div>
                  <button
                    type="submit"
                    aria-label="Send"
                    disabled={loading || (!input.trim() && pendingAttachments.length === 0)}
                    className="inline-flex h-9 w-9 items-center justify-center rounded-full bg-[var(--ls-brand)] text-[var(--ls-on-brand)] transition hover:bg-[var(--ls-brand-hover)] disabled:opacity-45"
                  >
                    <svg viewBox="0 0 20 20" className="h-4 w-4" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true">
                      <path d="M10 15V5M5.5 9.5 10 5l4.5 4.5" strokeLinecap="round" strokeLinejoin="round" />
                    </svg>
                  </button>
                </div>
              </form>
            </div>

            {showVoiceCallCard ? (
              <div className="w-full">
                <CitizenVoiceActionCard modeOverride="inbound_intake" compact />
              </div>
            ) : null}

            <div
              role="group"
              aria-label="Quick start civic issues"
              className="flex flex-wrap items-center justify-center gap-2"
            >
              {[
                { label: 'Water Supply', prompt: 'I want to report a water supply issue' },
                { label: 'Roads & Potholes', prompt: 'I want to report a road or pothole issue' },
                { label: 'Electricity / Streetlight', prompt: 'I want to report an electricity or streetlight issue' },
                { label: 'Drainage & Sewer', prompt: 'I want to report a drainage or sewer issue' },
                { label: 'Garbage & Sanitation', prompt: 'I want to report a garbage or sanitation issue' },
                { label: 'Public Health', prompt: 'I want to report a public health or mosquito issue' },
                { label: 'Encroachment / Noise', prompt: 'I want to report an encroachment or noise issue' },
                { label: 'Billing / Certificate', prompt: 'I want to report a billing or certificate issue' },
              ].map((item) => (
                <button
                  key={item.label}
                  type="button"
                  disabled={loading}
                  onClick={() => void handleSend(item.prompt)}
                  className="rounded-full border border-[var(--ls-divider)] bg-[var(--ls-surface)] px-3.5 py-1.5 text-xs font-medium text-[var(--ls-ink)] shadow-2xs transition hover:border-[var(--ls-brand)] hover:bg-[var(--ls-state-info-bg)] hover:text-[var(--ls-brand)] disabled:opacity-50"
                >
                  {item.label}
                </button>
              ))}
            </div>

            <div className="flex flex-wrap items-center justify-center gap-4 text-sm">
              <button
                type="button"
                onClick={() => {
                  if (onOpenManualForm) {
                    onOpenManualForm()
                    return
                  }
                  requestCitizenPortalNewGrievance(onNavigateRoute)
                }}
                className="inline-flex items-center gap-1.5 font-medium text-[var(--ls-brand)] hover:text-[var(--ls-brand-hover)] hover:underline"
              >
                <span>Fill a grievance form instead</span>
              </button>
            </div>

            {belowComposerSlot}
          </>
        ) : (
          <div className="space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div
                role="group"
                aria-label="Grievance filing mode"
                className="inline-flex items-center rounded-full border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-1 shadow-2xs"
              >
                <span className="rounded-full bg-[var(--ls-brand)] px-3.5 py-1 text-xs font-semibold text-[var(--ls-on-brand)]">
                  Automated (Sahayak AI)
                </span>
                <button
                  type="button"
                  onClick={() => {
                    if (onOpenManualForm) {
                      onOpenManualForm()
                      return
                    }
                    requestCitizenPortalNewGrievance(onNavigateRoute)
                  }}
                  className="rounded-full px-3.5 py-1 text-xs font-medium text-[var(--ls-ink-secondary)] transition hover:text-[var(--ls-brand)]"
                >
                  Manual Form
                </button>
              </div>
            </div>

          <section
            aria-label="Sahayak AI Assistant"
            className="flex flex-col gap-3 md:flex-row md:items-start md:gap-4"
          >
            {showHistoryMenu ? (
              <aside
                aria-label="Conversation history"
                className="w-full shrink-0 rounded-2xl border border-[var(--ls-border)] bg-[var(--ls-surface)] p-2.5 shadow-xs md:w-64"
              >
                <button
                  type="button"
                  onClick={handleNewConversation}
                  className="mb-2.5 flex w-full items-center justify-center gap-1.5 rounded-xl bg-[var(--ls-brand)] px-3 py-2 text-xs font-semibold text-[var(--ls-on-brand)] transition hover:bg-[var(--ls-brand-hover)]"
                >
                  <span aria-hidden="true">+</span>
                  <span>New chat</span>
                </button>
                <p className="px-2 pb-1 text-[11px] font-semibold uppercase tracking-wide text-[var(--ls-muted)]">
                  Recent chats ({savedChats.length})
                </p>
                {savedChats.length === 0 ? (
                  <p className="px-2 py-4 text-center text-xs text-[var(--ls-muted)]">
                    No previous chats yet.
                  </p>
                ) : (
                  <ul className="max-h-[420px] space-y-1 overflow-y-auto pr-0.5">
                    {savedChats.map((conv) => {
                      const isActive = conv.id === currentHistoryIdRef.current
                      return (
                        <li
                          key={conv.id}
                          className={`group flex items-center justify-between gap-1 rounded-lg px-2 py-1.5 transition ${
                            isActive
                              ? 'bg-[var(--ls-surface-subtle)] text-[var(--ls-brand-hover)]'
                              : 'text-[var(--ls-ink)] hover:bg-stone-50'
                          }`}
                        >
                          <button
                            type="button"
                            onClick={() => handleResumeConversation(conv)}
                            className="min-w-0 flex-1 text-left"
                          >
                            <span className="block truncate text-xs font-medium">
                              {conv.title}
                            </span>
                            <span className="text-[10px] text-[var(--ls-muted)]">
                              {conv.messages.length} msgs ·{' '}
                              {new Date(conv.updatedAt).toLocaleDateString()}
                            </span>
                          </button>
                          <button
                            type="button"
                            aria-label="Delete saved conversation"
                            onClick={() =>
                              setSavedChats(deleteSavedConversation(activeUserId, conv.id, conv.sessionId))
                            }
                            className="rounded px-1.5 py-0.5 text-[11px] text-[var(--ls-muted)] opacity-70 hover:bg-[var(--ls-state-danger-bg)] hover:text-[var(--ls-state-danger-fg)] group-hover:opacity-100"
                          >
                            ×
                          </button>
                        </li>
                      )
                    })}
                  </ul>
                )}
              </aside>
            ) : null}

            <div className="min-w-0 flex-1 space-y-4">
              <header className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--ls-divider)] pb-3">
                <div className="flex items-center gap-2">
                  <button
                    type="button"
                    onClick={() => setShowHistoryMenu((open) => !open)}
                    aria-label={showHistoryMenu ? 'Hide chat history' : 'Show chat history'}
                    title={showHistoryMenu ? 'Hide chat history' : 'Show chat history'}
                    className={`inline-flex items-center gap-1.5 rounded-lg border px-2.5 py-1.5 text-xs font-medium transition ${
                      showHistoryMenu
                        ? 'border-[var(--ls-brand)] bg-[var(--ls-surface-subtle)] text-[var(--ls-brand-hover)]'
                        : 'border-[var(--ls-divider)] bg-[var(--ls-surface)] text-[var(--ls-ink)] hover:bg-[var(--ls-hover)]'
                    }`}
                  >
                    <PanelLeft size={14} strokeWidth={1.75} aria-hidden="true" className="shrink-0" />
                    <span>Chats{savedChats.length > 0 ? ` (${savedChats.length})` : ''}</span>
                  </button>
                  <span
                    aria-hidden="true"
                    className="inline-flex h-7 w-7 items-center justify-center rounded-full border border-[var(--ls-border)] bg-[var(--ls-surface-subtle)] text-[var(--ls-ink-secondary)]"
                  >
                    <Bot size={15} strokeWidth={1.75} />
                  </span>
                  <h1 className="text-base font-semibold text-[var(--ls-ink)]">
                    Sahayak <span className="hidden font-normal text-[var(--ls-muted)] sm:inline">· AI assistant</span>
                  </h1>
                </div>
                <div className="flex items-center gap-1.5">
                  <select
                    aria-label="Assistant language"
                    value={locale}
                    onChange={(e) => setLocale(e.target.value as SupportedLocale)}
                    className="rounded-lg border border-[var(--ls-divider)] bg-[var(--ls-surface)] px-2 py-1.5 text-xs font-medium text-[var(--ls-ink)] focus:border-[var(--ls-brand)] focus:outline-none"
                  >
                    <option value="en">EN</option>
                    <option value="hi">HI</option>
                    <option value="mr">MR</option>
                  </select>
                  <button
                    type="button"
                    onClick={() => {
                      snapshotVoicePlaybackBeforeHide()
                      setShowHandoff((s) => !s)
                    }}
                    className="rounded-lg border border-[var(--ls-divider)] bg-[var(--ls-surface)] px-2.5 py-1.5 text-xs font-medium text-[var(--ls-ink)] hover:bg-[var(--ls-hover)]"
                  >
                    {showHandoff ? 'Back to Sahayak' : 'Human Support'}
                  </button>
                  <button
                    type="button"
                    onClick={handleNewConversation}
                    title="Start a new conversation"
                    className="rounded-lg bg-[var(--ls-brand)] px-2.5 py-1.5 text-xs font-semibold text-[var(--ls-on-brand)] hover:bg-[var(--ls-brand-hover)]"
                  >
                    + New
                  </button>
                </div>
              </header>

            {showHandoff ? (
              <div className="rounded-xl border border-[var(--ls-border)] bg-[var(--ls-surface)] p-2">
                <SupportHandoffPanel
                  activeTicket={activeTicket}
                  consentChecked={consentChecked}
                  setConsentChecked={setConsentChecked}
                  callbackPhone={callbackPhone}
                  setCallbackPhone={setCallbackPhone}
                  callbackWindow={callbackWindow}
                  setCallbackWindow={setCallbackWindow}
                  handoffError={handoffError}
                  onBackToAi={() => setShowHandoff(false)}
                  onCancelTicket={handleCancelTicket}
                  onJoinHumanQueue={handleJoinHumanQueue}
                  onScheduleCallback={handleScheduleCallback}
                />
              </div>
            ) : (
              <>
                <ActiveDraftSwitcherBar
                  drafts={draftSummaries}
                  activeDraftId={activeDraftId}
                  messages={messages}
                  disabled={loading}
                  onTransition={(t, id) => { void handleDraftTransition(t, id) }}
                  onRequestLocation={() => { void handleRetryLocationForAddress() }}
                />
                <SupportMessageBubbleList
                  variant="inline"
                  locale={locale}
                  messages={messages}
                  draftFlow={draftFlow}
                  setDraftFlow={setDraftFlow}
                  draftFileInputRef={draftFileInputRef}
                  loading={loading}
                  audioUrl={audioUrl}
                  audioPlayerRef={audioPlayerRef}
                  onAudioLoadedMetadata={handleAudioLoadedMetadata}
                  onAudioTimeUpdate={handleAudioTimeUpdate}
                  onAudioEnded={handleAudioEnded}
                  onAudioError={handleAudioError}
                  voiceStatus={voiceStatus}
                  assistantSpeaking={assistantSpeaking}
                  autoplayBlocked={autoplayBlocked}
                  autoSpeakEnabled={autoSpeakEnabled}
                  onToggleAutoSpeak={handleToggleAutoSpeak}
                  onEnableAudioPlayback={handleEnableAudioPlayback}
                  onInterruptSpeech={handleInterruptAssistantSpeech}
                  onNavigateSafe={navigateSafe}
                  onTriggerDraftWorkflow={triggerDraftWorkflowFromButton}
                  onOpenPrefilledDraft={handleOpenPrefilledDraft}
                  onShareLiveLocation={handleShareLiveLocation}
                  onSubmitManualLocation={handleSubmitManualLocation}
                  onSelectTaluka={handleSelectTalukaAnswer}
                  onRetryLocationForAddress={handleRetryLocationForAddress}
                  onPhotoChoice={handlePhotoChoice}
                  onDraftPhotoSelected={handleDraftPhotoSelected}
                  onFinalizeAndFillRaiseGrievance={finalizeAndFillRaiseGrievance}
                  onOpenInlineReview={handleOpenInlineReview}
                  onSendMessage={handleSend}
                />

                <div className="rounded-2xl border border-[var(--ls-border)] bg-[var(--ls-surface)] p-3.5 shadow-xs focus-within:border-[var(--ls-brand)]">
                  {(pendingAttachments.length > 0 || attachmentInputError) && (
                    <div className="mb-2 space-y-1">
                      {pendingAttachments.length > 0 && (
                        <div className="flex flex-wrap gap-1.5" aria-label="Selected attachments">
                          {pendingAttachments.map((file, idx) => (
                            <span
                              key={`${file.name}-${file.size}-${idx}`}
                              className="inline-flex items-center gap-1 rounded border border-[#D4E2E7] bg-[var(--ls-surface-subtle)] px-2 py-0.5 text-xs text-[var(--ls-ink)]"
                            >
                              <span className="max-w-[140px] truncate">{file.name}</span>
                              <button
                                type="button"
                                onClick={() => handleRemovePendingAttachment(idx)}
                                aria-label={`Remove ${file.name}`}
                                className="ml-0.5 text-[var(--ls-muted)] hover:text-[var(--ls-state-danger-fg)]"
                              >
                                ×
                              </button>
                            </span>
                          ))}
                        </div>
                      )}
                      {attachmentInputError && (
                        <p role="alert" className="text-xs text-[var(--ls-state-warning-fg)]">
                          {attachmentInputError}
                        </p>
                      )}
                    </div>
                  )}
                  <form
                    onSubmit={(e) => {
                      e.preventDefault()
                      void handleSend()
                    }}
                    className="space-y-2"
                  >
                    <input
                      ref={chatAttachmentInputRef}
                      type="file"
                      multiple
                      accept={EVIDENCE_INPUT_ACCEPT}
                      aria-label="Attach photos or PDF documents"
                      onChange={handleChatFilesSelected}
                      className="hidden"
                    />
                    <input
                      type="text"
                      value={input}
                      onChange={(e) => setInput(e.target.value)}
                      placeholder="Reply to Sahayak..."
                      className="ls-no-inner-outline w-full bg-transparent px-1 py-1 text-sm text-[var(--ls-ink)] placeholder:text-[var(--ls-muted)] focus:outline-none"
                    />
                    <div className="flex flex-wrap items-center justify-between gap-2 pt-1">
                      <div className="flex flex-wrap items-center gap-1.5">
                        <button
                          type="button"
                          onClick={() => chatAttachmentInputRef.current?.click()}
                          disabled={loading}
                          aria-label="Attach photos or PDF"
                          className="inline-flex h-8 w-8 items-center justify-center rounded-lg border border-[var(--ls-divider)] bg-[var(--ls-surface)] text-[var(--ls-ink-secondary)] hover:border-[var(--ls-brand)]"
                        >
                          <svg viewBox="0 0 20 20" className="h-4 w-4" fill="none" stroke="currentColor" strokeWidth="1.75" aria-hidden="true">
                            <path
                              d="M14.5 9.5 8.8 15.2a3.2 3.2 0 1 1-4.5-4.5l6.4-6.4a2.2 2.2 0 1 1 3.1 3.1l-6.4 6.4a1.1 1.1 0 1 1-1.6-1.6l5.7-5.7"
                              strokeLinecap="round"
                              strokeLinejoin="round"
                            />
                          </svg>
                        </button>
                        <button
                          type="button"
                          onClick={() => void handleShareLiveLocation()}
                          disabled={loading}
                          aria-label="Use Live Location"
                          className="inline-flex h-8 w-8 items-center justify-center rounded-lg border border-[var(--ls-divider)] bg-[var(--ls-surface)] text-[var(--ls-ink-secondary)] hover:border-[var(--ls-brand)]"
                        >
                          <svg viewBox="0 0 20 20" className="h-4 w-4" fill="none" stroke="currentColor" strokeWidth="1.75" aria-hidden="true">
                            <path d="M10 17s5-4.5 5-8.5a5 5 0 1 0-10 0C5 12.5 10 17 10 17Z" />
                            <circle cx="10" cy="8.5" r="1.75" />
                          </svg>
                        </button>
                        <button
                          type="button"
                          onClick={() => void handleToggleVoice()}
                          aria-label={recording ? 'Stop voice agent' : 'Start hands-free voice agent'}
                          className={`inline-flex h-8 w-8 items-center justify-center rounded-lg border transition ${
                            recording
                              ? 'border-red-600 bg-red-600 text-white'
                              : 'border-[var(--ls-divider)] bg-[var(--ls-surface)] text-[var(--ls-ink-secondary)] hover:border-[var(--ls-brand)]'
                          }`}
                        >
                          <svg viewBox="0 0 20 20" className="h-4 w-4" fill="none" stroke="currentColor" strokeWidth="1.75" aria-hidden="true">
                            <rect x="7" y="2.5" width="6" height="9" rx="3" />
                            <path d="M4.5 9.5a5.5 5.5 0 0 0 11 0M10 15v2.5M7.5 17.5h5" strokeLinecap="round" />
                          </svg>
                        </button>
                      </div>
                      <button
                        type="submit"
                        aria-label="Send"
                        disabled={loading || (!input.trim() && pendingAttachments.length === 0)}
                        className="inline-flex h-8 w-8 items-center justify-center rounded-full bg-[var(--ls-brand)] text-[var(--ls-on-brand)] transition hover:bg-[var(--ls-brand-hover)] disabled:opacity-45"
                      >
                        <svg viewBox="0 0 20 20" className="h-4 w-4" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true">
                          <path d="M10 15V5M5.5 9.5 10 5l4.5 4.5" strokeLinecap="round" strokeLinejoin="round" />
                        </svg>
                      </button>
                    </div>
                  </form>
                </div>
              </>
            )}
            </div>
          </section>
          </div>
        )}
      </div>
    )
  }

  return (
    <div
      data-support-companion-root="true"
      className={
        isOpen
          ? 'fixed inset-x-0 bottom-0 z-40 flex flex-col items-end lg:inset-y-0 lg:left-auto lg:right-0 lg:w-[400px]'
          : 'fixed bottom-[4.5rem] right-3 z-40 flex flex-col items-end gap-2 sm:bottom-5 sm:right-5'
      }
    >
      {isOpen && (
        <section
          role="dialog"
          aria-modal="false"
          aria-label="LokSuno Citizen Support Companion"
          className="flex h-[78dvh] w-full flex-col overflow-hidden rounded-t-2xl border border-[var(--ls-border)] bg-[var(--ls-surface)] shadow-[var(--ls-shadow-popover)] lg:h-dvh lg:w-[400px] lg:rounded-none lg:border-y-0 lg:border-r-0 lg:border-l"
        >
          {/* Header */}
          <header className="flex items-center justify-between border-b border-[var(--ls-border)] bg-[var(--ls-brand)] px-4 py-3 text-[var(--ls-on-brand)]">
            <div className="flex items-center gap-2.5">
              <span className="flex h-8 w-8 items-center justify-center rounded-lg bg-[var(--ls-brand)] text-[var(--ls-on-brand)]">
                <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.75" className="h-4 w-4" aria-hidden="true">
                  <path d="M12 3a7 7 0 0 1 7 7v4a3 3 0 0 1-3 3h-1l-3 3-3-3H8a3 3 0 0 1-3-3v-4a7 7 0 0 1 7-7Z" />
                  <circle cx="9.5" cy="10.5" r="1" fill="currentColor" />
                  <circle cx="14.5" cy="10.5" r="1" fill="currentColor" />
                </svg>
              </span>
              <div className="min-w-0">
                <h2 className="text-sm font-semibold leading-tight tracking-tight">LokSuno Sahayak</h2>
                <p className="truncate text-[11px] text-slate-300">
                  {activeDraftId ? `Draft bound · ${pageMeta.context.page_title}` : pageMeta.context.page_title}
                </p>
              </div>
            </div>

            <div className="flex items-center gap-1.5">
              <select
                aria-label="Assistant language"
                value={locale}
                onChange={(e) => setLocale(e.target.value as SupportedLocale)}
                className="rounded-md border border-white/20 bg-[var(--ls-surface-subtle)] px-1.5 py-1 text-xs font-medium text-white focus:border-[#fca311] focus:outline-none"
              >
                <option value="en">EN</option>
                <option value="hi">HI</option>
                <option value="mr">MR</option>
              </select>
              <button
                type="button"
                onClick={handleNewConversation}
                title="New conversation"
                className="rounded-md px-2 py-1 text-xs font-medium text-[var(--ls-border)] hover:bg-[var(--ls-surface)]/10 hover:text-[#fca311] transition"
              >
                New
              </button>
              <button
                type="button"
                onClick={handleToggleOpen}
                aria-label="Minimise assistant"
                className="inline-flex h-7 w-7 items-center justify-center rounded-md text-[var(--ls-border)] hover:bg-[var(--ls-surface)]/10 hover:text-white transition"
              >
                <svg viewBox="0 0 20 20" className="h-4 w-4" fill="currentColor" aria-hidden="true">
                  <path fillRule="evenodd" d="M4 10a.75.75 0 0 1 .75-.75h10.5a.75.75 0 0 1 0 1.5H4.75A.75.75 0 0 1 4 10Z" clipRule="evenodd" />
                </svg>
              </button>
            </div>
          </header>

          {/* Body: either Human Support view or Chat view */}
          {showHandoff ? (
            <SupportHandoffPanel
              activeTicket={activeTicket}
              consentChecked={consentChecked}
              setConsentChecked={setConsentChecked}
              callbackPhone={callbackPhone}
              setCallbackPhone={setCallbackPhone}
              callbackWindow={callbackWindow}
              setCallbackWindow={setCallbackWindow}
              handoffError={handoffError}
              onBackToAi={() => setShowHandoff(false)}
              onCancelTicket={handleCancelTicket}
              onJoinHumanQueue={handleJoinHumanQueue}
              onScheduleCallback={handleScheduleCallback}
            />
          ) : (
            <>
              {/* Contextual quick actions */}
              <div className="flex flex-wrap gap-1.5 border-b border-[var(--ls-border)] bg-[var(--ls-surface-subtle)] px-3 py-2.5">
                {pageMeta.quickActions.map((qa) => (
                  <button
                    key={qa.id}
                    type="button"
                    onClick={() => void handleSend(qa.prompt, qa.tourId)}
                    className="rounded-full border border-[var(--ls-border)] bg-[var(--ls-surface)] px-2.5 py-1 text-[11px] font-medium text-[var(--ls-heading)] transition hover:border-[#fca311] hover:bg-[var(--ls-state-warning-bg)]"
                  >
                    {qa.label}
                  </button>
                ))}
                <button
                  type="button"
                  onClick={() => triggerDraftWorkflowFromButton()}
                  className="rounded-full border border-[var(--ls-state-success-border)]/40 bg-[var(--ls-state-success-bg)] px-2.5 py-1 text-[11px] font-semibold text-[var(--ls-state-success-fg)] transition hover:bg-[var(--ls-state-success-bg)]"
                >
                  Draft grievance for me
                </button>
              </div>

              {guidanceState &&
                ['GUIDING', 'WAITING_FOR_USER', 'PAUSED', 'REPLANNING', 'VERIFYING'].includes(
                  guidanceState.status,
                ) && (
                  <div className="flex items-center justify-between border-b border-[var(--ls-border)] bg-[var(--ls-state-success-bg)] px-3 py-1.5 text-[11px] text-[var(--ls-state-success-fg)]">
                    <span className="font-semibold">
                      Guide Mode ({guidanceState.status.toLowerCase().replace(/_/g, ' ')})
                    </span>
                    <div className="flex items-center gap-1.5">
                      {guidanceState.status === 'PAUSED' ? (
                        <button
                          type="button"
                          onClick={() => void handleGuidanceControl('resume')}
                          className="rounded border border-[var(--ls-state-success-border)] bg-[var(--ls-surface)] px-2 py-0.5 font-medium"
                        >
                          Resume
                        </button>
                      ) : (
                        <button
                          type="button"
                          onClick={() => void handleGuidanceControl('pause')}
                          className="rounded border border-[var(--ls-border)] bg-[var(--ls-surface)] px-2 py-0.5 font-medium"
                        >
                          Pause
                        </button>
                      )}
                      <button
                        type="button"
                        onClick={() => void handleGuidanceControl('cancel')}
                        className="rounded border border-[var(--ls-state-danger-border)] bg-[var(--ls-surface)] px-2 py-0.5 font-semibold text-[var(--ls-state-danger-fg)] hover:bg-[var(--ls-state-danger-bg)]"
                      >
                        Exit Guide Mode
                      </button>
                    </div>
                  </div>
                )}

              <ActiveDraftSwitcherBar
                drafts={draftSummaries}
                activeDraftId={activeDraftId}
                disabled={loading}
                onTransition={(t, id) => { void handleDraftTransition(t, id) }}
                onRequestLocation={() => { void handleRetryLocationForAddress() }}
              />
              <SupportMessageBubbleList
                locale={locale}
                messages={messages}
                draftFlow={draftFlow}
                setDraftFlow={setDraftFlow}
                draftFileInputRef={draftFileInputRef}
                loading={loading}
                audioUrl={audioUrl}
                audioPlayerRef={audioPlayerRef}
                onAudioLoadedMetadata={handleAudioLoadedMetadata}
                onAudioTimeUpdate={handleAudioTimeUpdate}
                onAudioEnded={handleAudioEnded}
                onAudioError={handleAudioError}
                voiceStatus={voiceStatus}
                assistantSpeaking={assistantSpeaking}
                autoplayBlocked={autoplayBlocked}
                autoSpeakEnabled={autoSpeakEnabled}
                onToggleAutoSpeak={handleToggleAutoSpeak}
                onEnableAudioPlayback={handleEnableAudioPlayback}
                onInterruptSpeech={handleInterruptAssistantSpeech}
                onNavigateSafe={navigateSafe}
                onTriggerDraftWorkflow={triggerDraftWorkflowFromButton}
                onOpenPrefilledDraft={handleOpenPrefilledDraft}
                onShareLiveLocation={handleShareLiveLocation}
                onSelectTaluka={handleSelectTalukaAnswer}
                onRetryLocationForAddress={handleRetryLocationForAddress}
                onPhotoChoice={handlePhotoChoice}
                onDraftPhotoSelected={handleDraftPhotoSelected}
                onFinalizeAndFillRaiseGrievance={finalizeAndFillRaiseGrievance}
                onSendMessage={handleSend}
              />

              {/* Footer input */}
              <div className="border-t border-[var(--ls-border)] bg-[var(--ls-surface)] p-2.5 space-y-2">
                {(pendingAttachments.length > 0 || attachmentInputError) && (
                  <div className="space-y-1.5">
                    {pendingAttachments.length > 0 && (
                      <div className="flex flex-wrap gap-1.5" aria-label="Selected attachments">
                        {pendingAttachments.map((file, idx) => (
                          <span
                            key={`${file.name}-${file.size}-${idx}`}
                            className="inline-flex items-center gap-1 rounded border border-[#d6d3d1] bg-[var(--ls-surface-subtle)] px-2 py-0.5 text-[11px] text-[var(--ls-heading)]"
                          >
                            <span className="max-w-[140px] truncate">{file.name}</span>
                            <button
                              type="button"
                              onClick={() => handleRemovePendingAttachment(idx)}
                              aria-label={`Remove ${file.name}`}
                              className="ml-0.5 text-[#57534e] hover:text-[var(--ls-state-danger-fg)]"
                            >
                              ×
                            </button>
                          </span>
                        ))}
                      </div>
                    )}
                    {attachmentInputError && (
                      <p role="alert" className="text-[11px] text-[var(--ls-state-warning-fg)]">
                        {attachmentInputError}
                      </p>
                    )}
                  </div>
                )}

                <form
                  onSubmit={(e) => {
                    e.preventDefault()
                    void handleSend()
                  }}
                  className="flex min-w-0 items-center gap-1.5"
                >
                  <input
                    ref={chatAttachmentInputRef}
                    type="file"
                    multiple
                    accept={EVIDENCE_INPUT_ACCEPT}
                    aria-label="Attach photos or PDF documents"
                    onChange={handleChatFilesSelected}
                    className="hidden"
                  />
                  <button
                    type="button"
                    onClick={() => chatAttachmentInputRef.current?.click()}
                    disabled={loading}
                    aria-label="Attach photos or PDF"
                    title="Attach photos or PDF receipt (up to 5 files, 10 MB each)"
                    className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface)] text-[var(--ls-ink-secondary)] transition-colors hover:border-[var(--ls-brand)] hover:text-[var(--ls-brand)] disabled:opacity-45"
                  >
                    <svg viewBox="0 0 20 20" className="h-4 w-4" fill="none" stroke="currentColor" strokeWidth="1.75" aria-hidden="true">
                      <path
                        d="M14.5 9.5 8.8 15.2a3.2 3.2 0 1 1-4.5-4.5l6.4-6.4a2.2 2.2 0 1 1 3.1 3.1l-6.4 6.4a1.1 1.1 0 1 1-1.6-1.6l5.7-5.7"
                        strokeLinecap="round"
                        strokeLinejoin="round"
                      />
                    </svg>
                  </button>
                  <button
                    type="button"
                    onClick={() => void handleShareLiveLocation()}
                    disabled={loading}
                    aria-label="Use Live Location"
                    title="Share live device GPS location (explicit consent required)"
                    className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface)] text-[var(--ls-ink-secondary)] transition-colors hover:border-[var(--ls-brand)] hover:text-[var(--ls-brand)] disabled:opacity-45"
                  >
                    <svg viewBox="0 0 20 20" className="h-4 w-4" fill="none" stroke="currentColor" strokeWidth="1.75" aria-hidden="true">
                      <path
                        d="M10 2.5a5.5 5.5 0 0 1 5.5 5.5c0 4-5.5 9.5-5.5 9.5S4.5 12 4.5 8A5.5 5.5 0 0 1 10 2.5Z"
                        strokeLinecap="round"
                        strokeLinejoin="round"
                      />
                      <circle cx="10" cy="8" r="2" />
                    </svg>
                  </button>
                  <input
                    type="text"
                    value={input}
                    onChange={(e) => setInput(e.target.value)}
                    placeholder="Ask LokSuno Sahayak..."
                    className="min-w-0 flex-1 rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface-subtle)] px-2.5 py-2 text-xs text-[#000000] placeholder:text-[#4b5563] focus:border-[var(--ls-heading)] focus:bg-[var(--ls-surface)] focus:outline-none"
                  />
                  <button
                    type="button"
                    onClick={() => void handleToggleVoice()}
                    aria-label={recording ? 'Stop voice agent' : 'Start hands-free voice agent'}
                    className={`inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-lg border text-xs font-medium transition ${
                      recording
                        ? 'border-red-600 bg-red-600 text-white'
                        : 'border-[var(--ls-border)] bg-[var(--ls-surface)] text-[var(--ls-heading)] hover:border-[#fca311] hover:bg-[var(--ls-state-warning-bg)]'
                    }`}
                  >
                    {recording ? (
                      <svg viewBox="0 0 20 20" className="h-3.5 w-3.5" fill="currentColor" aria-hidden="true">
                        <rect x="5" y="5" width="10" height="10" rx="1.5" />
                      </svg>
                    ) : (
                      <svg viewBox="0 0 20 20" className="h-4 w-4" fill="none" stroke="currentColor" strokeWidth="1.75" aria-hidden="true">
                        <rect x="7" y="2.5" width="6" height="9" rx="3" />
                        <path d="M4.5 9.5a5.5 5.5 0 0 0 11 0M10 15v2.5M7.5 17.5h5" strokeLinecap="round" />
                      </svg>
                    )}
                  </button>
                  <button
                    type="submit"
                    disabled={loading || (!input.trim() && pendingAttachments.length === 0)}
                    className="shrink-0 rounded-lg bg-[var(--ls-brand)] px-3 py-2 text-xs font-semibold text-[var(--ls-on-brand)] transition hover:bg-[var(--ls-brand-hover)] disabled:opacity-45"
                  >
                    Send
                  </button>
                </form>

                <div className="flex items-center justify-between text-[11px] text-[#4b5563]">
                  <button
                    type="button"
                    onClick={() => {
                      snapshotVoicePlaybackBeforeHide()
                      setShowHandoff(true)
                    }}
                    className="font-medium text-[var(--ls-heading)] underline decoration-[#fca311] underline-offset-2 hover:text-[#000000]"
                  >
                    Talk to a person / Callback
                  </button>
                  <span>Emergency: 112</span>
                </div>
              </div>
            </>
          )}
        </section>
      )}

      {/* Minimal contextual Sahayak trigger (hidden while docked/open or when page provides a dedicated button) */}
      {!hideLauncherButton && !isOpen && (
        <MiniBotLauncher isOpen={isOpen} onClick={handleToggleOpen} />
      )}
    </div>
  )
}
