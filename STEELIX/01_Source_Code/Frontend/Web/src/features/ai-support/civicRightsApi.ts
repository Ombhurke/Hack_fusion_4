import type { LanguageCode } from '../../types/citizen'

const API_BASE =
  (import.meta.env.VITE_API_BASE_URL as string | undefined)?.replace(/\/$/, '') ||
  'http://127.0.0.1:8000'

export interface CivicRightsRequestPayload {
  title?: string
  description?: string
  category_id?: string | null
  category_name?: string | null
  subcategory?: string | null
  department_name?: string | null
  taluka_name?: string | null
  locality?: string | null
  sla_days?: number | null
  tracking_ref?: string | null
  locale: LanguageCode
}

export interface CivicLawCitation {
  act_name: string
  article_or_section: string
  authority: string
}

export interface CivicRightsSource {
  title: string
  url: string
  domain: string
  fetched_via: 'olostep' | 'official_portal'
}

export interface CivicRightsResponse {
  summary_paragraph: string
  locale: LanguageCode
  laws_cited: CivicLawCitation[]
  key_rights: string[]
  things_to_know: string[]
  sources: CivicRightsSource[]
  source_mode: 'olostep_live' | 'olostep_cached' | 'curated_reference'
  olostep_invoked: boolean
  llm_synthesized: boolean
  privacy_query_used: string
  disclaimer: string
}

export async function fetchCivicRights(
  payload: CivicRightsRequestPayload,
  authToken?: string | null,
): Promise<CivicRightsResponse> {
  const headers: Record<string, string> = {
    'Content-Type': 'application/json',
  }
  if (authToken) {
    headers.Authorization = `Bearer ${authToken}`
  }
  const response = await fetch(`${API_BASE}/api/v1/ai/support/civic-rights`, {
    method: 'POST',
    headers,
    body: JSON.stringify(payload),
  })
  if (!response.ok) {
    let message = 'Unable to load civic rights information right now.'
    try {
      const errData = (await response.json()) as { detail?: string }
      if (typeof errData?.detail === 'string' && errData.detail.trim()) {
        message = errData.detail
      }
    } catch {
      // keep safe default message
    }
    throw new Error(message)
  }
  return (await response.json()) as CivicRightsResponse
}
