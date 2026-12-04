import React, { useEffect, useMemo, useRef, useState } from 'react'
import { getCurrentAccessToken } from '../../services/authService'
import { fetchCategoryCatalog, fetchJurisdictionCatalog } from '../../services/loksunoApi'
import type { CategoryMasterItem, JurisdictionItem } from '../../types/citizen'
import {
  EVIDENCE_INPUT_ACCEPT,
  MAX_EVIDENCE_FILES_PER_GRIEVANCE,
  validateClientEvidenceFile,
} from '../evidence/evidence-utils'
import {
  extractAiDraftFromMessages,
  extractCitizenIssueText,
  generateStructuredDraftText,
  looksLikeCivicProblem,
  looksLikeDraftOfferReply,
  matchCategoryFromCatalog,
  matchJurisdictionFromText,
  tryAutoDetectCurrentAddress,
} from './agentDraftEngine'
import {
  loadCitizenDraftMemory,
  publishAgentPrefillDraft,
  requestCitizenPortalNewGrievance,
  saveCitizenDraftMemory,
  type AgentGpsPayload,
} from './grievanceDraftBridge'
import { MiniBotLauncher } from './MiniBotLauncher'
import { clearActiveHighlight, executeDynamicGuideAction } from './dynamicGuideEngine'
import { resolveCurrentPageMetadata } from './pageContext'
import { captureSafePageObservation, observeLivePage } from './pageObserver'
import { navigateSpa } from './tourEngine'
import { createHandsFreeVoiceAgent, type HandsFreeVoiceHandle } from './voiceAgent'
import {
  cancelHandoffTicket,
  controlGuidanceSession,
  createSupportSession,
  observeGuidanceProgress,
  requestCallback,
  requestHumanHandoff,
  resumeSupportSession,
  sendSupportMessage,
  sendVoiceTurn,
} from './supportApi'
import type {
  CitationItem,
  GuidanceSessionState,
  HandoffTicketResponse,
  PrefilledGrievanceDraft,
  SuggestedAction,
  SupportedLocale,
} from './supportTypes'

interface ChatEntry {
  id: string
  role: 'citizen' | 'assistant'
  content: string
  intent?: string
  citations?: CitationItem[]
  suggestedActions?: SuggestedAction[]
  grievanceDraft?: PrefilledGrievanceDraft | null
  errorRetryText?: string
  providerLabel?: string
  canDraftGrievance?: boolean
  draftPromptKind?: 'taluka' | 'address' | 'photo_choice' | 'upload_photo'
}

type DraftWizardStep =
  | 'idle'
  | 'collecting_issue'
  | 'asking_taluka'
  | 'asking_address'
  | 'asking_photo_choice'
  | 'uploading_photo'

interface AgentDraftFlowState {
  step: DraftWizardStep
  title: string
  description: string
  categoryName: string
  categoryId: string
  categoryHint?: string
  departmentHint?: string
  jurisdictionId: string
  talukaName: string
  locality: string
  gpsLocation: AgentGpsPayload | null
  stagedFiles: File[]
  photoError: string | null
  categories: CategoryMasterItem[]
  jurisdictions: JurisdictionItem[]
}

const INITIAL_DRAFT_FLOW: AgentDraftFlowState = {
  step: 'idle',
  title: '',
  description: '',
  categoryName: '',
  categoryId: '',
  jurisdictionId: '',
  talukaName: '',
  locality: '',
  gpsLocation: null,
  stagedFiles: [],
  photoError: null,
  categories: [],
  jurisdictions: [],
}

const FALLBACK_TALUKA_OPTIONS = ['Nanded', 'Mudkhed', 'Hadgaon', 'Kinwat', 'Degloor', 'Bhokar']

export interface CitizenSupportCompanionProps {
  authToken?: string | null
  initialLocale?: SupportedLocale
  onStartTour?: (tourId: string, locale: SupportedLocale) => void
  onNavigateRoute?: (route: string) => void
}

const SESSION_STORAGE_KEY = 'loksuno_ai_support_session_v1'

