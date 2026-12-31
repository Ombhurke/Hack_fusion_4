import type { PriorityLevel } from '../../types/citizen'
import type { OfficerStageKey } from './officerWorkflowStage'

export type QueueNextStepKey =
  | 'officer_review'
  | 'ai_working'
  | 'external_reply'
  | 'citizen_feedback'
  | 'needs_attention'
  | 'resolved'

export function getWorkflowLabel(canonicalStatus: string, fallback?: string): string {
  const s = (canonicalStatus || '').toUpperCase()
  if (
    s === 'SUBMITTED' ||
    s === 'TRIAGE_PENDING' ||
    s === 'PENDING_REVIEW' ||
    s === 'NEEDS_CLARIFICATION'
  ) {
    return 'Under review'
  }
  if (s === 'ASSIGNED') return 'Assigned'
  if (s === 'IN_PROGRESS') return 'In progress'
  if (s === 'RESOLUTION_PENDING_REVIEW') return 'Verification'
  if (s === 'RESOLVED') return 'Resolved'
  if (s === 'CLOSED') return 'Closed'
  if (s === 'ESCALATED') return 'Escalated'
  if (s === 'REOPENED') return 'Reopened'
  if (s === 'DISPUTED') return 'Disputed'
  return fallback || 'Under review'
}

export function getPriorityDotClass(priority: PriorityLevel | null): string {
  switch (priority) {
    case 'CRITICAL':
      return 'bg-[var(--ls-state-danger-fg)]'
    case 'HIGH':
      return 'bg-[var(--ls-state-danger-icon)]'
    case 'MEDIUM':
      return 'bg-[var(--ls-state-warning-icon)]'
    case 'LOW':
      return 'bg-[var(--ls-muted)]'
    default:
      return 'bg-[var(--ls-border-strong)]'
  }
}

export function splitCaseDateParts(iso: string, language = 'en'): { date: string; time: string } {
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) {
    return { date: iso, time: '' }
  }
  const date = d.toLocaleDateString(`${language}-IN`, {
    day: '2-digit',
    month: 'short',
    year: 'numeric',
    timeZone: 'Asia/Kolkata',
  })
  const time = d
    .toLocaleTimeString(`${language}-IN`, {
      hour: '2-digit',
      minute: '2-digit',
      hour12: true,
      timeZone: 'Asia/Kolkata',
    })
    .toUpperCase()
  return { date, time }
}

export function getStageBannerHeadline(stageKey: OfficerStageKey, canonicalStatus: string): string {
  const s = (canonicalStatus || '').toUpperCase()
  if (stageKey === 'resolved' || s === 'RESOLVED' || s === 'CLOSED') {
    return s === 'CLOSED' ? 'Case closed' : 'Case resolved'
  }
  if (stageKey === 'ai_working') return 'AI review in progress'
  if (stageKey === 'waiting_external') return 'Waiting for field reply'
  if (stageKey === 'awaiting_citizen') return 'Waiting for citizen response'
  if (stageKey === 'failed') return 'Attention needed on workflow step'
  if (stageKey === 'action_required') {
    if (s === 'RESOLUTION_PENDING_REVIEW') return 'Verify resolution evidence'
    return 'Review the report'
  }
  return 'Review the report'
}

export function getNextStepKeyFromStage(stageKey: OfficerStageKey): QueueNextStepKey {
  switch (stageKey) {
    case 'ai_working':
      return 'ai_working'
    case 'waiting_external':
      return 'external_reply'
    case 'awaiting_citizen':
      return 'citizen_feedback'
    case 'failed':
      return 'needs_attention'
    case 'resolved':
      return 'resolved'
    case 'action_required':
    case 'idle':
    default:
      return 'officer_review'
  }
}

export function getQueueNextStepKey(item: {
  canonical_status: string
  ai_risk_level?: string | null
}): QueueNextStepKey {
  const s = (item.canonical_status || '').toUpperCase()
  if (s === 'RESOLVED' || s === 'CLOSED') return 'resolved'
  if (s === 'RESOLUTION_PENDING_REVIEW' || s === 'NEEDS_CLARIFICATION') return 'citizen_feedback'
  if (s === 'ESCALATED' || s === 'DISPUTED' || s === 'REOPENED') return 'needs_attention'
  if (s === 'ASSIGNED') return 'external_reply'
  if (s === 'IN_PROGRESS') {
    return (item.ai_risk_level || '').toUpperCase() === 'RUNNING' ? 'ai_working' : 'external_reply'
  }
  return 'officer_review'
}

/**
 * Deduplicate and shorten location text so headers never show
 * "Waghala, Pangri Tarf Asadwan, Nanded · Nanded".
 */
export function formatCompactLocation(
  locality?: string | null,
  taluka?: string | null,
): { primary: string; secondary: string; inline: string } {
  const rawParts = (locality || '')
    .split(',')
    .map((p) => p.trim())
    .filter(Boolean)
  const talukaClean = (taluka || '').trim()

  const seen = new Set<string>()
  const deduped: string[] = []
  for (const part of rawParts) {
    const key = part.toLowerCase()
    if (!seen.has(key)) {
      seen.add(key)
      deduped.push(part)
    }
  }

  // Drop trailing district/taluka from locality parts if taluka is shown separately
  const filtered = talukaClean
    ? deduped.filter((p) => p.toLowerCase() !== talukaClean.toLowerCase())
    : deduped

  const primary = filtered[0] || deduped[0] || talukaClean || 'Location not set'
  const secondary =
    talukaClean && talukaClean.toLowerCase() !== primary.toLowerCase() ? talukaClean : ''
  const inline = secondary ? `${primary} · ${secondary}` : primary
  return { primary, secondary, inline }
}

/**
 * Convert screaming-snake policy codes (e.g. CROSS_DEPARTMENT_REROUTE_REQUIRES_CONFIRMATION)
 * into clean, concise human-readable English.
 */
export function humanizePolicyReason(raw?: string | null): string {
  const trimmed = (raw || '').trim()
  if (!trimmed) return ''
  if (!/^[A-Z0-9_]+$/.test(trimmed)) return trimmed
  const sentence = trimmed.toLowerCase().replace(/_/g, ' ')
  return sentence.charAt(0).toUpperCase() + sentence.slice(1)
}
