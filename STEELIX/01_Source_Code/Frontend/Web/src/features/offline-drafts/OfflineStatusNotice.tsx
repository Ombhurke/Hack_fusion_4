import React, { useEffect } from 'react'
import { CircleAlert, CircleCheck, RefreshCw, WifiOff, X } from 'lucide-react'
import { DEFAULT_ICON_STROKE } from '../../components/icons/iconSizes'
import { Button, IconButton } from '../../components/ui'
import type { ConnectivityStatus } from './offlineConnectivity'

export interface OfflineStatusNoticeProps {
  status: ConnectivityStatus
  isOnline: boolean
  popupDismissed: boolean
  showManualFormAction?: boolean
  hasIncompleteDraft?: boolean
  hasQueuedDraft?: boolean
  syncNotice?: {
    kind: 'syncing' | 'synced' | 'error' | 'auth_required'
    message: string
    trackingRef?: string
  } | null
  onDismissPopup: () => void
  onCheckConnection: () => void
  onOpenManualForm?: () => void
  onOpenDraft?: () => void
  onDismissSyncNotice?: () => void
}

export const OfflineStatusNotice: React.FC<OfflineStatusNoticeProps> = ({
  status,
  isOnline,
  popupDismissed,
  showManualFormAction = false,
  hasIncompleteDraft = false,
  hasQueuedDraft = false,
  syncNotice = null,
  onDismissPopup,
  onCheckConnection,
  onOpenManualForm,
  onOpenDraft,
  onDismissSyncNotice,
}) => {
  const showPopup = !isOnline && !popupDismissed

  useEffect(() => {
    if (!showPopup) return
    const handleKey = (ev: KeyboardEvent) => {
      if (ev.key === 'Escape') {
        onDismissPopup()
      }
    }
    window.addEventListener('keydown', handleKey)
    return () => window.removeEventListener('keydown', handleKey)
  }, [onDismissPopup, showPopup])

  return (
    <>
      {!isOnline ? (
        <div
          role="status"
          aria-live="polite"
          className="mb-4 flex flex-wrap items-center justify-between gap-3 rounded-[var(--ls-radius-card)] border border-[var(--ls-state-warning-border)] bg-[var(--ls-state-warning-bg)] px-4 py-2.5 text-xs text-[var(--ls-state-warning-fg)]"
        >
          <div className="flex min-w-0 items-center gap-2">
            <WifiOff size={14} strokeWidth={DEFAULT_ICON_STROKE} aria-hidden="true" className="shrink-0" />
            <span className="font-medium">Offline</span>
            <span className="opacity-90">
              {hasQueuedDraft
                ? 'One draft is queued to send once connection returns.'
                : hasIncompleteDraft
                  ? 'Your incomplete draft is saved on this device.'
                  : 'You are still signed in. Only manual drafts save locally until network returns.'}
            </span>
          </div>
          <div className="flex shrink-0 items-center gap-2">
            {showManualFormAction && onOpenManualForm ? (
              <Button size="sm" variant="secondary" onClick={onOpenManualForm}>
                Open manual form
              </Button>
            ) : null}
            <Button
              size="sm"
              variant="secondary"
              loading={status === 'checking'}
              loadingText="Checking…"
              leadingIcon={<RefreshCw size={13} strokeWidth={DEFAULT_ICON_STROKE} />}
              onClick={onCheckConnection}
            >
              Check connection
            </Button>
          </div>
        </div>
      ) : null}

      {isOnline && syncNotice ? (
        <div
          role={syncNotice.kind === 'error' || syncNotice.kind === 'auth_required' ? 'alert' : 'status'}
          aria-live="polite"
          className={`mb-4 flex flex-wrap items-center justify-between gap-3 rounded-[var(--ls-radius-card)] border px-4 py-2.5 text-xs ${
            syncNotice.kind === 'synced'
              ? 'border-[var(--ls-state-success-border)] bg-[var(--ls-state-success-bg)] text-[var(--ls-state-success-fg)]'
              : syncNotice.kind === 'error' || syncNotice.kind === 'auth_required'
                ? 'border-[var(--ls-state-danger-border)] bg-[var(--ls-state-danger-bg)] text-[var(--ls-state-danger-fg)]'
                : 'border-[var(--ls-border)] bg-[var(--ls-surface)] text-[var(--ls-ink)]'
          }`}
        >
          <div className="flex min-w-0 items-center gap-2">
            {syncNotice.kind === 'synced' ? (
              <CircleCheck size={14} strokeWidth={DEFAULT_ICON_STROKE} aria-hidden="true" className="shrink-0" />
            ) : syncNotice.kind === 'error' || syncNotice.kind === 'auth_required' ? (
              <CircleAlert size={14} strokeWidth={DEFAULT_ICON_STROKE} aria-hidden="true" className="shrink-0" />
            ) : (
              <RefreshCw size={14} strokeWidth={DEFAULT_ICON_STROKE} aria-hidden="true" className="shrink-0 motion-safe:animate-spin" />
            )}
            <span className="truncate">{syncNotice.message}</span>
            {syncNotice.trackingRef ? (
              <span className="ls-mono font-medium">
                {syncNotice.trackingRef}
              </span>
            ) : null}
          </div>
          <div className="flex shrink-0 items-center gap-2">
            {onOpenDraft && (syncNotice.kind === 'error' || syncNotice.kind === 'auth_required') ? (
              <Button size="sm" variant="secondary" onClick={onOpenDraft}>
                Review draft
              </Button>
            ) : null}
            {onDismissSyncNotice ? (
              <IconButton
                label="Dismiss notification"
                size="sm"
                icon={<X size={14} strokeWidth={DEFAULT_ICON_STROKE} />}
                onClick={onDismissSyncNotice}
              />
            ) : null}
          </div>
        </div>
      ) : null}

      {showPopup ? (
        <div
          role="dialog"
          aria-modal="false"
          aria-labelledby="loksuno-offline-dialog-title"
          aria-describedby="loksuno-offline-dialog-desc"
          style={{ boxShadow: 'var(--ls-shadow-floating)' }}
          className="ls-overlay-enter fixed bottom-4 left-4 right-4 z-50 mx-auto max-w-md rounded-[var(--ls-radius-dialog)] border border-[var(--ls-state-warning-border)] bg-[var(--ls-surface-elevated)] p-5 text-[var(--ls-ink)] sm:left-auto sm:right-6 sm:bottom-6 sm:mx-0"
        >
          <div className="flex items-start justify-between gap-3">
            <div className="flex min-w-0 items-start gap-3">
              <div className="mt-0.5 flex h-8 w-8 shrink-0 items-center justify-center rounded-[var(--ls-radius-button)] border border-[var(--ls-state-warning-border)] bg-[var(--ls-state-warning-bg)] text-[var(--ls-state-warning-fg)]">
                <WifiOff size={16} strokeWidth={DEFAULT_ICON_STROKE} aria-hidden="true" />
              </div>
              <div className="min-w-0 space-y-1">
                <h2
                  id="loksuno-offline-dialog-title"
                  className="text-sm font-medium text-[var(--ls-heading)]"
                >
                  No network connection
                </h2>
                <p
                  id="loksuno-offline-dialog-desc"
                  className="text-xs leading-relaxed text-[var(--ls-muted)]"
                >
                  You will stay signed in on this device. Assistant replies and live submission are
                  paused until connection returns. Any steps you enter in chat or the form are saved
                  locally as an incomplete draft.
                </p>
              </div>
            </div>
            <IconButton
              label="Close offline notice"
              size="sm"
              icon={<X size={15} strokeWidth={DEFAULT_ICON_STROKE} />}
              onClick={onDismissPopup}
            />
          </div>

          <div className="mt-4 flex flex-wrap items-center justify-end gap-2">
            <Button
              size="sm"
              variant="secondary"
              loading={status === 'checking'}
              loadingText="Checking…"
              leadingIcon={<RefreshCw size={13} strokeWidth={DEFAULT_ICON_STROKE} />}
              onClick={onCheckConnection}
            >
              Check again
            </Button>
            {showManualFormAction && onOpenManualForm ? (
              <Button
                size="sm"
                variant="primary"
                onClick={() => {
                  onDismissPopup()
                  onOpenManualForm()
                }}
              >
                Open manual form
              </Button>
            ) : (
              <Button size="sm" variant="primary" onClick={onDismissPopup}>
                Continue offline
              </Button>
            )}
          </div>
        </div>
      ) : null}
    </>
  )
}
