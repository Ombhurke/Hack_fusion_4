import React from 'react'
import { Bot } from 'lucide-react'
import type { LanguageCode } from '../../types/citizen'
import { EVIDENCE_INPUT_ACCEPT } from '../evidence/evidence-utils'
import { DraftReviewSubmitCard } from './DraftReviewSubmitCard'
import { requestCitizenPortalNewGrievance } from './grievanceDraftBridge'
import { PublicInformationCard } from './PublicInformationCard'
import {
  type AgentDraftFlowState,
  type ChatEntry,
} from './supportCompanionTypes'
import type { PrefilledGrievanceDraft } from './supportTypes'

import { describeVoiceStatusText } from './voicePlayback'

interface SupportMessageBubbleListProps {
  messages: ChatEntry[]
  locale?: LanguageCode
  variant?: 'floating' | 'inline'
  draftFlow: AgentDraftFlowState
  setDraftFlow: React.Dispatch<React.SetStateAction<AgentDraftFlowState>>
  draftFileInputRef: React.RefObject<HTMLInputElement | null>
  loading: boolean
  audioUrl: string | null
  audioPlayerRef: React.RefObject<HTMLAudioElement | null>
  onAudioLoadedMetadata?: (e: React.SyntheticEvent<HTMLAudioElement>) => void
  onAudioTimeUpdate?: (e: React.SyntheticEvent<HTMLAudioElement>) => void
  onAudioEnded?: (e: React.SyntheticEvent<HTMLAudioElement>) => void
  onAudioError?: (e: React.SyntheticEvent<HTMLAudioElement>) => void
  voiceStatus: 'idle' | 'initializing' | 'listening' | 'speaking'
  assistantSpeaking?: boolean
  autoplayBlocked?: boolean
  autoSpeakEnabled?: boolean
  onToggleAutoSpeak?: () => void
  onEnableAudioPlayback?: () => void
  onInterruptSpeech?: () => void
  onNavigateSafe: (route: string) => void
  onTriggerDraftWorkflow: (seedDraft?: PrefilledGrievanceDraft | null) => void
  onOpenPrefilledDraft?: (draft: PrefilledGrievanceDraft) => Promise<void>
  onShareLiveLocation?: () => Promise<void>
  onSubmitManualLocation?: (locationText: string) => Promise<void>
  onSelectTaluka: (taluka: string) => void
  onRetryLocationForAddress: () => Promise<void>
  onPhotoChoice: (wantPhoto: boolean) => Promise<void>
  onDraftPhotoSelected: (e: React.ChangeEvent<HTMLInputElement>) => void
  onFinalizeAndFillRaiseGrievance: (flow: AgentDraftFlowState) => Promise<void>
  onOpenInlineReview?: (flow: AgentDraftFlowState) => void
  onSendMessage: (
    overrideText?: string,
    tourHint?: string,
    options?: { isRetry?: boolean },
  ) => Promise<void>
}

const _DURATION_RE =
  /\b(when\b[^?.]{0,36}\bstart(?:ed)?|how\s+long|since\s+when|duration|how\s+many\s+days)\b/i
const _ACTION_ASK_RE =
  /\b(repair|resolution|outcome|action|fix|done\s+to\s+resolve|like\s+taken|like\s+for\s+this)\b/i

const _CATEGORY_SUBTYPES: Array<{ match: RegExp; options: string[] }> = [
  {
    match: /\b(pipeline|irregular|water\s+quality|low\s+pressure)\b|\bwater\b(?!.*waterlogging)/i,
    options: ['Pipeline leakage', 'Irregular water supply', 'Water quality concern', 'Other'],
  },
  {
    match: /\b(electric(?:ity|al)?|streetlight|street\s+light|wire|power\s+cut|transformer)\b/i,
    options: ['Streetlight not working', 'Exposed electrical wire / hazard', 'Frequent power cut', 'Other'],
  },
  {
    match: /\b(pothole|waterlogging)\b|\broad\b[^?.]{0,30}\b(damage|repair|surface|broken)\b/i,
    options: ['Road pothole', 'Damaged road surface', 'Waterlogging on road', 'Other'],
  },
  {
    match: /\b(drain(?:age)?|sewer|gutter|manhole)\b/i,
    options: ['Blocked drainage', 'Sewer overflow', 'Broken drain cover', 'Other'],
  },
  {
    match: /\b(garbage|waste|sanitation|dustbin|cleanliness|dumping)\b/i,
    options: ['Garbage not collected', 'Open dumping', 'Overflowing dustbin', 'Other'],
  },
  {
    match: /\b(mosquito|fogging|stray|dead\s+animal)\b/i,
    options: ['Fogging / mosquito issue', 'Dead animal removal', 'Stray animal hazard', 'Other'],
  },
  {
    match: /\b(encroach(?:ment)?|illegal\s+construction|noise|unsafe\s+(?:building|structure))\b/i,
    options: ['Illegal encroachment', 'Noise pollution', 'Unsafe structure', 'Other'],
  },
  {
    match: /\b(tree|park|footpath|branch)\b/i,
    options: ['Fallen tree / branch', 'Damaged footpath', 'Park maintenance', 'Other'],
  },
  {
    match: /\b(bill(?:ing)?|tax|certificate|ration|pds|pension)\b/i,
    options: ['Wrong billing / tax', 'Pending certificate', 'Ration / PDS issue', 'Other'],
  },
]

