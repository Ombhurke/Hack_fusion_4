import type { CategoryMasterItem, JurisdictionItem } from '../../types/citizen'
import type { AgentGpsPayload } from './grievanceDraftBridge'
import type { CitationItem, PrefilledGrievanceDraft, SuggestedAction } from './supportTypes'

export interface ChatEntry {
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

export type DraftWizardStep =
  | 'idle'
  | 'collecting_issue'
  | 'asking_taluka'
  | 'asking_address'
  | 'asking_photo_choice'
  | 'uploading_photo'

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

export const FALLBACK_TALUKA_OPTIONS = [
  'Nanded',
  'Mudkhed',
  'Hadgaon',
  'Kinwat',
  'Degloor',
  'Bhokar',
]

export const SESSION_STORAGE_KEY = 'loksuno_ai_support_session_v1'
