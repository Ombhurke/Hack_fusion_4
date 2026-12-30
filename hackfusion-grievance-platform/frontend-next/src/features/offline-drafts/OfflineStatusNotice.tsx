'use client'
import React, { useEffect } from 'react'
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

const WifiOffIcon: React.FC = () => (
  <svg
    width="16"
    height="16"
    viewBox="0 0 24 24"
    fill="none"
    stroke="currentColor"
    strokeWidth="1.5"
    strokeLinecap="round"
    strokeLinejoin="round"
    aria-hidden="true"
  >
    <line x1="2" y1="2" x2="22" y2="22" />
    <path d="M8.5 16.5a5 5 0 0 1 7 0" />
    <path d="M5 12.859a10 10 0 0 1 5.17-2.69" />
    <path d="M19 12.859a10 10 0 0 0-2.007-1.523" />
    <path d="M2 8.82a15 15 0 0 1 4.177-2.643" />
    <path d="M22 8.82a15 15 0 0 0-11.288-3.764" />
    <circle cx="12" cy="20" r="1" fill="currentColor" />
  </svg>
)

const CloseIcon: React.FC = () => (
  <svg
    width="16"
    height="16"
    viewBox="0 0 24 24"
    fill="none"
    stroke="currentColor"
    strokeWidth="1.5"
    strokeLinecap="round"
    strokeLinejoin="round"
    aria-hidden="true"
  >
    <line x1="18" y1="6" x2="6" y2="18" />
    <line x1="6" y1="6" x2="18" y2="18" />
  </svg>
)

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
          className="mb-4 flex flex-wrap items-center justify-between gap-3 rounded-lg border border-amber-300 bg-amber-50 px-4 py-2.5 text-xs text-amber-950"
        >
          <div className="flex min-w-0 items-center gap-2">
            <span className="h-2 w-2 shrink-0 rounded-full bg-amber-600" aria-hidden="true" />
            <span className="font-medium">Offline</span>
            <span className="text-amber-900">
              {hasQueuedDraft
                ? 'One draft is queued to send once connection returns.'
                : hasIncompleteDraft
                  ? 'Your incomplete draft is saved on this device.'
                  : 'You are still signed in. Only manual drafts save locally until network returns.'}
            </span>
          </div>
          <div className="flex shrink-0 items-center gap-2">
            {showManualFormAction && onOpenManualForm ? (
              <button
                type="button"
                onClick={onOpenManualForm}
                className="rounded-md border border-amber-400 bg-white px-3 py-1.5 text-xs font-medium text-amber-950 transition-colors hover:bg-amber-100"
              >
                Open manual form
              </button>
            ) : null}
            <button
              type="button"
              onClick={onCheckConnection}
              disabled={status === 'checking'}
              className="rounded-md border border-amber-300 bg-white px-3 py-1.5 text-xs font-medium text-amber-950 transition-colors hover:bg-amber-100 disabled:opacity-60"
            >
              {status === 'checking' ? 'Checking...' : 'Check connection'}
            </button>
          </div>
        </div>
      ) : null}

      {isOnline && syncNotice ? (
        <div
          role={syncNotice.kind === 'error' || syncNotice.kind === 'auth_required' ? 'alert' : 'status'}
          aria-live="polite"
          className={`mb-4 flex flex-wrap items-center justify-between gap-3 rounded-lg border px-4 py-2.5 text-xs ${
            syncNotice.kind === 'synced'
              ? 'border-emerald-200 bg-emerald-50 text-emerald-950'
              : syncNotice.kind === 'error' || syncNotice.kind === 'auth_required'
                ? 'border-red-200 bg-red-50 text-red-950'
                : 'border-[var(--ls-divider)] bg-white text-[var(--ls-ink)]'
          }`}
        >
          <div className="flex min-w-0 items-center gap-2">
            <span
              className={`h-2 w-2 shrink-0 rounded-full ${
                syncNotice.kind === 'synced'
                  ? 'bg-emerald-600'
                  : syncNotice.kind === 'error' || syncNotice.kind === 'auth_required'
                    ? 'bg-red-600'
                    : 'bg-[#24586D]'
              }`}
              aria-hidden="true"
            />
            <span className="truncate">{syncNotice.message}</span>
            {syncNotice.trackingRef ? (
              <span className="font-mono text-[11px] font-medium tabular-nums">
                {syncNotice.trackingRef}
              </span>
            ) : null}
          </div>
          <div className="flex shrink-0 items-center gap-2">
            {onOpenDraft && (syncNotice.kind === 'error' || syncNotice.kind === 'auth_required') ? (
              <button
                type="button"
                onClick={onOpenDraft}
                className="rounded-md border border-current/25 bg-white px-3 py-1 text-xs font-medium transition-colors hover:bg-black/5"
              >
                Review draft
              </button>
            ) : null}
            {onDismissSyncNotice ? (
              <button
                type="button"
                onClick={onDismissSyncNotice}
                aria-label="Dismiss notification"
                className="rounded-md p-1 text-current/70 transition-colors hover:bg-black/5 hover:text-current"
              >
                <CloseIcon />
              </button>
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
          className="fixed bottom-4 left-4 right-4 z-50 mx-auto max-w-md rounded-xl border border-amber-300 bg-white p-5 shadow-lg sm:left-auto sm:right-6 sm:bottom-6 sm:mx-0"
        >
          <div className="flex items-start justify-between gap-3">
            <div className="flex min-w-0 items-start gap-3">
              <div className="mt-0.5 flex h-8 w-8 shrink-0 items-center justify-center rounded-lg border border-amber-200 bg-amber-50 text-amber-900">
                <WifiOffIcon />
              </div>
              <div className="min-w-0 space-y-1">
                <h2
                  id="loksuno-offline-dialog-title"
                  className="text-sm font-medium text-[var(--ls-ink)]"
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
            <button
              type="button"
              onClick={onDismissPopup}
              aria-label="Close offline notice"
              className="rounded-md p-1 text-[var(--ls-muted)] transition-colors hover:bg-[var(--ls-hover)] hover:text-[var(--ls-ink)]"
            >
              <CloseIcon />
            </button>
          </div>

          <div className="mt-4 flex flex-wrap items-center justify-end gap-2">
            <button
              type="button"
              onClick={onCheckConnection}
              disabled={status === 'checking'}
              className="min-h-9 rounded-lg border border-[var(--ls-divider)] bg-white px-3 py-1.5 text-xs font-medium text-[var(--ls-ink)] transition-colors hover:bg-[var(--ls-hover)] disabled:opacity-60"
            >
              {status === 'checking' ? 'Checking...' : 'Check again'}
            </button>
            {showManualFormAction && onOpenManualForm ? (
              <button
                type="button"
                onClick={() => {
                  onDismissPopup()
                  onOpenManualForm()
                }}
                className="min-h-9 rounded-lg bg-[#24586D] px-3.5 py-1.5 text-xs font-medium text-white transition-colors hover:bg-[#1E4B5D]"
              >
                Open manual form
              </button>
            ) : (
              <button
                type="button"
                onClick={onDismissPopup}
                className="min-h-9 rounded-lg bg-[#24586D] px-3.5 py-1.5 text-xs font-medium text-white transition-colors hover:bg-[#1E4B5D]"
              >
                Continue offline
              </button>
            )}
          </div>
        </div>
      ) : null}
    </>
  )
}
