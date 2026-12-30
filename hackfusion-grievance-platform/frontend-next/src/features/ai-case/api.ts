import { API_BASE_URL as _ENV_API_BASE_URL } from '@/lib/config/env'
import { getCurrentAccessToken } from '../../services/authService'
import type {
  CaseGrievanceDraftDTO,
  DraftFieldState,
  DraftLocationConfirmation,
  EvidenceAnalysisResult,
  OfficerCopilotBrief,
  RelatedIncidentDetectionResult,
  ResolutionVerificationResult,
  TriageRecommendationResult,
  VoiceIntakeTranscript,
} from './contracts'

const API_BASE_URL = _ENV_API_BASE_URL
const TRANSIENT_HTTP_STATUSES = new Set([408, 429, 502, 503, 504])

async function aiCaseHeaders(extra?: Record<string, string>): Promise<Record<string, string>> {
  const token = await getCurrentAccessToken()
  return {
    'Content-Type': 'application/json',
    ...(token ? { Authorization: `Bearer ${token}` } : {}),
    ...(extra ?? {}),
  }
}

async function fetchCaseWithRetry(
  url: string,
  init: RequestInit,
  options?: { timeoutMs?: number; maxRetries?: number; baseDelayMs?: number },
): Promise<Response> {
  const timeoutMs = options?.timeoutMs ?? 25000
  const maxRetries = options?.maxRetries ?? 1
  const baseDelayMs = options?.baseDelayMs ?? 250
  let lastError: unknown = null

  for (let attempt = 0; attempt <= maxRetries; attempt++) {
    const controller = typeof AbortController !== 'undefined' ? new AbortController() : null
    const timer = controller ? window.setTimeout(() => controller.abort(), timeoutMs) : null
    try {
      const res = await fetch(url, controller ? { ...init, signal: controller.signal } : init)
      if (TRANSIENT_HTTP_STATUSES.has(res.status) && attempt < maxRetries) {
        const retryAfterSec = Number(res.headers.get('Retry-After') ?? '0')
        const backoff =
          retryAfterSec > 0
            ? Math.min(retryAfterSec * 1000, 1200)
            : baseDelayMs * (attempt + 1) + Math.floor(Math.random() * 50)
        await new Promise((r) => window.setTimeout(r, backoff))
        continue
      }
      return res
    } catch (err) {
      lastError = err
      if (attempt < maxRetries) {
        const backoff = baseDelayMs * (attempt + 1) + Math.floor(Math.random() * 50)
        await new Promise((r) => window.setTimeout(r, backoff))
        continue
      }
    } finally {
      if (timer !== null) window.clearTimeout(timer)
    }
  }
  throw lastError instanceof Error
    ? lastError
    : new Error('Request failed after transient retry attempts.')
}

async function parseCaseErrorDetail(res: Response, prefix: string): Promise<string> {
  const raw = await res.text().catch(() => '')
  if (raw) {
    try {
      const parsed = JSON.parse(raw) as { detail?: string }
      if (typeof parsed.detail === 'string' && parsed.detail.trim()) {
        return `${prefix} (${res.status}): ${parsed.detail.trim()}`
      }
    } catch {
      // fall back to raw response snippet
    }
  }
  return `${prefix} (${res.status})${raw ? `: ${raw}` : ''}`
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
  replayed?: boolean
  classification_job_key?: string | null
}> {
  const headers = await aiCaseHeaders({
    'Idempotency-Key': `ai-draft-${draftId}`,
  })
  const res = await fetchCaseWithRetry(
    `${API_BASE_URL}/api/v1/ai/case/drafts/${encodeURIComponent(draftId)}/submit`,
    {
      method: 'POST',
      headers,
      body: JSON.stringify({
        draft_id: draftId,
        explicit_user_confirmed: true,
        ...confirmed,
      }),
    },
    { maxRetries: 2, baseDelayMs: 120 },
  )
  if (!res.ok) {
    throw new Error(await parseCaseErrorDetail(res, 'Draft submission failed'))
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
    headers,
    body: JSON.stringify(payload),
  })
  if (!res.ok) {
    const detail = await res.text()
    throw new Error(`Officer copilot failed (${res.status}): ${detail}`)
  }
  return res.json()
}

export async function verifyResolutionWithAi(payload: {
  grievance_id: string
  original_title: string
  original_description: string
  officer_resolution_notes: string
  resolution_evidence_attached: boolean
  completion_evidence_ids?: string[]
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