const _DURATION_OPTIONS = ['Started today', '2–3 days', 'About a week', 'More than 2 weeks']
const _ACTION_OPTIONS = ['Immediate repair', 'Site inspection', 'Clean / clear the area', 'Other']

export function inferQuickReplyOptions(
  content: string,
  history: ChatEntry[] = [],
  locationAlreadyProvided = false,
): string[] {
  const low = content.toLowerCase()
  if (!low.includes('?') && !low.includes('specify') && !low.includes('whether')) {
    return []
  }

  // Strict step-by-step order: (1) Location → (2) Issue subtype → (3) Timeline → (4) Action
  if (!locationAlreadyProvided) {
    return []
  }

  // Track what the citizen already answered so we never repeat finished steps
  const citizenTexts = history
    .filter((h) => h.role === 'citizen')
    .map((h) => h.content.toLowerCase())
  const allCitizen = citizenTexts.join(' | ')

  const alreadyPickedSubtype = _CATEGORY_SUBTYPES.some((cat) =>
    cat.options
      .filter((o) => o !== 'Other')
      .some((opt) => allCitizen.includes(opt.toLowerCase())),
  )
  const alreadyPickedDuration =
    /\b(started\s+today|2\s*[–-]\s*3\s*days|about\s+a\s+week|more\s+than\s+2\s+weeks|\d+\s*(?:day|week|month|hour)s?\b|yesterday|last\s+(?:night|week|month))\b/i.test(
      allCitizen,
    )

  // Step 2: Issue subtype (only after location, until picked)
  if (!alreadyPickedSubtype) {
    for (const cat of _CATEGORY_SUBTYPES) {
      if (cat.match.test(low)) return cat.options
    }
    const parenMatch = /\((?:for example|such as|e\.g\.)[,:\s]+([^)]+)\)/i.exec(content)
    if (parenMatch?.[1]) {
      const parsed = parenMatch[1]
        .split(/,\s*|\s+or\s+/i)
        .map((s) => s.replace(/^(a|an|the)\s+/i, '').trim())
        .filter((s) => s.length >= 3 && s.length <= 42)
        .slice(0, 3)
        .map((s) => s.charAt(0).toUpperCase() + s.slice(1))
      if (parsed.length >= 2) return [...parsed, 'Other']
    }
  }

  // Step 3: Duration / timeline (only after location & subtype, until answered)
  if (_DURATION_RE.test(low) && !alreadyPickedDuration) {
    return _DURATION_OPTIONS
  }

  // Step 4: Resolution / desired action
  if (_ACTION_ASK_RE.test(low)) {
    return _ACTION_OPTIONS
  }

  return []
}

