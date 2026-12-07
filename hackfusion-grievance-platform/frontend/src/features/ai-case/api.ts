import { getCurrentAccessToken } from '../../services/authService'
import type {
  CaseEvaluationReport,
  CaseGrievanceDraftDTO,
  DraftFieldState,
  DraftLocationConfirmation,
  EvidenceAnalysisResult,
  OfficerCopilotBrief,
  RelatedIncidentDetectionResult,
  ResolutionVerificationResult,
  SlaFollowUpRecommendation,
  SupervisorOperationsDashboard,
  TriageRecommendationResult,
  VoiceIntakeTranscript,
} from './contracts'

const API_BASE_URL = import.meta.env.VITE_API_BASE_URL ?? 'http://127.0.0.1:8000'

async function aiCaseHeaders(): Promise<HeadersInit> {
  const token = await getCurrentAccessToken()
  return {
    'Content-Type': 'application/json',
    ...(token ? { Authorization: `Bearer ${token}` } : {}),
  }
}

export interface EvidenceAnalysisPayload {
  evidence_id: string
  mime_type: string
  filename?: string
  file_size_bytes?: number
  width_px?: number
  height_px?: number
  citizen_description: string
  extracted_pdf_text?: string
}

export async function analyseCaseEvidence(
  payload: EvidenceAnalysisPayload,
): Promise<EvidenceAnalysisResult> {
  const headers = await aiCaseHeaders()
  const res = await fetch(`${API_BASE_URL}/api/v1/ai/case/evidence/analyse`, {
    method: 'POST',
    headers,
    body: JSON.stringify(payload),
  })
  if (!res.ok) {
    const detail = await res.text()
    throw new Error(`Evidence analysis failed (${res.status}): ${detail}`)
  }
  return res.json()
}

export interface PrepareDraftPayload {
  draft_id?: string
  session_id?: string
  language_code: string
  citizen_message: string
  location?: DraftLocationConfirmation
  evidence_ids?: string[]
  evidence_summaries?: EvidenceAnalysisResult[]
}

export async function prepareCaseDraft(
  payload: PrepareDraftPayload,
): Promise<CaseGrievanceDraftDTO> {
  const headers = await aiCaseHeaders()
  const res = await fetch(`${API_BASE_URL}/api/v1/ai/case/drafts/prepare`, {
    method: 'POST',
    headers,
    body: JSON.stringify(payload),
  })
  if (!res.ok) {
    const detail = await res.text()
    throw new Error(`Draft preparation failed (${res.status}): ${detail}`)
  }
  return res.json()
}

export async function updateCaseDraftField(
  draftId: string,
  field_name: string,
  action: DraftFieldState,
  new_value?: string,
): Promise<CaseGrievanceDraftDTO> {
  const headers = await aiCaseHeaders()
  const res = await fetch(`${API_BASE_URL}/api/v1/ai/case/drafts/${encodeURIComponent(draftId)}/fields`, {
    method: 'PATCH',
    headers,
    body: JSON.stringify({ field_name, action, new_value }),
  })
  if (!res.ok) {
    const detail = await res.text()
    throw new Error(`Draft update failed (${res.status}): ${detail}`)
  }
  return res.json()
}

export async function submitCaseDraftExplicitly(
  draftId: string,
  confirmed?: {
    category_id?: string
    subcategory?: string
    jurisdiction_id?: string
    jurisdiction_code?: string
    locality?: string
  },
): Promise<{
  draft_id: string
  grievance_id?: string
  grievance_reference: string
  status: 'SUBMITTED'
}> {
  const headers = await aiCaseHeaders()
  const res = await fetch(`${API_BASE_URL}/api/v1/ai/case/drafts/${encodeURIComponent(draftId)}/submit`, {
    method: 'POST',
    headers,
    body: JSON.stringify({
      draft_id: draftId,
      explicit_user_confirmed: true,
      ...confirmed,
    }),
  })
  if (!res.ok) {
    const detail = await res.text()
    throw new Error(`Draft submission failed (${res.status}): ${detail}`)
  }
  return res.json()
}

export interface TriageRecommendPayload {
  draft_or_grievance_id: string
  title: string
  description: string
  broad_locality?: string
  broad_taluka?: string
  is_sensitive?: boolean
  has_evidence?: boolean
}

export async function recommendCaseTriage(
  payload: TriageRecommendPayload,
): Promise<TriageRecommendationResult> {
  const headers = await aiCaseHeaders()
  const res = await fetch(`${API_BASE_URL}/api/v1/ai/case/triage/recommend`, {
    method: 'POST',
    headers,
    body: JSON.stringify(payload),
  })
  if (!res.ok) {
    const detail = await res.text()
    throw new Error(`Triage recommendation failed (${res.status}): ${detail}`)
  }
  return res.json()
}

