import React from 'react'
import { useLocale } from '../../i18n/localeContextState'
import type { OfflineGrievanceDraft } from './offlineDraftTypes'

interface OfflineDraftBannerProps {
  draft: OfflineGrievanceDraft
  variant: 'dashboard' | 'form'
  isOnline?: boolean
  onResume: () => void
  onDiscard: () => void
  onRetrySync?: () => void
}

export const OfflineDraftBanner: React.FC<OfflineDraftBannerProps> = ({
  draft,
  variant,
  isOnline = true,
  onResume,
  onDiscard,
  onRetrySync,
}) => {
  const { t, formatDateTime } = useLocale()
  const previewTitle = draft.title.trim() || t('offlineDraft.untitledDraft')
  const offlineState = draft.offlineState
  const isQueued = offlineState === 'queued_for_sync'
  const isSyncing = offlineState === 'syncing'
  const isFailed = offlineState === 'sync_failed'
  const isIncomplete = offlineState === 'incomplete_offline'
  const pendingChatCount = draft.pendingChatMessages?.length ?? 0
  const attachmentCount = draft.attachmentMetas?.length ?? 0

  const badgeLabel = isQueued
    ? 'Queued to send when online'
    : isSyncing
      ? 'Sending queued draft'
      : isFailed
        ? 'Sync failed · Saved locally'
        : isIncomplete
          ? 'Incomplete · Saved offline'
          : t('offlineDraft.localDraftBadge')

  const badgeClass = isQueued
    ? 'border-[var(--ls-state-info-border)] bg-[var(--ls-surface)] text-[var(--ls-state-info-fg)]'
    : isFailed
      ? 'border-[var(--ls-state-danger-border)] bg-[var(--ls-surface)] text-[var(--ls-state-danger-fg)]'
      : isSyncing
        ? 'border-[var(--ls-brand)]/40 bg-[var(--ls-surface)] text-[var(--ls-brand)]'
        : 'border-[var(--ls-state-warning-border)] bg-[var(--ls-surface)] text-[var(--ls-state-warning-fg)]'

  const surfaceClass = isQueued
    ? 'border-[var(--ls-state-info-border)] bg-[var(--ls-state-info-bg)]'
    : isFailed
      ? 'border-[var(--ls-state-danger-border)] bg-[var(--ls-state-danger-bg)]'
      : 'border-[var(--ls-state-warning-border)] bg-[var(--ls-state-warning-bg)]'

  const sourceLabel =
    draft.draftSource === 'chat'
      ? 'Captured from chat'
      : draft.draftSource === 'chat+form'
        ? 'Chat and form draft'
        : null

  return (
    <section
      aria-label={t('offlineDraft.bannerAriaLabel')}
      className={`rounded-lg border p-4 shadow-xs sm:p-5 ${surfaceClass}`}
    >
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0 space-y-1">
          <div className="flex flex-wrap items-center gap-2">
            <span
              className={`inline-flex items-center rounded-full border px-2.5 py-0.5 text-xs font-semibold ${badgeClass}`}
            >
              {badgeLabel}
            </span>
            {sourceLabel ? (
              <span className="text-xs font-medium text-[var(--ls-muted)]">{sourceLabel}</span>
            ) : null}
            <span className="ls-tabular text-xs text-[var(--ls-state-warning-fg)]">
              {t('offlineDraft.savedAt', { time: formatDateTime(draft.savedAt) })}
            </span>
          </div>

          <h2 className="text-sm font-semibold text-[var(--ls-ink)]">
            {isQueued
              ? 'Ready to send when connection is available'
              : isFailed
                ? 'Saved draft could not be submitted'
                : variant === 'dashboard'
                  ? t('offlineDraft.dashboardHeading')
                  : t('offlineDraft.formHeading')}
          </h2>

          <p translate="no" className="notranslate truncate text-sm font-medium text-[var(--ls-ink)]">
            {previewTitle}
          </p>

          {(pendingChatCount > 0 || attachmentCount > 0) ? (
            <p className="ls-tabular text-xs text-[var(--ls-muted)]">
              {[
                pendingChatCount > 0
                  ? `${pendingChatCount} unsent chat ${pendingChatCount === 1 ? 'note' : 'notes'}`
                  : null,
                attachmentCount > 0
                  ? `${attachmentCount} saved ${attachmentCount === 1 ? 'attachment' : 'attachments'}`
                  : null,
              ]
                .filter(Boolean)
                .join(' · ')}
            </p>
          ) : null}

          {draft.lastError ? (
            <p className="text-xs text-[var(--ls-state-danger-fg)]">{draft.lastError}</p>
          ) : null}

          <p className="text-xs text-[var(--ls-ink)]">
            {isQueued
              ? 'This draft stays on your device with a duplicate-protection key and sends automatically when you are back online.'
              : t('offlineDraft.localOnlyNotice')}
          </p>

          {draft.storageBackend === 'localstorage_fallback' ? (
            <p className="text-xs text-[var(--ls-state-warning-fg)]">
              Text saved with fallback browser storage. Reattach photos before submitting.
            </p>
          ) : null}
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {onRetrySync && isOnline && (isQueued || isFailed) && !isSyncing ? (
            <button
              type="button"
              onClick={onRetrySync}
              className="rounded-md bg-[var(--ls-brand)] px-3.5 py-2 text-xs font-medium text-[var(--ls-on-brand)] hover:bg-[var(--ls-brand-hover)]"
            >
              {isFailed ? 'Retry send' : 'Send now'}
            </button>
          ) : null}
          <button
            type="button"
            onClick={onResume}
            className="rounded-md bg-[var(--ls-brand)] px-3.5 py-2 text-xs font-medium text-[var(--ls-on-brand)] hover:bg-[var(--ls-brand-hover)]"
          >
            {t('offlineDraft.resumeButton')}
          </button>
          <button
            type="button"
            onClick={onDiscard}
            className="rounded-md border border-[var(--ls-border)] bg-[var(--ls-surface)] px-3.5 py-2 text-xs font-medium text-[var(--ls-ink)] hover:bg-[var(--ls-surface-paper)]"
          >
            {t('offlineDraft.discardButton')}
          </button>
        </div>
      </div>
    </section>
  )
}
