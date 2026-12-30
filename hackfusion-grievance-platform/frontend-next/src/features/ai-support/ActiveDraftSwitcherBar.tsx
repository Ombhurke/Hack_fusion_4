'use client'
import type { ChatEntry } from './supportCompanionTypes'
import { deriveConversationTitle } from './chatHistoryStorage'
import type { GrievanceDraftSummary, LocationSource, TaskTransitionKind } from './supportTypes'

interface ActiveDraftSwitcherBarProps {
  drafts: GrievanceDraftSummary[]
  activeDraftId: string | null
  messages?: ChatEntry[]
  disabled?: boolean
  onTransition: (transition: TaskTransitionKind, targetDraftId?: string) => void
  onRequestLocation?: () => void
}

function resolveDraftLabel(draft: GrievanceDraftSummary, messages?: ChatEntry[]): string {
  const raw = draft.label?.trim() ?? ''
  if (raw && raw.toLowerCase() !== 'untitled grievance' && raw.toLowerCase() !== 'new grievance draft') {
    return raw
  }
  const topic = (draft.category_name || '').trim()
  const place = (draft.taluka_name || draft.locality || '').trim()
  if (topic && place) return `${topic} (${place})`
  if (topic) return topic
  if (messages && messages.length > 0) {
    const inferred = deriveConversationTitle(messages)
    if (inferred && inferred !== 'New conversation') return inferred
  }
  if (place) return `Grievance (${place})`
  return 'New grievance draft'
}

function formatLocationProvenance(source: LocationSource, confirmed: boolean): string {
  if (source === 'live_gps_confirmed') return confirmed ? 'GPS confirmed' : 'GPS pending'
  if (source === 'current_turn_text') return confirmed ? 'Manual location' : 'Confirm location'
  if (source === 'user_confirmed_suggestion') return 'Saved (confirmed)'
  return 'Location needed'
}

function formatStageLabel(stage: GrievanceDraftSummary['lifecycle_stage']): string {
  switch (stage) {
    case 'ready_to_review':
      return 'Ready for review'
    case 'awaiting_location_confirmation':
      return 'Waiting for location'
    case 'optional_evidence_decision':
      return 'Evidence optional'
    case 'awaiting_evidence_upload':
      return 'Upload pending'
    case 'awaiting_submission_confirmation':
      return 'Confirm submit'
    case 'suspended':
      return 'Saved'
    case 'submitted':
      return 'Submitted'
    case 'retryable_failure':
      return 'Retry needed'
    default:
      return 'Collecting details'
  }
}

export function ActiveDraftSwitcherBar({
  drafts,
  activeDraftId,
  messages,
  disabled = false,
  onTransition,
  onRequestLocation,
}: ActiveDraftSwitcherBarProps) {
  const visible = drafts.filter((d) => d.lifecycle_stage !== 'cancelled')
  if (visible.length === 0) return null

  const activeDraft = visible.find((d) => d.draft_id === activeDraftId) ?? visible[0]
  const otherDrafts = visible.filter((d) => d.draft_id !== activeDraft.draft_id)
  const needsLocation =
    !activeDraft.location_confirmed &&
    activeDraft.lifecycle_stage !== 'submitted' &&
    activeDraft.lifecycle_stage !== 'suspended'

  return (
    <div
      className="flex flex-col gap-2 border-b border-[var(--ls-border)] bg-[var(--ls-surface)] px-3 py-2 text-xs text-[var(--ls-ink)]"
      role="region"
      aria-label="Active grievance drafts"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex min-w-0 flex-wrap items-center gap-2">
          <span className="truncate font-medium">{resolveDraftLabel(activeDraft, messages)}</span>
          <span className="rounded border border-[var(--ls-border)] px-1.5 py-0.5 text-[11px] text-[var(--ls-muted)]">
            {formatStageLabel(activeDraft.lifecycle_stage)}
          </span>
          <span className="text-[11px] text-[var(--ls-muted)]">
            {formatLocationProvenance(activeDraft.location_source, activeDraft.location_confirmed)}
          </span>
          {activeDraft.attachment_count > 0 ? (
            <span className="text-[11px] text-[var(--ls-muted)]">
              {activeDraft.attachment_count} file{activeDraft.attachment_count === 1 ? '' : 's'}
            </span>
          ) : null}
        </div>
        <div className="flex shrink-0 items-center gap-1.5">
          {needsLocation && onRequestLocation ? (
            <button
              type="button"
              disabled={disabled}
              onClick={onRequestLocation}
              className="rounded border border-[var(--ls-border)] px-2 py-1 text-[11px] font-medium hover:bg-[var(--ls-panel)] disabled:opacity-50"
            >
              Use current location
            </button>
          ) : null}
          <button
            type="button"
            disabled={disabled}
            onClick={() => onTransition('new_draft')}
            className="rounded border border-[var(--ls-border)] px-2 py-1 text-[11px] font-medium hover:bg-[var(--ls-panel)] disabled:opacity-50"
          >
            Start another
          </button>
          {activeDraft.lifecycle_stage !== 'submitted' ? (
            <button
              type="button"
              disabled={disabled}
              onClick={() => onTransition('cancel_current', activeDraft.draft_id)}
              className="rounded px-1.5 py-1 text-[11px] text-[var(--ls-muted)] hover:text-[var(--ls-ink)] disabled:opacity-50"
            >
              Cancel
            </button>
          ) : null}
        </div>
      </div>

      {otherDrafts.length > 0 ? (
        <div className="flex flex-wrap items-center gap-1.5 pt-0.5">
          <span className="text-[11px] text-[var(--ls-muted)]">Other drafts:</span>
          {otherDrafts.map((draft) => (
            <button
              key={draft.draft_id}
              type="button"
              disabled={disabled}
              onClick={() => onTransition('switch_draft', draft.draft_id)}
              className="rounded border border-[var(--ls-border)] bg-[var(--ls-panel)] px-2 py-0.5 text-[11px] font-medium hover:border-[var(--ls-ink)] disabled:opacity-50"
            >
              Continue {resolveDraftLabel(draft, messages)}
            </button>
          ))}
        </div>
      ) : null}
    </div>
  )
}