export async function fetchCaseRuntimeHealth(): Promise<{
  domain: string
  status: string
  live_llm_configured: boolean
  provider: string
  registered_tools_count: number
}> {
  const res = await fetch(`${API_BASE_URL}/api/v1/ai/case/runtime/health`)
  if (!res.ok) {
    throw new Error(`Runtime health check failed (${res.status})`)
  }
  return res.json()
}

export async function transcribeVoiceIntake(payload: {
  language_code: string
  audio_filename: string
  fallback_transcript_hint?: string
}): Promise<VoiceIntakeTranscript> {
  const headers = await aiCaseHeaders()
  const res = await fetch(`${API_BASE_URL}/api/v1/ai/case/drafts/voice-transcribe`, {
    method: 'POST',
    headers,
    body: JSON.stringify(payload),
  })
  if (!res.ok) {
    const detail = await res.text()
    throw new Error(`Voice transcription failed (${res.status}): ${detail}`)
  }
  return res.json()
}

export async function detectRelatedIncidents(payload: {
  source_grievance_id: string
  source_citizen_user_id: string
  category_id?: string
  title: string
  description: string
  broad_locality?: string
  candidates: Array<{
    grievance_id: string
    grievance_reference: string
    citizen_user_id: string
    category_id?: string
    title: string
    description: string
    broad_locality?: string
  }>
}): Promise<RelatedIncidentDetectionResult> {
  const headers = await aiCaseHeaders()
  const res = await fetch(`${API_BASE_URL}/api/v1/ai/case/related-incidents/detect`, {
    method: 'POST',
    headers,
    body: JSON.stringify(payload),
  })
  if (!res.ok) {
    const detail = await res.text()
    throw new Error(`Related incident detection failed (${res.status}): ${detail}`)
  }
  return res.json()
}

export async function generateOfficerCopilotBrief(payload: {
  grievance_id: string
  department_code: string
  title: string
  description: string
  evidence_summaries?: string[]
  internal_notes?: string[]
}): Promise<OfficerCopilotBrief> {
  const headers = await aiCaseHeaders()
  const res = await fetch(`${API_BASE_URL}/api/v1/ai/case/copilot/brief`, {
    method: 'POST',
    headers: { ...headers, 'X-Actor-Scope': 'officer' },
    body: JSON.stringify(payload),
  })
  if (!res.ok) {
    const detail = await res.text()
    throw new Error(`Officer copilot failed (${res.status}): ${detail}`)
  }
  return res.json()
}

export async function coordinateSlaFollowup(payload: {
  grievance_id: string
  trigger: string
  event_id: string
  current_status: string
  hours_remaining?: number
}): Promise<SlaFollowUpRecommendation> {
  const headers = await aiCaseHeaders()
  const res = await fetch(`${API_BASE_URL}/api/v1/ai/case/sla/coordinate`, {
    method: 'POST',
    headers,
    body: JSON.stringify(payload),
  })
  if (!res.ok) {
    const detail = await res.text()
    throw new Error(`SLA coordination failed (${res.status}): ${detail}`)
  }
  return res.json()
}

export async function verifyResolutionWithAi(payload: {
  grievance_id: string
  original_title: string
  original_description: string
  officer_resolution_notes: string
  resolution_evidence_attached: boolean
  citizen_feedback_note?: string
}): Promise<ResolutionVerificationResult> {
  const headers = await aiCaseHeaders()
  const res = await fetch(`${API_BASE_URL}/api/v1/ai/case/resolution/verify`, {
    method: 'POST',
    headers,
    body: JSON.stringify(payload),
  })
  if (!res.ok) {
    const detail = await res.text()
    throw new Error(`Resolution verification failed (${res.status}): ${detail}`)
  }
  return res.json()
}

export async function runCaseEvaluationSuite(): Promise<CaseEvaluationReport> {
  const headers = await aiCaseHeaders()
  const res = await fetch(`${API_BASE_URL}/api/v1/ai/case/evaluation/run`, {
    method: 'POST',
    headers,
  })
  if (!res.ok) {
    const detail = await res.text()
    throw new Error(`Evaluation run failed (${res.status}): ${detail}`)
  }
  return res.json()
}

export async function fetchSupervisorAiDashboard(payload: {
  include_historical_demo?: boolean
  geo_clusters: Array<{
    zone_code: string
    zone_name: string
    total_count: number
    resolved_last_21d_count?: number
    active_within_sla_count?: number
    approaching_sla_count?: number
    overdue_or_critical_count?: number
    data_source_type?: 'operational' | 'historical_demo'
  }>
}): Promise<SupervisorOperationsDashboard> {
  const headers = await aiCaseHeaders()
  const res = await fetch(`${API_BASE_URL}/api/v1/ai/case/supervisor/dashboard`, {
    method: 'POST',
    headers: { ...headers, 'X-Actor-Scope': 'supervisor' },
    body: JSON.stringify(payload),
  })
  if (!res.ok) {
    const detail = await res.text()
    throw new Error(`Supervisor dashboard failed (${res.status}): ${detail}`)
  }
  return res.json()
}
