import type { CategoryMasterItem, IncidentDurationCode, JurisdictionItem } from '../../types/citizen'
import type { AgentGpsPayload } from './grievanceDraftBridge'
import type {
  CitationItem,
  PrefilledGrievanceDraft,
  PublicInformationResultPayload,
  SuggestedAction,
} from './supportTypes'

export interface ChatAttachmentChip {
  filename: string
  fileKind: 'image' | 'pdf'
  status?: string
  errorReason?: string | null
}

export interface ChatEntry {
  id: string
  role: 'citizen' | 'assistant'
  content: string
  intent?: string
  citations?: CitationItem[]
  suggestedActions?: SuggestedAction[]
  grievanceDraft?: PrefilledGrievanceDraft | null
  publicInformation?: PublicInformationResultPayload | null
  attachments?: ChatAttachmentChip[]
  attachmentWarning?: string
  errorRetryText?: string
  providerLabel?: string
  canDraftGrievance?: boolean
  draftActiveQa?: boolean
  draftId?: string | null
  draftVersion?: number | null
  draftOfferLiveLocation?: boolean
  draftPromptKind?: 'taluka' | 'address' | 'photo_choice' | 'upload_photo' | 'review_draft'
}

export type DraftWizardStep =
  | 'idle'
  | 'collecting_issue'
  | 'asking_taluka'
  | 'asking_address'
  | 'asking_photo_choice'
  | 'uploading_photo'
  | 'reviewing_draft'

export interface AgentDraftFlowState {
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
  incidentDate?: string
  incidentDuration?: IncidentDurationCode | ''
  referenceNumber?: string
  desiredOutcome?: string
  gpsLocation: AgentGpsPayload | null
  stagedFiles: File[]
  photoError: string | null
  categories: CategoryMasterItem[]
  jurisdictions: JurisdictionItem[]
}

export const INITIAL_DRAFT_FLOW: AgentDraftFlowState = {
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

export const SESSION_STORAGE_KEY = 'loksuno_ai_support_session_v1'

export interface VoiceAudioPlaybackState {
  messageKey: string
  url: string
  currentTime: number
  duration: number
  hasUnspoken: boolean
  completed: boolean
  fallbackText?: string
  fallbackLang?: string
}

export interface SpeechFallbackPlaybackState {
  messageKey: string
  fullText: string
  spokenCharOffset: number
  lang: string
  hasUnspoken: boolean
  completed: boolean
}
