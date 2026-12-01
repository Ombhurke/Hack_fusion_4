import { getCurrentAccessToken } from '../../services/authService'
import type { EvidenceAnalysisResult } from './contracts'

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
