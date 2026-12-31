/**
 * B6 operational execution event adapter & PII sanitizer for D3 Officer Workspace.
 *
 * Adapts D1's ExecutionEventItem stream (when available) into the B6 shape:
 *   run_id, correlation_id, safe_summary, tool_outcome, timestamp, visibility.
 *
 * Safety invariants:
 * - Strictly separates 'public' and 'restricted' visibility events.
 * - Strips personal / secret fields from summaries before display.
 * - Never fabricates live execution events when upstream D1 runs are unavailable.
 */

import type { ExecutionEventItem } from '../department-ai/types'

export type B6EventVisibility = 'public' | 'restricted'

export interface B6OperationalEvent {
  event_id: string
  run_id: string | null
  correlation_id: string | null
  event_type: string
  safe_summary: string
  tool_outcome: string | null
  timestamp: string
  visibility: B6EventVisibility
}

const _RESTRICTED_EVENT_PREFIXES = [
  'private',
  'sensitive',
  'approval.denied',
  'email.body',
  'auth.',
  'rls.',
  'policy.denied',
  'policy.blocked',
]

const _EMAIL_RE = /\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b/g
const _PHONE_RE = /(?<!\d)(?:\+91[\s-]?)?[6-9]\d{9}(?!\d)/g
const _LONG_ID_RE = /(?<!\d)\d{12,16}(?!\d)/g
const _SECRET_RE = /(?:sk-[A-Za-z0-9_-]{12,}|AIza[0-9A-Za-z_-]{16,}|sb_secret_[A-Za-z0-9_-]{10,}|Bearer\s+[A-Za-z0-9._-]{16,})/gi

export function scrubB6Summary(raw: string, maxLen = 220): string {
  const cleaned = (raw || '')
    .replace(_SECRET_RE, '[redacted-secret]')
    .replace(_EMAIL_RE, '[redacted-email]')
    .replace(_PHONE_RE, '[redacted-phone]')
    .replace(_LONG_ID_RE, '[redacted-id]')
    .replace(/\s+/g, ' ')
    .trim()
  return cleaned.slice(0, maxLen)
}

export function classifyB6Visibility(
  eventType: string,
  safePayload: Record<string, unknown>,
): B6EventVisibility {
  const explicit =
    typeof safePayload.visibility === 'string' ? safePayload.visibility.trim().toLowerCase() : ''
  if (
    explicit === 'restricted' ||
    explicit === 'staff_restricted' ||
    explicit === 'private' ||
    explicit === 'internal'
  ) {
    return 'restricted'
  }
  if (safePayload.is_sensitive === true || safePayload.identity_hiding === true) {
    return 'restricted'
  }
  const lowered = (eventType || '').toLowerCase()
  if (_RESTRICTED_EVENT_PREFIXES.some((prefix) => lowered.startsWith(prefix))) {
    return 'restricted'
  }
  // Fail closed: only explicitly marked 'public' events appear to non-supervisor officers.
  if (explicit === 'public') {
    return 'public'
  }
  return 'restricted'
}

export function adaptExecutionEventsToB6(events: ExecutionEventItem[]): B6OperationalEvent[] {
  return events.map((ev) => {
    const payload = ev.safe_payload ?? {}
    const runId =
      typeof payload.run_id === 'string'
        ? payload.run_id
        : typeof payload.workflow_run_id === 'string'
          ? payload.workflow_run_id
          : null
    const correlationId =
      typeof payload.correlation_id === 'string'
        ? payload.correlation_id
        : typeof payload.trace_id === 'string'
          ? payload.trace_id
          : null
    const rawSummary =
      typeof payload.safe_summary === 'string'
        ? payload.safe_summary
        : typeof payload.summary === 'string'
          ? payload.summary
          : typeof payload.reason === 'string'
            ? payload.reason
            : ev.event_type
    const toolOutcome =
      typeof payload.tool_outcome === 'string'
        ? payload.tool_outcome
        : typeof payload.outcome === 'string'
          ? payload.outcome
          : null
    const visibility = classifyB6Visibility(ev.event_type, payload)
    return {
      event_id: String(ev.seq_id),
      run_id: runId,
      correlation_id: correlationId,
      event_type: ev.event_type,
      safe_summary: scrubB6Summary(rawSummary),
      tool_outcome: toolOutcome,
      timestamp: ev.occurred_at,
      visibility,
    }
  })
}

export function filterB6EventsByAuthority(
  events: B6OperationalEvent[],
  { canViewRestricted }: { canViewRestricted: boolean },
): B6OperationalEvent[] {
  return canViewRestricted ? events : events.filter((ev) => ev.visibility === 'public')
}