export const CitizenSupportCompanion: React.FC<CitizenSupportCompanionProps> = ({
  authToken = null,
  initialLocale = 'en',
  onNavigateRoute,
}) => {
  const [isOpen, setIsOpen] = useState(false)
  const [locale, setLocale] = useState<SupportedLocale>(initialLocale)
  const [sessionId, setSessionId] = useState<string | null>(null)
  const [anonToken, setAnonToken] = useState<string | null>(null)
  const [messages, setMessages] = useState<ChatEntry[]>([])
  const [input, setInput] = useState('')
  const [loading, setLoading] = useState(false)
  const [recording, setRecording] = useState(false)
  const [audioUrl, setAudioUrl] = useState<string | null>(null)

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

  const draftFileInputRef = useRef<HTMLInputElement | null>(null)
  const mediaRecorderRef = useRef<MediaRecorder | null>(null)
  const chunksRef = useRef<Blob[]>([])
  const voiceHandleRef = useRef<HandsFreeVoiceHandle | null>(null)
  const audioPlayerRef = useRef<HTMLAudioElement | null>(null)
  const [voiceStatus, setVoiceStatus] = useState<'idle' | 'initializing' | 'listening' | 'speaking'>(
    'idle',
  )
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

  const resolveAuthToken = React.useCallback(async (): Promise<string | null> => {
    if (authToken) return authToken
    return getCurrentAccessToken().catch(() => null)
  }, [authToken])

  // Restore session on mount so minimize/reopen & page navigation preserve conversation
  useEffect(() => {
    let cancelled = false
    const raw =
      typeof window !== 'undefined' ? window.sessionStorage.getItem(SESSION_STORAGE_KEY) : null
    if (!raw) return
    try {
      const saved = JSON.parse(raw) as { sessionId: string; anonToken?: string | null }
      if (!saved.sessionId) return
      void (async () => {
        const effectiveToken = await resolveAuthToken()
        // If user signed in after an earlier anonymous session, don't restore the stale anonymous session
        if (saved.anonToken && effectiveToken) {
          window.sessionStorage.removeItem(SESSION_STORAGE_KEY)
          return
        }
        try {
          const res = await resumeSupportSession(
            saved.sessionId,
            effectiveToken,
            saved.anonToken,
          )
          if (cancelled) return
          setSessionId(res.session_id)
          setAnonToken(saved.anonToken ?? null)
          setLocale(res.preferred_language)
          const savedGuidance = res.conversation_state?.guidance_state
          if (
            savedGuidance &&
            ['GUIDING', 'WAITING_FOR_USER', 'REPLANNING', 'PAUSED'].includes(savedGuidance.status)
          ) {
            setGuidanceState(savedGuidance)
          }
          setMessages(
            res.messages.map((m) => ({
              id: m.message_id,
              role: m.role === 'citizen' ? 'citizen' : 'assistant',
              content: m.content,
              citations: m.citations,
            })),
          )
        } catch {
          window.sessionStorage.removeItem(SESSION_STORAGE_KEY)
        }
      })()
    } catch {
      // Ignore malformed local storage
    }
    return () => {
      cancelled = true
    }
  }, [resolveAuthToken])

  const ensureSession = async (
    forceNew = false,
  ): Promise<{ sid: string; tok: string | null; token: string | null }> => {
    const effectiveToken = await resolveAuthToken()
    // Upgrade cleanly to an authenticated citizen session if user signed in after an anon session started
    const upgradedFromAnon = Boolean(sessionId && anonToken && effectiveToken)
    if (sessionId && !forceNew && !upgradedFromAnon) {
      return { sid: sessionId, tok: anonToken, token: effectiveToken }
    }
    const created = await createSupportSession(locale, effectiveToken)
    const tok = created.anonymous_session_token ?? null
    setSessionId(created.session_id)
    setAnonToken(tok)
    if (typeof window !== 'undefined') {
      window.sessionStorage.setItem(
        SESSION_STORAGE_KEY,
        JSON.stringify({ sessionId: created.session_id, anonToken: tok }),
      )
    }
    return { sid: created.session_id, tok, token: effectiveToken }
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
        const effectiveToken = await resolveAuthToken()
        const next = await controlGuidanceSession(sessionId, action, effectiveToken, anonToken)
        setGuidanceState(next)
      } catch {
        setGuidanceState(null)
      }
    },
    [sessionId, resolveAuthToken, anonToken],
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

  const speakStepHint = React.useCallback(
    (text: string) => {
      if (!recording || typeof window === 'undefined' || !('speechSynthesis' in window)) return
      try {
        window.speechSynthesis.cancel()
        const utter = new SpeechSynthesisUtterance(text)
        utter.lang = locale === 'hi' ? 'hi-IN' : locale === 'mr' ? 'mr-IN' : 'en-IN'
        window.speechSynthesis.speak(utter)
      } catch {
        // Ignore TTS fallback errors
      }
    },
    [recording, locale],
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
            void resolveAuthToken()
              .then((effectiveToken) =>
                observeGuidanceProgress(
                  activeSid,
                  obs,
                  effectiveToken,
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
    [resolveAuthToken, handleGuidanceControl, speakStepHint],
  )

  useEffect(() => {
    runGuideActionRef.current = runGuideAction
  }, [runGuideAction])

  const finalizeAndFillRaiseGrievance = async (flow: AgentDraftFlowState) => {
    saveCitizenDraftMemory({
      ...(flow.jurisdictionId ? { jurisdictionId: flow.jurisdictionId } : {}),
      ...(flow.talukaName ? { talukaName: flow.talukaName } : {}),
      ...(flow.locality ? { locality: flow.locality } : {}),
      ...(flow.gpsLocation?.displayAddress ? { lastAddress: flow.gpsLocation.displayAddress } : {}),
    })

    await publishAgentPrefillDraft(
      {
        createdAt: new Date().toISOString(),
        source: 'sahayak_agent',
        title: flow.title,
        description: flow.description,
        categoryName: flow.categoryName,
        categoryId: flow.categoryId,
        categoryHint: flow.categoryHint,
        departmentHint: flow.departmentHint,
        jurisdictionId: flow.jurisdictionId,
        talukaName: flow.talukaName,
        locality: flow.locality,
        confirmedRouting: true,
        gpsLocation: flow.gpsLocation,
      },
      flow.stagedFiles,
    )

    const photoNote =
      flow.stagedFiles.length > 0 ? ` and ${flow.stagedFiles.length} photo(s)` : ''
    setMessages((prev) => [
      ...prev,
      {
        id: nextId('draft-done'),
        role: 'assistant',
        content: `I have pre-filled the Raise Grievance form with your title, category, description, Taluka (${flow.talukaName || 'matched'}), address (${flow.locality})${photoNote}. Please review and click Submit Grievance.`,
      },
    ])
    setDraftFlow(INITIAL_DRAFT_FLOW)
    setIsOpen(false)
    requestCitizenPortalNewGrievance(onNavigateRoute)
    if (typeof window !== 'undefined') {
      window.setTimeout(() => {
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

    saveCitizenDraftMemory({
      ...(nextFlow.jurisdictionId ? { jurisdictionId: nextFlow.jurisdictionId } : {}),
      ...(nextFlow.talukaName ? { talukaName: nextFlow.talukaName } : {}),
      ...(nextFlow.locality ? { locality: nextFlow.locality } : {}),
    })

    const updated = { ...nextFlow, step: 'asking_photo_choice' as const }
    setDraftFlow(updated)
    setMessages((prev) => [
      ...prev,
      {
        id: nextId('ask-photo'),
        role: 'assistant',
        content:
          `I have prepared all details:\n` +
          `• Title: ${updated.title}\n` +
          `• Category: ${updated.categoryName || updated.categoryHint || 'Matched category'}\n` +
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
    const issueText = (issueOverride ?? extractCitizenIssueText(activeMessages)).trim()
    if (!issueText) {
      setDraftFlow({ ...INITIAL_DRAFT_FLOW, step: 'collecting_issue' })
      setMessages((prev) => [
        ...prev,
        {
          id: nextId('ask-issue'),
          role: 'assistant',
          content:
            'Please briefly describe the civic issue you want to report (for example: fallen electric pole, water leak, or pothole), and I will fill out the Raise Grievance form for you.',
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
          resolvedSeed.description.trim().length >= 40,
      )
      const fetchAiDraftPromise =
        hasLangGraphSeed || (existingAiDraft.title && existingAiDraft.description)
          ? Promise.resolve<string | null>(null)
          : ensureSession()
              .then(({ sid, tok, token: sessToken }) =>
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
              .then((res) => (res.error ? null : res.reply))
              .catch(() => null)

      const [categories, jurisdictions, detected, aiDraftReplyText] = await Promise.all([
        hasToken ? fetchCategoryCatalog().catch(() => []) : Promise.resolve([]),
        hasToken ? fetchJurisdictionCatalog().catch(() => []) : Promise.resolve([]),
        tryAutoDetectCurrentAddress(locale, hasToken),
        fetchAiDraftPromise,
      ])

      const memory = loadCitizenDraftMemory()
      const locality =
        detected.addressText?.trim() ||
        resolvedSeed?.locality?.trim() ||
        memory?.locality?.trim() ||
        ''

      const talukaSearchCorpus = [
        detected.fullDisplayAddress ?? '',
        locality,
        resolvedSeed?.taluka_hint ?? '',
        issueText,
      ]
        .filter(Boolean)
        .join(' ')
      let matchedJurisdiction = matchJurisdictionFromText(talukaSearchCorpus, jurisdictions)
      if (!matchedJurisdiction && memory?.jurisdictionId) {
        matchedJurisdiction = jurisdictions.find((j) => j.id === memory.jurisdictionId) ?? null
      }
      if (!matchedJurisdiction && memory?.talukaName) {
        matchedJurisdiction = matchJurisdictionFromText(memory.talukaName, jurisdictions)
      }

      const resolvedTalukaName =
        matchedJurisdiction?.name ??
        (resolvedSeed?.taluka_hint?.trim() || memory?.talukaName?.trim() || '')
      const resolvedJurisdictionId =
        matchedJurisdiction?.id ??
        (memory?.jurisdictionId?.trim() || '')

      const structured = await generateStructuredDraftText({
        messages: activeMessages,
        issueOverride: issueText,
        addressHint: locality || detected.fullDisplayAddress,
        language: locale,
        hasAuthToken: hasToken,
        aiDraftReplyText,
        langGraphDraft: resolvedSeed,
      })

      const matchedCategory =
        (resolvedSeed?.category_id
          ? categories.find((c) => c.category_id === resolvedSeed.category_id)
          : undefined) ??
        matchCategoryFromCatalog(issueText, categories, {
          categoryHint:
            structured.categoryHint ??
            resolvedSeed?.subcategory ??
            resolvedSeed?.category_name ??
            resolvedSeed?.category_hint,
          departmentHint: structured.departmentHint ?? resolvedSeed?.department_name,
        })

      advanceDraftWizard({
        step: 'idle',
        title: structured.title,
        description: structured.description,
        categoryName: matchedCategory?.category_name ?? resolvedSeed?.category_name ?? '',
        categoryId: matchedCategory?.category_id ?? resolvedSeed?.category_id ?? '',
        categoryHint: structured.categoryHint ?? matchedCategory?.subcategory,
        departmentHint:
          structured.departmentHint ??
          matchedCategory?.responsible_department_name ??
          resolvedSeed?.department_name,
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
    saveCitizenDraftMemory({
      ...(jurisdictionId ? { jurisdictionId } : {}),
      talukaName,
    })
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
    saveCitizenDraftMemory({ locality: clean })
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
        saveCitizenDraftMemory({ locality: autoLocality })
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
        content: wantsPhoto ? 'Yes, upload photo' : 'No, fill form now',
      },
    ])
    if (!wantsPhoto) {
      await finalizeAndFillRaiseGrievance(draftFlow)
      return
    }
    setDraftFlow((prev) => ({ ...prev, step: 'uploading_photo', photoError: null }))
    setMessages((prev) => [
      ...prev,
      {
        id: nextId('prompt-upload'),
        role: 'assistant',
        content:
          'Please upload your photo(s) below (JPG, PNG, or WEBP up to 10 MB). When ready, click "Fill Grievance Form".',
        draftPromptKind: 'upload_photo',
      },
    ])
  }

  const handleDraftPhotoSelected = (event: React.ChangeEvent<HTMLInputElement>) => {
    const chosen = Array.from(event.target.files ?? [])
    event.target.value = ''
    if (chosen.length === 0) return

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

  const triggerDraftWorkflowFromButton = (seedDraft?: PrefilledGrievanceDraft | null) => {
    if (loading) return
    const entry: ChatEntry = {
      id: nextId('u-draft'),
      role: 'citizen',
      content: 'Draft the grievance for me',
    }
    const snapshot = [...messages, entry]
    setMessages(snapshot)
    void runAutoDraftWithIssue(undefined, snapshot, seedDraft)
  }

  const handleSend = async (textToSend?: string, tourHint?: string) => {
    const trimmed = (textToSend ?? input).trim()
    if (!trimmed || loading) return
    if (!textToSend) setInput('')

    const userEntry: ChatEntry = { id: nextId('u'), role: 'citizen', content: trimmed }
    const snapshot = [...messages, userEntry]
    setMessages(snapshot)

    if (draftFlow.step === 'collecting_issue') {
      await runAutoDraftWithIssue(trimmed, snapshot)
      return
    }
    if (draftFlow.step === 'asking_taluka') {
      const matched = matchJurisdictionFromText(trimmed, draftFlow.jurisdictions)
      const jurisdictionId = matched?.id ?? ''
      const talukaName = matched?.name ?? trimmed
      saveCitizenDraftMemory({
        ...(jurisdictionId ? { jurisdictionId } : {}),
        talukaName,
      })
      advanceDraftWizard({ ...draftFlow, jurisdictionId, talukaName })
      return
    }
    if (draftFlow.step === 'asking_address') {
      handleAddressAnswer(trimmed)
      return
    }
    if (draftFlow.step === 'asking_photo_choice') {
      if (/\b(yes|yeah|yep|sure|ok|okay|haan|ha|ho|upload|photo|image|pic)\b/i.test(trimmed)) {
        if (!textToSend) {
          // Already appended citizen bubble in snapshot; transition straight to upload prompt
          setDraftFlow((prev) => ({ ...prev, step: 'uploading_photo', photoError: null }))
          setMessages((prev) => [
            ...prev,
            {
              id: nextId('prompt-upload'),
              role: 'assistant',
              content:
                'Please upload your photo(s) below (JPG, PNG, or WEBP up to 10 MB). When ready, click "Fill Grievance Form".',
              draftPromptKind: 'upload_photo',
            },
          ])
        } else {
          await handlePhotoChoice(true)
        }
        return
      }
      if (/\b(no|nope|nahi|nako|skip|without|fill|proceed)\b/i.test(trimmed)) {
        await finalizeAndFillRaiseGrievance(draftFlow)
        return
      }
      setMessages((prev) => [
        ...prev,
        {
          id: nextId('clarify-photo'),
          role: 'assistant',
          content: 'Would you like to upload a photo? Please reply Yes or No, or use the buttons below.',
          draftPromptKind: 'photo_choice',
        },
      ])
      return
    }
    if (draftFlow.step === 'uploading_photo') {
      if (/\b(done|fill|submit|ready|finish|skip|proceed)\b/i.test(trimmed)) {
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

    setLoading(true)

    try {
      const { sid, tok, token } = await ensureSession()
      let activeSid = sid
      let activeTok = tok
      const liveObs = captureSafePageObservation()
      let resp: Awaited<ReturnType<typeof sendSupportMessage>>
      try {
        resp = await sendSupportMessage(
          sid,
          trimmed,
          locale,
          pageMeta.context,
          token,
          tok,
          liveObs,
        )
      } catch (err) {
        const msg = err instanceof Error ? err.message.toLowerCase() : ''
        if (msg.includes('404') || msg.includes('not found') || msg.includes('session_not_found')) {
          const fresh = await ensureSession(true)
          activeSid = fresh.sid
          activeTok = fresh.tok
          resp = await sendSupportMessage(
            fresh.sid,
            trimmed,
            locale,
            pageMeta.context,
            fresh.token,
            fresh.tok,
            liveObs,
          )
        } else {
          throw err
        }
      }
      if (resp.guidance_state) {
        setGuidanceState(resp.guidance_state)
      }
      if (resp.dynamic_guide_action) {
        runGuideAction(resp.dynamic_guide_action, activeSid, activeTok)
      }
      const detectedTour =
        resp.guide_instruction?.tour_id ??
        tourHint ??
        (resp.intent === 'support.app_navigation' || resp.intent === 'support.submission_guidance'
          ? pageMeta.quickActions.find((q) => q.tourId)?.tourId
          : undefined)

      const canOfferDraft =
        resp.intent !== 'support.personal_grievance_status' &&
        resp.intent !== 'support.emergency' &&
        (Boolean(resp.grievance_draft) ||
          resp.intent === 'support.submission_guidance' ||
          resp.suggested_actions?.some((a) => a.topic_id === 'submit_grievance') ||
          looksLikeDraftOfferReply(resp.reply) ||
          looksLikeCivicProblem(trimmed))
      setMessages((prev) => [
        ...prev,
        {
          id: resp.message_id,
          role: 'assistant',
          content: resp.reply,
          intent: resp.intent,
          citations: resp.citations,
          suggestedActions: resp.suggested_actions,
          grievanceDraft: resp.grievance_draft,
          tourId: detectedTour,
          canDraftGrievance: canOfferDraft,
          errorRetryText: resp.error?.retryable ? trimmed : undefined,
          providerLabel: resp.provider_used
            ? `${resp.provider_used}${resp.fallback_used ? ' (local fallback)' : ''}`
            : undefined,
        },
      ])
    } catch (err) {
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
      setLoading(false)
    }
  }

  const handleNewConversation = () => {
    setSessionId(null)
    setAnonToken(null)
    setMessages([])
    setActiveTicket(null)
    setShowHandoff(false)
    setAudioUrl(null)
    setDraftFlow(INITIAL_DRAFT_FLOW)
    if (typeof window !== 'undefined') {
      window.sessionStorage.removeItem(SESSION_STORAGE_KEY)
    }
  }

  const processVoiceBlob = async (blob: Blob) => {
    setLoading(true)
    try {
      const { sid, tok, token } = await ensureSession()
      let activeSid = sid
      let activeTok = tok
      const liveObs = captureSafePageObservation()
      let voiceRes: Awaited<ReturnType<typeof sendVoiceTurn>>
      try {
        voiceRes = await sendVoiceTurn(
          sid,
          { audioBlob: blob, pageObservation: liveObs },
          token,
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
            { audioBlob: blob, pageObservation: liveObs },
            fresh.token,
            fresh.tok,
          )
        } else {
          throw err
        }
      }
      if (!voiceRes.transcript && !voiceRes.assistant_reply) {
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
      }
      if (voiceRes.guidance_state) {
        setGuidanceState(voiceRes.guidance_state)
      }
      if (voiceRes.dynamic_guide_action) {
        runGuideAction(voiceRes.dynamic_guide_action, activeSid, activeTok)
      }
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
          },
        ])
      }
      if (voiceRes.audio_base64 && voiceRes.audio_content_type) {
        setAudioUrl(`data:${voiceRes.audio_content_type};base64,${voiceRes.audio_base64}`)
      } else if (
        voiceRes.assistant_reply &&
        typeof window !== 'undefined' &&
        'speechSynthesis' in window
      ) {
        try {
          window.speechSynthesis.cancel()
          const utter = new SpeechSynthesisUtterance(voiceRes.assistant_reply)
          utter.lang = locale === 'hi' ? 'hi-IN' : locale === 'mr' ? 'mr-IN' : 'en-IN'
          window.speechSynthesis.speak(utter)
        } catch {
          // Ignore speechSynthesis fallback errors
        }
      }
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
    }
  }

  useEffect(() => {
    if (!audioUrl || !audioPlayerRef.current) return
    audioPlayerRef.current.load()
    void audioPlayerRef.current.play().catch(() => {
      // Autoplay may be blocked if user hasn't interacted yet
    })
  }, [audioUrl])

  useEffect(() => {
    return () => {
      if (voiceHandleRef.current) {
        void voiceHandleRef.current.destroy()
        voiceHandleRef.current = null
      }
    }
  }, [])

  const handleToggleVoice = async () => {
    if (voiceHandleRef.current) {
      await voiceHandleRef.current.destroy()
      voiceHandleRef.current = null
      setRecording(false)
      setVoiceStatus('idle')
      audioPlayerRef.current?.pause()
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
      const handle = await createHandsFreeVoiceAgent({
        onStatusChange: (st) => {
          setVoiceStatus(st === 'error' ? 'idle' : st)
        },
        onUserSpeechStart: () => {
          if (audioPlayerRef.current && !audioPlayerRef.current.paused) {
            audioPlayerRef.current.pause()
          }
        },
        onUserUtterance: async (wavBlob) => {
          await processVoiceBlob(wavBlob)
        },
      })
      voiceHandleRef.current = handle
      setRecording(true)
      return
    } catch {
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

  const handleJoinHumanQueue = async () => {
    setHandoffError(null)
    if (!consentChecked) {
      setHandoffError('Please confirm consent to share your conversation summary.')
      return
    }
    try {
      const { sid, tok, token } = await ensureSession()
      const ticket = await requestHumanHandoff(
        {
          session_id: sid,
          consent_to_share_summary: true,
          preferred_language: locale,
          idempotency_key: nextId(`handoff-${sid}`),
        },
        token,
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
      const { sid, tok, token } = await ensureSession()
      const ticket = await requestCallback(
        {
          session_id: sid,
          consent_to_share_summary: true,
          contact_phone_or_hint: callbackPhone.trim(),
          preferred_time_window: callbackWindow,
          preferred_language: locale,
          idempotency_key: nextId(`callback-${sid}`),
        },
        token,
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
      const token = await resolveAuthToken()
      const updated = await cancelHandoffTicket(activeTicket.ticket_id, token, anonToken)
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
      void resolveAuthToken()
        .then((token) => observeGuidanceProgress(sessionId, obs, token, anonToken))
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
      void resolveAuthToken()
        .then((token) => observeGuidanceProgress(sessionId, obs, token, anonToken))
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
  }, [sessionId, guidanceStatus, resolveAuthToken, anonToken, pathname, search, speakStepHint])

  return (
    <div
      data-support-companion-root="true"
      className="fixed bottom-5 right-5 z-40 flex flex-col items-end gap-2"
    >
      {isOpen && (
        <section
          aria-label="LokSuno Citizen Support Companion"
          className="flex w-[calc(100vw-2rem)] max-h-[78vh] flex-col overflow-hidden rounded-2xl border border-[#e5e5e5] bg-white shadow-2xl sm:w-[396px]"
        >
          {/* Header */}
          <header className="flex items-center justify-between border-b border-[#fca311]/30 bg-[#14213d] px-4 py-3.5 text-white">
            <div className="flex items-center gap-2.5">
              <span className="flex h-8 w-8 items-center justify-center rounded-lg bg-[#fca311] text-[#000000] shadow-xs">
                <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" className="h-4 w-4" aria-hidden="true">
                  <path d="M12 3a7 7 0 0 1 7 7v4a3 3 0 0 1-3 3h-1l-3 3-3-3H8a3 3 0 0 1-3-3v-4a7 7 0 0 1 7-7Z" />
                  <circle cx="9.5" cy="10.5" r="1" fill="currentColor" />
                  <circle cx="14.5" cy="10.5" r="1" fill="currentColor" />
                </svg>
              </span>
              <div>
                <h2 className="text-sm font-semibold tracking-tight leading-tight">LokSuno Sahayak</h2>
                <p className="text-[11px] text-[#e5e5e5]/85">{pageMeta.context.page_title}</p>
              </div>
            </div>

            <div className="flex items-center gap-1.5">
              <select
                aria-label="Assistant language"
                value={locale}
                onChange={(e) => setLocale(e.target.value as SupportedLocale)}
                className="rounded-md border border-white/20 bg-[#1f325c] px-1.5 py-1 text-xs font-medium text-white focus:border-[#fca311] focus:outline-none"
              >
                <option value="en">EN</option>
                <option value="hi">HI</option>
                <option value="mr">MR</option>
              </select>
              <button
                type="button"
                onClick={handleNewConversation}
                title="New conversation"
                className="rounded-md px-2 py-1 text-xs font-medium text-[#e5e5e5] hover:bg-white/10 hover:text-[#fca311] transition"
              >
                New
              </button>
              <button
                type="button"
                onClick={() => setIsOpen(false)}
                aria-label="Minimise assistant"
                className="inline-flex h-7 w-7 items-center justify-center rounded-md text-[#e5e5e5] hover:bg-white/10 hover:text-white transition"
              >
                <svg viewBox="0 0 20 20" className="h-4 w-4" fill="currentColor" aria-hidden="true">
                  <path fillRule="evenodd" d="M4 10a.75.75 0 0 1 .75-.75h10.5a.75.75 0 0 1 0 1.5H4.75A.75.75 0 0 1 4 10Z" clipRule="evenodd" />
                </svg>
              </button>
            </div>
          </header>

          {/* Body: either Human Support view or Chat view */}
          {showHandoff ? (
            <div className="flex-1 space-y-3 overflow-y-auto p-4 text-xs text-[var(--ls-ink)]">
              <div className="flex items-center justify-between">
                <h3 className="text-sm font-semibold text-[#14532d]">Human Support & Callback</h3>
                <button
                  type="button"
                  onClick={() => setShowHandoff(false)}
                  className="rounded border border-[var(--ls-border)] px-2 py-1 text-xs hover:bg-stone-100"
                >
                  Back to AI
                </button>
              </div>

              {activeTicket ? (
                <div className="space-y-2 rounded-lg border border-[#166534]/25 bg-[#f0fdf4] p-3">
                  <p className="font-semibold text-[#14532d]">
                    Status: {activeTicket.status}
                  </p>
                  <p className="text-[var(--ls-muted)]">{activeTicket.honest_status_note}</p>
                  <p className="text-[11px] text-[var(--ls-muted)]">
                    Ticket: {activeTicket.ticket_id}
                  </p>
                  {activeTicket.status !== 'CANCELLED' && (
                    <button
                      type="button"
                      onClick={handleCancelTicket}
                      className="rounded border border-red-300 bg-white px-2.5 py-1 text-xs font-medium text-red-700 hover:bg-red-50"
                    >
                      Cancel Request
                    </button>
                  )}
                </div>
              ) : (
                <div className="space-y-3">
                  <label className="flex items-start gap-2 rounded border border-[var(--ls-border)] bg-stone-50 p-2.5">
                    <input
                      type="checkbox"
                      checked={consentChecked}
                      onChange={(e) => setConsentChecked(e.target.checked)}
                      className="mt-0.5"
                    />
                    <span>
                      I consent to sharing a non-sensitive summary of this conversation with an
                      authorised LokSuno support representative.
                    </span>
                  </label>

                  <button
                    type="button"
                    onClick={handleJoinHumanQueue}
                    className="w-full rounded-md bg-[#15803d] px-3 py-2 text-xs font-semibold text-white hover:bg-[#166534]"
                  >
                    Join Human Support Queue
                  </button>

                  <div className="border-t border-[var(--ls-border)] pt-3 space-y-2">
                    <p className="font-semibold">Or request a callback</p>
                    <input
                      type="tel"
                      value={callbackPhone}
                      onChange={(e) => setCallbackPhone(e.target.value)}
                      placeholder="Phone number (7-20 digits)"
                      className="w-full rounded border border-[var(--ls-border)] px-2.5 py-1.5 text-xs"
                    />
                    <select
                      aria-label="Preferred callback window"
                      value={callbackWindow}
                      onChange={(e) =>
                        setCallbackWindow(
                          e.target.value as
                            | 'MORNING_9_12'
                            | 'AFTERNOON_12_16'
                            | 'EVENING_16_19'
                            | 'ANYTIME',
                        )
                      }
                      className="w-full rounded border border-[var(--ls-border)] px-2.5 py-1.5 text-xs"
                    >
                      <option value="ANYTIME">Anytime</option>
                      <option value="MORNING_9_12">Morning (9 AM - 12 PM)</option>
                      <option value="AFTERNOON_12_16">Afternoon (12 PM - 4 PM)</option>
                      <option value="EVENING_16_19">Evening (4 PM - 7 PM)</option>
                    </select>
                    <button
                      type="button"
                      onClick={handleScheduleCallback}
                      className="w-full rounded-md border border-[#15803d] bg-white px-3 py-2 text-xs font-semibold text-[#15803d] hover:bg-[#f0fdf4]"
                    >
                      Request Callback
                    </button>
                  </div>

                  {handoffError && <p className="text-xs text-red-700">{handoffError}</p>}
                </div>
              )}
            </div>
          ) : (
            <>
              {/* Contextual quick actions */}
              <div className="flex flex-wrap gap-1.5 border-b border-[#e5e5e5] bg-[#f5f5f5] px-3 py-2.5">
                {pageMeta.quickActions.map((qa) => (
                  <button
                    key={qa.id}
                    type="button"
                    onClick={() => void handleSend(qa.prompt, qa.tourId)}
                    className="rounded-full border border-[#e5e5e5] bg-white px-2.5 py-1 text-[11px] font-medium text-[#14213d] transition hover:border-[#fca311] hover:bg-[#fffbeb]"
                  >
                    {qa.label}
                  </button>
                ))}
                <button
                  type="button"
                  onClick={() => triggerDraftWorkflowFromButton()}
                  className="rounded-full border border-[#15803d]/40 bg-[#f0fdf4] px-2.5 py-1 text-[11px] font-semibold text-[#14532d] transition hover:bg-[#dcfce7]"
                >
                  Draft grievance for me
                </button>
              </div>

              {guidanceState &&
                ['GUIDING', 'WAITING_FOR_USER', 'PAUSED', 'REPLANNING', 'VERIFYING'].includes(
                  guidanceState.status,
                ) && (
                  <div className="flex items-center justify-between border-b border-[var(--ls-border)] bg-emerald-50 px-3 py-1.5 text-[11px] text-[#14532d]">
                    <span className="font-semibold">
                      Guide Mode ({guidanceState.status.toLowerCase().replace(/_/g, ' ')})
                    </span>
                    <div className="flex items-center gap-1.5">
                      {guidanceState.status === 'PAUSED' ? (
                        <button
                          type="button"
                          onClick={() => void handleGuidanceControl('resume')}
                          className="rounded border border-[#15803d] bg-white px-2 py-0.5 font-medium"
                        >
                          Resume
                        </button>
                      ) : (
                        <button
                          type="button"
                          onClick={() => void handleGuidanceControl('pause')}
                          className="rounded border border-[var(--ls-border)] bg-white px-2 py-0.5 font-medium"
                        >
                          Pause
                        </button>
                      )}
                      <button
                        type="button"
                        onClick={() => void handleGuidanceControl('cancel')}
                        className="rounded border border-red-300 bg-white px-2 py-0.5 font-semibold text-red-700 hover:bg-red-50"
                      >
                        Exit Guide Mode
                      </button>
                    </div>
                  </div>
                )}

              {/* Messages */}
              <div className="flex-1 space-y-3 overflow-y-auto p-3 text-xs">
                {messages.length === 0 && (
                  <p className="rounded-lg border border-[var(--ls-border)] bg-stone-50 p-3 text-[var(--ls-muted)]">
                    Ask in English, Hindi, or Marathi about filing a grievance, checking status,
                    departments, or navigating LokSuno.
                  </p>
                )}
                {messages.map((m) => (
                  <div
                    key={m.id}
                    className={`flex flex-col gap-1 ${
                      m.role === 'citizen' ? 'items-end' : 'items-start'
                    }`}
                  >
                    <div
                      className={`max-w-[88%] whitespace-pre-wrap rounded-lg px-3 py-2 leading-relaxed ${
                        m.role === 'citizen'
                          ? 'bg-[#15803d] text-white'
                          : 'border border-[var(--ls-border)] bg-stone-50 text-[var(--ls-ink)]'
                      }`}
                    >
                      {m.content}
                    </div>

                    {m.citations && m.citations.length > 0 && (
                      <div className="flex flex-wrap gap-1">
                        {m.citations.map((c) => (
                          <span
                            key={c.document_id}
                            className="rounded bg-emerald-50 px-2 py-0.5 text-[10px] text-[#166534] border border-emerald-200"
                          >
                            Source: {c.title}
                          </span>
                        ))}
                      </div>
                    )}

                    {m.suggestedActions && m.suggestedActions.length > 0 && (
                      <div className="flex flex-wrap gap-1">
                        {m.suggestedActions.map((act) => (
                          <button
                            key={act.topic_id}
                            type="button"
                            onClick={() => navigateSafe(act.route)}
                            className="rounded border border-[#166534]/30 bg-white px-2 py-0.5 text-[11px] font-medium text-[#14532d] hover:bg-[#f0fdf4]"
                          >
                            {act.label}
                          </button>
                        ))}
                      </div>
                    )}

                    {!m.draftPromptKind &&
                      (Boolean(m.grievanceDraft) ||
                        m.canDraftGrievance ||
                        m.intent === 'support.submission_guidance' ||
                        (m.intent === 'support.general_help' &&
                          m.suggestedActions?.some((a) => a.topic_id === 'submit_grievance'))) && (
                        <button
                          type="button"
                          onClick={() => triggerDraftWorkflowFromButton(m.grievanceDraft)}
                          className="rounded border border-[#15803d] bg-[#f0fdf4] px-2.5 py-1 text-[11px] font-semibold text-[#14532d] hover:bg-[#dcfce7]"
                        >
                          Draft the grievance for me
                        </button>
                      )}

                    {m.draftPromptKind === 'taluka' && draftFlow.step === 'asking_taluka' && (
                      <div className="flex flex-wrap gap-1">
                        {(draftFlow.jurisdictions.length > 0
                          ? draftFlow.jurisdictions.map((j) => j.name)
                          : FALLBACK_TALUKA_OPTIONS
                        ).map((talukaOption) => (
                          <button
                            key={talukaOption}
                            type="button"
                            onClick={() => handleSelectTalukaAnswer(talukaOption)}
                            className="rounded border border-[#14213d]/30 bg-white px-2 py-0.5 text-[11px] font-medium text-[#14213d] hover:bg-[#fffbeb]"
                          >
                            {talukaOption}
                          </button>
                        ))}
                      </div>
                    )}

                    {m.draftPromptKind === 'address' && draftFlow.step === 'asking_address' && (
                      <button
                        type="button"
                        onClick={() => void handleRetryLocationForAddress()}
                        className="rounded border border-[#15803d] bg-[#f0fdf4] px-2.5 py-1 text-[11px] font-semibold text-[#14532d] hover:bg-[#dcfce7]"
                      >
                        Use Current Location
                      </button>
                    )}

                    {m.draftPromptKind === 'photo_choice' &&
                      draftFlow.step === 'asking_photo_choice' && (
                        <div className="flex flex-wrap gap-1.5">
                          <button
                            type="button"
                            onClick={() => void handlePhotoChoice(true)}
                            className="rounded border border-[#15803d] bg-[#15803d] px-2.5 py-1 text-[11px] font-semibold text-white hover:bg-[#166534]"
                          >
                            Yes, upload photo
                          </button>
                          <button
                            type="button"
                            onClick={() => void handlePhotoChoice(false)}
                            className="rounded border border-[#14213d]/30 bg-white px-2.5 py-1 text-[11px] font-medium text-[#14213d] hover:bg-stone-100"
                          >
                            No, fill form now
                          </button>
                        </div>
                      )}

                    {m.draftPromptKind === 'upload_photo' &&
                      draftFlow.step === 'uploading_photo' && (
                        <div className="w-full max-w-[92%] space-y-2 rounded-lg border border-[#15803d]/35 bg-[#f0fdf4]/70 p-2.5">
                          <input
                            ref={draftFileInputRef}
                            type="file"
                            accept={EVIDENCE_INPUT_ACCEPT}
                            multiple
                            aria-label="Upload grievance evidence photo"
                            onChange={handleDraftPhotoSelected}
                            className="hidden"
                          />
                          <div className="flex flex-wrap items-center gap-2">
                            <button
                              type="button"
                              onClick={() => draftFileInputRef.current?.click()}
                              className="rounded border border-[#14213d] bg-white px-2.5 py-1 text-[11px] font-semibold text-[#14213d] hover:bg-[#fffbeb]"
                            >
                              Choose Photo(s)
                            </button>
                            <button
                              type="button"
                              onClick={() => void finalizeAndFillRaiseGrievance(draftFlow)}
                              className="rounded bg-[#15803d] px-3 py-1 text-[11px] font-semibold text-white hover:bg-[#166534]"
                            >
                              {draftFlow.stagedFiles.length > 0
                                ? `Fill Grievance Form (${draftFlow.stagedFiles.length})`
                                : 'Skip & Fill Grievance Form'}
                            </button>
                          </div>
                          {draftFlow.photoError && (
                            <p className="text-[11px] text-red-700">{draftFlow.photoError}</p>
                          )}
                          {draftFlow.stagedFiles.length > 0 && (
                            <ul className="space-y-1">
                              {draftFlow.stagedFiles.map((f, idx) => (
                                <li
                                  key={`${f.name}-${idx}`}
                                  className="flex items-center justify-between gap-2 rounded bg-white px-2 py-1 text-[11px]"
                                >
                                  <span className="truncate">{f.name}</span>
                                  <button
                                    type="button"
                                    onClick={() =>
                                      setDraftFlow((prev) => ({
                                        ...prev,
                                        stagedFiles: prev.stagedFiles.filter((_, i) => i !== idx),
                                      }))
                                    }
                                    className="text-red-700 hover:underline"
                                  >
                                    Remove
                                  </button>
                                </li>
                              ))}
                            </ul>
                          )}
                        </div>
                      )}

                    {m.errorRetryText && (
                      <button
                        type="button"
                        onClick={() => void handleSend(m.errorRetryText)}
                        className="text-[11px] font-medium text-[#15803d] underline"
                      >
                        Retry
                      </button>
                    )}

                    {m.providerLabel && (
                      <span className="text-[10px] text-[var(--ls-muted)]">
                        {m.providerLabel}
                      </span>
                    )}
                  </div>
                ))}

                {loading && (
                  <p className="text-[11px] italic text-[var(--ls-muted)]">
                    Processing your request...
                  </p>
                )}

                {audioUrl && (
                  <audio ref={audioPlayerRef} autoPlay controls src={audioUrl} className="w-full h-8">
                    <track kind="captions" />
                  </audio>
                )}

                {voiceStatus !== 'idle' && (
                  <p className="text-[11px] font-medium text-[#15803d]">
                    {voiceStatus === 'initializing'
                      ? 'Loading human-voice noise filter...'
                      : voiceStatus === 'speaking'
                        ? 'Human voice detected — listening...'
                        : 'Hands-free Voice Agent active (listening for human voice)...'}
                  </p>
                )}
              </div>

              {/* Footer input */}
              <div className="border-t border-[var(--ls-border)] bg-white p-2.5 space-y-2">
                <form
                  onSubmit={(e) => {
                    e.preventDefault()
                    void handleSend()
                  }}
                  className="flex items-center gap-1.5"
                >
                  <input
                    type="text"
                    value={input}
                    onChange={(e) => setInput(e.target.value)}
                    placeholder="Ask LokSuno Sahayak..."
                    className="flex-1 rounded-lg border border-[#e5e5e5] bg-[#f5f5f5] px-3 py-2 text-xs text-[#000000] placeholder:text-[#4b5563] focus:border-[#14213d] focus:bg-white focus:outline-none"
                  />
                  <button
                    type="button"
                    onClick={() => void handleToggleVoice()}
                    aria-label={recording ? 'Stop voice agent' : 'Start hands-free voice agent'}
                    className={`inline-flex h-8 w-8 items-center justify-center rounded-lg border text-xs font-medium transition ${
                      recording
                        ? 'border-red-600 bg-red-600 text-white'
                        : 'border-[#e5e5e5] bg-white text-[#14213d] hover:border-[#fca311] hover:bg-[#fffbeb]'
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
                    disabled={loading || !input.trim()}
                    className="rounded-lg bg-[#14213d] px-3.5 py-2 text-xs font-semibold text-white transition hover:bg-[#1f325c] disabled:opacity-45"
                  >
                    Send
                  </button>
                </form>

                <div className="flex items-center justify-between text-[11px] text-[#4b5563]">
                  <button
                    type="button"
                    onClick={() => setShowHandoff(true)}
                    className="font-medium text-[#14213d] underline decoration-[#fca311] underline-offset-2 hover:text-[#000000]"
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

      {/* Floating 3D Bot Launcher */}
      <MiniBotLauncher isOpen={isOpen} onClick={() => setIsOpen((prev) => !prev)} />
    </div>
  )
}