export const SupportMessageBubbleList: React.FC<SupportMessageBubbleListProps> = ({
  messages,
  locale = 'en',
  variant = 'floating',
  draftFlow,
  setDraftFlow,
  draftFileInputRef,
  loading,
  audioUrl,
  audioPlayerRef,
  onAudioLoadedMetadata,
  onAudioTimeUpdate,
  onAudioEnded,
  onAudioError,
  voiceStatus,
  assistantSpeaking = false,
  autoplayBlocked = false,
  autoSpeakEnabled,
  onToggleAutoSpeak,
  onEnableAudioPlayback,
  onInterruptSpeech,
  onNavigateSafe,
  onTriggerDraftWorkflow,
  onOpenPrefilledDraft,
  onShareLiveLocation,
  onSubmitManualLocation,
  onSelectTaluka,
  onRetryLocationForAddress,
  onPhotoChoice,
  onDraftPhotoSelected,
  onFinalizeAndFillRaiseGrievance,
  onOpenInlineReview,
  onSendMessage,
}) => {
  const [manualLocMsgId, setManualLocMsgId] = React.useState<string | null>(null)
  const [manualLocText, setManualLocText] = React.useState('')
  const locationAlreadyProvided =
    Boolean(draftFlow.locality.trim() || draftFlow.gpsLocation) ||
    messages.some(
      (h) =>
        h.role === 'citizen' &&
        /^(use my live gps location:|the issue is located at:|issue location:)/i.test(
          h.content.trim(),
        ),
    )
  return (
  <div className={variant === 'inline' ? 'space-y-4 rounded-2xl border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-4 text-sm shadow-xs sm:p-5' : 'flex-1 space-y-3 overflow-y-auto p-3 text-xs'}>
    {messages.length === 0 && variant !== 'inline' && (
      <p className="rounded-lg border border-[var(--ls-border)] bg-stone-50 p-3 text-[var(--ls-muted)]">
        Ask in English, Hindi, or Marathi about filing a grievance, checking status, departments, or
        navigating LokSuno.
      </p>
    )}
    {messages.map((m) => (
      <div
        key={m.id}
        className={`flex flex-col gap-1.5 ${m.role === 'citizen' ? 'items-end' : 'items-start'}`}
      >
        <div
          className={`max-w-[88%] whitespace-pre-wrap leading-relaxed ${
            m.role === 'citizen'
              ? variant === 'inline'
                ? 'rounded-2xl border border-[var(--ls-state-info-border)] bg-[var(--ls-state-info-bg)] px-4 py-2.5 text-[var(--ls-heading)]'
                : 'rounded-lg bg-[var(--ls-brand)] px-3 py-2 text-[var(--ls-on-brand)]'
              : variant === 'inline'
                ? 'rounded-xl bg-transparent px-1 py-1 text-[var(--ls-ink)]'
                : 'rounded-lg border border-[var(--ls-border)] bg-stone-50 px-3 py-2 text-[var(--ls-ink)]'
          }`}
        >
          {m.role === 'assistant' && variant === 'inline' ? (
            <div className="flex items-start gap-2.5">
              <span
                aria-hidden="true"
                className="mt-0.5 inline-flex h-6 w-6 shrink-0 items-center justify-center rounded-full border border-[var(--ls-border)] bg-[var(--ls-surface-subtle)] text-[var(--ls-ink-secondary)]"
              >
                <Bot size={13} strokeWidth={1.75} />
              </span>
              <span className="min-w-0 flex-1">{m.content}</span>
            </div>
          ) : (
            m.content
          )}
        </div>

        {m.attachments && m.attachments.length > 0 && (
          <div
            className={`flex flex-wrap gap-1 ${
              m.role === 'citizen' ? 'justify-end' : 'justify-start'
            }`}
          >
            {m.attachments.map((att, idx) => (
              <span
                key={`${att.filename}-${idx}`}
                className="inline-flex items-center gap-1 rounded border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-2 py-0.5 text-[10px] font-medium text-[var(--ls-ink)]"
              >
                <span>{att.fileKind === 'pdf' ? 'PDF' : 'IMG'}</span>
                <span className="max-w-[140px] truncate">{att.filename}</span>
              </span>
            ))}
          </div>
        )}

        {m.attachmentWarning && (
          <div className="max-w-[88%] rounded border border-[var(--ls-state-warning-border)] bg-[var(--ls-state-warning-bg)] px-2.5 py-1.5 text-[11px] text-[var(--ls-state-warning-fg)]">
            {m.attachmentWarning}
          </div>
        )}

        {m.citations && m.citations.length > 0 && (
          <div className="flex flex-wrap gap-1">
            {m.citations.map((c) => (
              <span
                key={c.document_id}
                className="rounded border border-[var(--ls-state-success-border)] bg-[var(--ls-state-success-bg)] px-2 py-0.5 text-[10px] text-[var(--ls-state-success-fg)]"
              >
                Source: {c.title}
              </span>
            ))}
          </div>
        )}

        {m.publicInformation && (
          <PublicInformationCard
            info={m.publicInformation}
            locale={locale}
            onNavigateSafe={onNavigateSafe}
            onTriggerDraftWorkflow={() => onTriggerDraftWorkflow(null)}
          />
        )}

        {m.suggestedActions && m.suggestedActions.length > 0 && (
          <div className="flex flex-wrap gap-1">
            {m.suggestedActions.map((act) => (
              <button
                key={act.topic_id}
                type="button"
                onClick={() => onNavigateSafe(act.route)}
                className="rounded border border-[var(--ls-state-success-border)] bg-[var(--ls-surface)] px-2 py-0.5 text-[11px] font-medium text-[var(--ls-state-success-fg)] hover:bg-[var(--ls-state-success-bg)]"
              >
                {act.label}
              </button>
            ))}
          </div>
        )}

        {m.draftOfferLiveLocation &&
          !locationAlreadyProvided &&
          m.id === messages[messages.length - 1]?.id &&
          onShareLiveLocation && (
          <div className="w-full max-w-[440px] space-y-2">
            <div className="flex flex-wrap gap-1.5">
              <button
                type="button"
                onClick={() => void onShareLiveLocation()}
                className="rounded border border-[var(--ls-state-success-border)] bg-[var(--ls-state-success-bg)] px-2.5 py-1 text-[11px] font-semibold text-[var(--ls-state-success-fg)] hover:opacity-90"
              >
                Use Live Location
              </button>
              <button
                type="button"
                onClick={() => {
                  setManualLocMsgId((prev) => (prev === m.id ? null : m.id))
                  setManualLocText('')
                }}
                className={`rounded border px-2.5 py-1 text-[11px] font-medium transition ${
                  manualLocMsgId === m.id
                    ? 'border-[var(--ls-brand)] bg-[var(--ls-state-info-bg)] text-[var(--ls-brand)]'
                    : 'border-[var(--ls-divider)] bg-[var(--ls-surface)] text-[var(--ls-ink)] hover:border-[var(--ls-brand)] hover:text-[var(--ls-brand)]'
                }`}
              >
                Enter location manually
              </button>
            </div>
            {manualLocMsgId === m.id && (
              <form
                onSubmit={(e) => {
                  e.preventDefault()
                  const trimmed = manualLocText.trim()
                  if (!trimmed) return
                  setManualLocMsgId(null)
                  setManualLocText('')
                  if (onSubmitManualLocation) {
                    void onSubmitManualLocation(trimmed)
                  } else {
                    void onSendMessage(`The issue is located at: ${trimmed}`)
                  }
                }}
                className="flex flex-wrap items-center gap-1.5 rounded-xl border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-2 shadow-2xs"
              >
                <input
                  type="text"
                  autoFocus
                  value={manualLocText}
                  onChange={(e) => setManualLocText(e.target.value)}
                  placeholder="Exact street, ward, landmark, taluka..."
                  aria-label="Enter issue location manually"
                  className="ls-no-inner-outline min-w-[180px] flex-1 bg-transparent px-2 py-1 text-xs text-[var(--ls-ink)] placeholder:text-[var(--ls-muted)] focus:outline-none"
                />
                <button
                  type="submit"
                  disabled={!manualLocText.trim() || loading}
                  className="rounded-lg bg-[var(--ls-brand)] px-3 py-1 text-[11px] font-semibold text-[var(--ls-on-brand)] hover:bg-[var(--ls-brand-hover)] disabled:opacity-45"
                >
                  Use Location
                </button>
                <button
                  type="button"
                  onClick={() => {
                    setManualLocMsgId(null)
                    setManualLocText('')
                  }}
                  className="rounded-lg px-2 py-1 text-[11px] text-[var(--ls-muted)] hover:text-[var(--ls-ink)]"
                >
                  Cancel
                </button>
              </form>
            )}
          </div>
        )}

        {!m.draftPromptKind &&
          !m.draftActiveQa &&
          m.grievanceDraft?.ready_to_prefill &&
          variant === 'inline' ? (
          <div className="ml-8 w-full max-w-[440px] rounded-xl border border-[var(--ls-border)] bg-[var(--ls-surface)] p-4 shadow-xs">
            <p className="text-xs font-medium text-[var(--ls-muted)]">Grievance draft</p>
            <p className="mt-1 text-base font-semibold text-[var(--ls-ink)]">
              {m.grievanceDraft.title}
            </p>
            {(m.grievanceDraft.category_name || m.grievanceDraft.category_hint) && (
              <div className="mt-3 border-t border-[var(--ls-border)] pt-2.5">
                <p className="text-[11px] font-medium text-[var(--ls-muted)]">Category</p>
                <p className="text-xs font-medium text-[var(--ls-ink)]">
                  {m.grievanceDraft.category_name || m.grievanceDraft.category_hint}
                </p>
              </div>
            )}
            {(m.grievanceDraft.taluka_name || m.grievanceDraft.locality) && (
              <div className="mt-2.5 border-t border-[var(--ls-border)] pt-2.5">
                <p className="text-[11px] font-medium text-[var(--ls-muted)]">Incident location</p>
                <p className="text-xs font-medium text-[var(--ls-ink)]">
                  {[m.grievanceDraft.locality, m.grievanceDraft.taluka_name]
                    .filter(Boolean)
                    .join(', ')}
                </p>
              </div>
            )}
            <div className="mt-3.5">
              <button
                type="button"
                onClick={() => {
                  if (m.grievanceDraft && onOpenPrefilledDraft) {
                    void onOpenPrefilledDraft(m.grievanceDraft)
                    return
                  }
                  onTriggerDraftWorkflow(m.grievanceDraft)
                }}
                className="inline-flex items-center gap-1.5 rounded-lg bg-[var(--ls-brand)] px-3.5 py-2 text-xs font-semibold text-[var(--ls-on-brand)] hover:bg-[var(--ls-brand-hover)]"
              >
                <span aria-hidden="true">→</span>
                <span>Review grievance</span>
              </button>
            </div>
          </div>
        ) : (
          !m.draftPromptKind &&
          !m.draftActiveQa &&
          (Boolean(m.grievanceDraft) ||
            m.canDraftGrievance ||
            m.intent === 'support.submission_guidance' ||
            (m.intent === 'support.general_help' &&
              m.suggestedActions?.some((a) => a.topic_id === 'submit_grievance'))) && (
            <button
              type="button"
              onClick={() => {
                if (m.grievanceDraft && onOpenPrefilledDraft && m.grievanceDraft.ready_to_prefill) {
                  void onOpenPrefilledDraft(m.grievanceDraft)
                  return
                }
                onTriggerDraftWorkflow(m.grievanceDraft)
              }}
              className="rounded border border-[var(--ls-brand)] bg-[var(--ls-surface-subtle)] px-2.5 py-1 text-[11px] font-semibold text-[var(--ls-ink)] hover:bg-[var(--ls-hover)]"
            >
              Draft the grievance for me
            </button>
          )
        )}

        {m.draftPromptKind === 'taluka' && draftFlow.step === 'asking_taluka' && (
          draftFlow.jurisdictions.length > 0 ? (
            <div className="flex flex-wrap gap-1">
              {draftFlow.jurisdictions.slice(0, 12).map((j) => (
                <button
                  key={j.id || j.name}
                  type="button"
                  onClick={() => onSelectTaluka(j.name)}
                  className="rounded border border-[var(--ls-heading)]/30 bg-[var(--ls-surface)] px-2 py-0.5 text-[11px] font-medium text-[var(--ls-heading)] hover:bg-[var(--ls-state-warning-bg)]"
                >
                  {j.name}
                </button>
              ))}
            </div>
          ) : (
            <p className="text-[11px] text-[var(--ls-muted)]">
              Type your district and taluka/city in the box below to continue.
            </p>
          )
        )}

        {m.draftPromptKind === 'address' && draftFlow.step === 'asking_address' && (
          <button
            type="button"
            onClick={() => void onRetryLocationForAddress()}
            className="rounded border border-[var(--ls-state-success-border)] bg-[var(--ls-state-success-bg)] px-2.5 py-1 text-[11px] font-semibold text-[var(--ls-state-success-fg)] hover:opacity-90"
          >
            Use Current Location
          </button>
        )}

        {m.draftPromptKind === 'photo_choice' && draftFlow.step === 'asking_photo_choice' && (
          <div className="flex flex-wrap gap-1.5">
            <button
              type="button"
              onClick={() => void onPhotoChoice(true)}
              className="rounded border border-[var(--ls-state-success-border)] bg-[var(--ls-green-700)] px-2.5 py-1 text-[11px] font-semibold text-white hover:opacity-90"
            >
              Yes, upload photo
            </button>
            <button
              type="button"
              onClick={() => void onPhotoChoice(false)}
              className="rounded border border-[var(--ls-heading)]/30 bg-[var(--ls-surface)] px-2.5 py-1 text-[11px] font-medium text-[var(--ls-heading)] hover:bg-stone-100"
            >
              No, continue without file
            </button>
          </div>
        )}

        {m.draftPromptKind === 'upload_photo' && draftFlow.step === 'uploading_photo' && (
          <div className="w-full max-w-[92%] space-y-2 rounded-lg border border-[var(--ls-state-success-border)]/35 bg-[var(--ls-state-success-bg)] p-2.5">
            <input
              ref={draftFileInputRef}
              type="file"
              accept={EVIDENCE_INPUT_ACCEPT}
              multiple
              aria-label="Upload grievance evidence photo"
              onChange={onDraftPhotoSelected}
              className="hidden"
            />
            <div className="flex flex-wrap items-center gap-2">
              <button
                type="button"
                onClick={() => draftFileInputRef.current?.click()}
                className="rounded border border-[var(--ls-heading)] bg-[var(--ls-surface)] px-2.5 py-1 text-[11px] font-semibold text-[var(--ls-heading)] hover:bg-[var(--ls-state-warning-bg)]"
              >
                Choose Photo(s)
              </button>
              <button
                type="button"
                onClick={() => {
                  if (onOpenInlineReview) {
                    onOpenInlineReview(draftFlow)
                  } else {
                    void onFinalizeAndFillRaiseGrievance(draftFlow)
                  }
                }}
                className="rounded bg-[var(--ls-green-700)] px-3 py-1 text-[11px] font-semibold text-white hover:opacity-90"
              >
                {draftFlow.stagedFiles.length > 0
                  ? `Continue to Review (${draftFlow.stagedFiles.length})`
                  : 'Continue to Review'}
              </button>
            </div>
            {draftFlow.photoError && <p className="text-[11px] text-[var(--ls-state-danger-fg)]">{draftFlow.photoError}</p>}
            {draftFlow.stagedFiles.length > 0 && (
              <ul className="space-y-1">
                {draftFlow.stagedFiles.map((f, idx) => (
                  <li
                    key={`${f.name}-${idx}`}
                    className="flex items-center justify-between gap-2 rounded bg-[var(--ls-surface)] px-2 py-1 text-[11px]"
                  >
                    <span className="truncate">{f.name}</span>
                    <button
                      type="button"
                      onClick={() =>
                        setDraftFlow((prev) => ({
                          ...prev,
                          stagedFiles: prev.stagedFiles.filter((_, i) => i !== idx),
                        }))
                      }
                      className="text-[var(--ls-state-danger-fg)] hover:underline"
                    >
                      Remove
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </div>
        )}

        {m.draftPromptKind === 'review_draft' && draftFlow.step === 'reviewing_draft' && (
          <DraftReviewSubmitCard
            flow={draftFlow}
            onUpdateFlow={setDraftFlow}
            onEditInForm={(nextFlow) => void onFinalizeAndFillRaiseGrievance(nextFlow)}
          />
        )}

        {m.role === 'assistant' &&
          m.id === messages[messages.length - 1]?.id &&
          !loading &&
          inferQuickReplyOptions(m.content, messages, locationAlreadyProvided).length > 0 && (
            <div
              className="flex flex-wrap gap-1.5"
              role="group"
              aria-label="Suggested quick replies"
            >
              {inferQuickReplyOptions(m.content, messages, locationAlreadyProvided).map((opt) => (
                <button
                  key={opt}
                  type="button"
                  onClick={() => {
                    if (opt === 'Other') {
                      const box = document.querySelector<HTMLTextAreaElement | HTMLInputElement>(
                        'textarea[placeholder*="Sahayak"], input[placeholder*="Sahayak"]',
                      )
                      box?.focus()
                      return
                    }
                    void onSendMessage(opt)
                  }}
                  className="rounded-full border border-[var(--ls-brand)]/35 bg-[var(--ls-surface)] px-3 py-1 text-[11px] font-medium text-[var(--ls-ink)] transition hover:border-[var(--ls-brand)] hover:bg-[var(--ls-hover)]"
                >
                  {opt}
                </button>
              ))}
            </div>
          )}

        {m.intent === 'offline_saved' && (
          <div className="flex flex-wrap items-center gap-2 pt-1">
            <button
              type="button"
              onClick={() => requestCitizenPortalNewGrievance()}
              className="rounded-md bg-[var(--ls-brand)] px-3 py-1.5 text-[11px] font-medium text-[var(--ls-on-brand)] transition-colors hover:bg-[var(--ls-brand-hover)]"
            >
              Open manual form
            </button>
            {m.errorRetryText && (
              <button
                type="button"
                onClick={() => void onSendMessage(m.errorRetryText, undefined, { isRetry: true })}
                className="rounded-md border border-[var(--ls-divider)] bg-[var(--ls-surface)] px-3 py-1.5 text-[11px] font-medium text-[var(--ls-ink)] transition-colors hover:bg-[var(--ls-hover)]"
              >
                Retry
              </button>
            )}
          </div>
        )}

        {m.intent !== 'offline_saved' && m.errorRetryText && (
          <button
            type="button"
            onClick={() => void onSendMessage(m.errorRetryText, undefined, { isRetry: true })}
            className="text-[11px] font-medium text-[var(--ls-state-success-fg)] underline"
          >
            Retry
          </button>
        )}
      </div>
    ))}

    {loading && <p className="text-[11px] italic text-[var(--ls-muted)]">Processing your request...</p>}

    <audio
      ref={audioPlayerRef}
      controls
      autoPlay={autoSpeakEnabled !== false}
      playsInline
      src={audioUrl ?? undefined}
      onLoadedMetadata={onAudioLoadedMetadata}
      onTimeUpdate={onAudioTimeUpdate}
      onEnded={onAudioEnded}
      onError={onAudioError}
      className={audioUrl ? 'h-8 w-full' : 'hidden'}
    >
      <track kind="captions" />
    </audio>

    {(() => {
      const statusText = describeVoiceStatusText({
        voiceStatus,
        assistantSpeaking,
        autoplayBlocked,
      })
      const showVoiceToggle =
        typeof autoSpeakEnabled === 'boolean' &&
        Boolean(onToggleAutoSpeak) &&
        (Boolean(audioUrl) || voiceStatus !== 'idle' || assistantSpeaking || autoplayBlocked)
      if (!statusText && !autoplayBlocked && !assistantSpeaking && !showVoiceToggle) return null
      return (
        <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-[var(--ls-divider)] bg-[var(--ls-hover)] px-2.5 py-1.5">
          <p className={`text-[11px] font-medium ${autoplayBlocked ? 'text-[var(--ls-state-warning-fg)]' : 'text-[var(--ls-ink-secondary)]'}`}>
            {statusText ??
              (autoSpeakEnabled
                ? 'Agent voice on — replies speak automatically.'
                : 'Agent voice paused — select Play to hear replies.')}
          </p>
          <div className="flex items-center gap-1.5">
            {showVoiceToggle && (
              <button
                type="button"
                aria-pressed={autoSpeakEnabled}
                onClick={onToggleAutoSpeak}
                className={`inline-flex items-center gap-1 rounded-md px-2.5 py-1 text-[11px] font-semibold transition ${
                  autoSpeakEnabled
                    ? 'border border-[var(--ls-divider)] bg-[var(--ls-surface)] text-[var(--ls-ink)] hover:border-[var(--ls-brand)]'
                    : 'bg-[var(--ls-brand)] text-[var(--ls-on-brand)] hover:bg-[var(--ls-brand-hover)]'
                }`}
                title={
                  autoSpeakEnabled
                    ? 'Pause agent speech (stays paused for next prompts)'
                    : 'Play agent speech (auto-speaks replies)'
                }
              >
                <span aria-hidden="true">{autoSpeakEnabled ? '⏸' : '▶'}</span>
                <span>{autoSpeakEnabled ? 'Pause' : 'Play'}</span>
              </button>
            )}
            {autoplayBlocked && onEnableAudioPlayback && (
              <button
                type="button"
                onClick={onEnableAudioPlayback}
                className="rounded-md bg-[var(--ls-brand)] px-2.5 py-1 text-[11px] font-semibold text-[var(--ls-on-brand)] transition hover:bg-[var(--ls-brand-hover)]"
              >
                Enable voice playback
              </button>
            )}
            {assistantSpeaking && onInterruptSpeech && (
              <button
                type="button"
                onClick={onInterruptSpeech}
                className="rounded-md border border-[var(--ls-divider)] bg-[var(--ls-surface)] px-2.5 py-1 text-[11px] font-medium text-[var(--ls-ink)] transition hover:border-[var(--ls-brand)]"
              >
                Stop speaking
              </button>
            )}
          </div>
        </div>
      )
    })()}
  </div>
  )
}
