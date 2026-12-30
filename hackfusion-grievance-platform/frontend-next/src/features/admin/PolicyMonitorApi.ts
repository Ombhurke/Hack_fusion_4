import { API_BASE_URL as _ENV_API_BASE_URL } from '@/lib/config/env'
import { getCurrentAccessToken } from '../../services/authService'
import { LokSunoApiError } from '../../services/loksunoApi'

const API_BASE_URL = _ENV_API_BASE_URL

export interface PolicyMonitorHealthSnapshot {
  lookup_enabled: boolean
  monitoring_enabled: boolean
  publication_enabled: boolean
  notifications_enabled: boolean
  total_lookup_requests: number
  circuit_breaker_state: string
  pending_review_count: number
  published_versions_count: number
  olostep_enabled?: boolean
  lab_dataset_authoritative?: boolean
}

export interface PolicySourceView {
  source_id: string
  name: string
  jurisdiction: string
  authority_tier: number
  source_kind: string
  url: string
  department_code?: string | null
  enabled: boolean
  health_status: 'healthy' | 'source_unreachable' | 'low_confidence_ocr' | 'unconfigured'
  last_checked_at?: string | null
  parent_source_id?: string | null
}

export interface PolicyCandidateFactsView {
  change_kind: 'new' | 'updated' | 'withdrawn'
  title: string
  issuing_authority: string
  publication_date?: string | null
  effective_date?: string | null
  extract: string
  document_hash: string
  confidence: number
  read_through: 'direct' | 'olostep'
  blocking_issues: string[]
  warnings: string[]
}

export interface PolicyDiscoveryResult {
  found: number
  created_review_ids: string[]
  already_known: number
  ignored: number
  unreadable: number
  credits_used_today: number
  daily_credit_limit: number
}

export interface PolicyReviewItemView {
  review_id: string
  source_id: string
  source_name: string
  jurisdiction: string
  title: string
  source_url: string
  replacement_pdf_url?: string | null
  status: 'draft' | 'pending' | 'approved' | 'rejected' | 'superseded'
  publish_state: 'unpublished' | 'scheduled' | 'published' | 'rolled_back'
  version: number
  diff_summary: string
  added_lines: string[]
  removed_lines: string[]
  low_confidence_ocr: boolean
  ocr_confidence_note?: string | null
  affected_department_codes: string[]
  affected_active_grievance_count: number
  impact_summary: string
  published_knowledge_version?: number | null
  effective_at?: string | null
  detected_at: string
  decision_note?: string | null
  facts?: PolicyCandidateFactsView | null
}

export interface PublishedPolicyVersionView {
  knowledge_version: number
  review_id: string
  source_id: string
  title: string
  jurisdiction: string
  source_url: string
  published_at: string
  effective_at: string
  active: boolean
}

async function requestPublicInfo<T>(path: string, init: RequestInit = {}): Promise<T> {
  const token = await getCurrentAccessToken()
  const headers = new Headers(init.headers)
  if (!headers.has('Content-Type') && init.body) {
    headers.set('Content-Type', 'application/json')
  }
  if (token) {
    headers.set('Authorization', `Bearer ${token}`)
  }
  const resp = await fetch(`${API_BASE_URL}/api/v1/public-info${path}`, {
    ...init,
    headers,
  })
  if (!resp.ok) {
    let msg = `Request failed (${resp.status})`
    try {
      const body = (await resp.json()) as { detail?: string }
      if (typeof body.detail === 'string') {
        msg = body.detail
      }
    } catch {
      // ignore non-json
    }
    throw new LokSunoApiError(resp.status, msg)
  }
  return (await resp.json()) as T
}

export function fetchPublicInfoHealth(): Promise<PolicyMonitorHealthSnapshot> {
  return requestPublicInfo<PolicyMonitorHealthSnapshot>('/health')
}

export function fetchPolicySources(): Promise<PolicySourceView[]> {
  return requestPublicInfo<PolicySourceView[]>('/policy-monitor/sources')
}

export function fetchPolicyReviews(statusFilter?: string): Promise<PolicyReviewItemView[]> {
  const suffix = statusFilter ? `?status_filter=${encodeURIComponent(statusFilter)}` : ''
  return requestPublicInfo<PolicyReviewItemView[]>(`/policy-monitor/reviews${suffix}`)
}

export function fetchPublishedPolicyVersions(): Promise<PublishedPolicyVersionView[]> {
  return requestPublicInfo<PublishedPolicyVersionView[]>('/policy-monitor/published')
}

export function triggerPolicyPoll(): Promise<{
  polled: Array<Record<string, unknown>>
  scheduled_published_count: number
}> {
  return requestPublicInfo('/policy-monitor/poll', { method: 'POST' })
}

export function discoverPolicyNotices(sourceId: string): Promise<PolicyDiscoveryResult> {
  return requestPublicInfo<PolicyDiscoveryResult>(
    `/policy-monitor/sources/${encodeURIComponent(sourceId)}/discover`,
    { method: 'POST' },
  )
}

export function submitPolicyReviewDecision(
  reviewId: string,
  payload: {
    decision: 'approved' | 'rejected'
    expected_version: number
    effective_at?: string | null
    decision_note?: string | null
  },
): Promise<PolicyReviewItemView> {
  return requestPublicInfo<PolicyReviewItemView>(
    `/policy-monitor/reviews/${encodeURIComponent(reviewId)}/decision`,
    {
      method: 'POST',
      body: JSON.stringify(payload),
    },
  )
}

export function rollbackPolicyReview(
  reviewId: string,
  payload: { target_knowledge_version?: number | null; reason: string },
): Promise<{ rolled_back_review_id: string; rolled_back_version: number; restored_version?: number | null }> {
  return requestPublicInfo(
    `/policy-monitor/reviews/${encodeURIComponent(reviewId)}/rollback`,
    {
      method: 'POST',
      body: JSON.stringify(payload),
    },
  )
}
