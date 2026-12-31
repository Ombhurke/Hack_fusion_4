import React, { useId, useRef, useState } from 'react'
import { Trash2, TriangleAlert } from 'lucide-react'
import { cn } from '../../lib/cn'
import { CloseIcon } from '../Icons'
import { DEFAULT_ICON_STROKE } from '../icons/iconSizes'
import { Button, IconButton } from './Button'
import { FormField, Textarea } from './FormField'
import { useFocusTrap } from './useFocusTrap'

export type DialogSize = 'sm' | 'md' | 'lg'

export interface ModalDialogProps {
  open: boolean
  onClose: () => void
  title: string
  description?: string
  icon?: React.ReactNode
  closeLabel?: string
  size?: DialogSize
  dismissible?: boolean
  initialFocusRef?: React.RefObject<HTMLElement | null>
  footer?: React.ReactNode
  children: React.ReactNode
}

const SIZE_CLASSES: Record<DialogSize, string> = {
  sm: 'max-w-md',
  md: 'max-w-lg',
  lg: 'max-w-2xl',
}

export const ModalDialog: React.FC<ModalDialogProps> = ({
  open,
  onClose,
  title,
  description,
  icon,
  closeLabel = 'Close dialog',
  size = 'md',
  dismissible = true,
  initialFocusRef,
  footer,
  children,
}) => {
  const dialogId = useId()
  const titleId = `${dialogId}-title`
  const descId = `${dialogId}-desc`
  const panelRef = useRef<HTMLDivElement | null>(null)

  useFocusTrap({
    open,
    containerRef: panelRef,
    onEscape: () => {
      if (dismissible) onClose()
    },
    initialFocusRef,
    returnFocusOnClose: true,
  })

  if (!open) return null

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/50 p-4"
      onMouseDown={(event) => {
        if (dismissible && event.target === event.currentTarget) {
          onClose()
        }
      }}
    >
      <div
        ref={panelRef}
        id={dialogId}
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        aria-describedby={description ? descId : undefined}
        tabIndex={-1}
        style={{ boxShadow: 'var(--ls-shadow-dialog)' }}
        className={cn(
          'ls-overlay-enter flex max-h-[90dvh] w-full flex-col overflow-hidden rounded-[var(--ls-radius-dialog)] border border-[var(--ls-border)] bg-[var(--ls-surface-elevated)] text-[var(--ls-ink)] focus:outline-none',
          SIZE_CLASSES[size],
        )}
      >
        <div className="flex items-start justify-between gap-3 border-b border-[var(--ls-divider)] px-5 py-4">
          <div className="flex min-w-0 items-start gap-3">
            {icon && (
              <span
                aria-hidden="true"
                className="mt-0.5 inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-[var(--ls-radius-button)] border border-[var(--ls-border)] bg-[var(--ls-surface-subtle)] text-[var(--ls-ink)]"
              >
                {icon}
              </span>
            )}
            <div className="min-w-0">
              <h2 id={titleId} className="text-base font-semibold leading-snug text-[var(--ls-heading)]">
                {title}
              </h2>
              {description && (
                <p id={descId} className="mt-1 text-xs leading-relaxed text-[var(--ls-muted)]">
                  {description}
                </p>
              )}
            </div>
          </div>
          {dismissible && (
            <IconButton
              label={closeLabel}
              icon={<CloseIcon className="h-4 w-4" />}
              size="sm"
              onClick={onClose}
            />
          )}
        </div>

        <div className="min-h-0 flex-1 overflow-y-auto overscroll-contain px-5 py-4">{children}</div>

        {footer && (
          <div className="flex flex-wrap items-center justify-end gap-2 border-t border-[var(--ls-divider)] bg-[var(--ls-surface-subtle)] px-5 py-3">
            {footer}
          </div>
        )}
      </div>
    </div>
  )
}

export interface ConfirmDialogProps {
  open: boolean
  onClose: () => void
  onConfirm: (rationale: string) => void | Promise<void>
  title: string
  description: string
  consequenceText?: string
  confirmLabel?: string
  cancelLabel?: string
  confirmVariant?: 'primary' | 'danger'
  loading?: boolean
  requireRationale?: boolean
  rationaleLabel?: string
  rationalePlaceholder?: string
  rationaleMinLength?: number
  rationaleErrorText?: string
}

export const ConfirmDialog: React.FC<ConfirmDialogProps> = ({
  open,
  onClose,
  onConfirm,
  title,
  description,
  consequenceText,
  confirmLabel = 'Confirm action',
  cancelLabel = 'Cancel',
  confirmVariant = 'primary',
  loading = false,
  requireRationale = false,
  rationaleLabel = 'Reason for action',
  rationalePlaceholder = 'Enter a concise explanation…',
  rationaleMinLength = 5,
  rationaleErrorText,
}) => {
  const [rationale, setRationale] = useState('')
  const [submittedError, setSubmittedError] = useState<string | null>(null)
  const trimmed = rationale.trim()
  const isRationaleValid = !requireRationale || trimmed.length >= rationaleMinLength

  const handleClose = () => {
    if (loading) return
    setSubmittedError(null)
    onClose()
  }

  const handleConfirm = async () => {
    if (loading) return
    if (requireRationale && trimmed.length < rationaleMinLength) {
      setSubmittedError(
        rationaleErrorText ?? `Please provide at least ${rationaleMinLength} characters.`,
      )
      return
    }
    setSubmittedError(null)
    await onConfirm(trimmed)
    setRationale('')
  }

  const headerIcon =
    confirmVariant === 'danger' ? (
      <Trash2 size={16} strokeWidth={DEFAULT_ICON_STROKE} className="text-[var(--ls-state-danger-fg)]" />
    ) : consequenceText ? (
      <TriangleAlert size={16} strokeWidth={DEFAULT_ICON_STROKE} className="text-[var(--ls-state-warning-fg)]" />
    ) : undefined

  return (
    <ModalDialog
      open={open}
      onClose={handleClose}
      title={title}
      description={description}
      icon={headerIcon}
      size="sm"
      dismissible={!loading}
      footer={
        <>
          <Button variant="secondary" onClick={handleClose} disabled={loading}>
            {cancelLabel}
          </Button>
          <Button
            variant={confirmVariant}
            loading={loading}
            disabled={!isRationaleValid}
            onClick={() => void handleConfirm()}
          >
            {confirmLabel}
          </Button>
        </>
      }
    >
      <div className="space-y-4">
        {consequenceText && (
          <div className="flex items-start gap-2.5 rounded-[var(--ls-radius-card)] border border-[var(--ls-state-warning-border)] bg-[var(--ls-state-warning-bg)] px-3.5 py-2.5 text-xs leading-relaxed text-[var(--ls-state-warning-fg)]">
            <TriangleAlert size={14} strokeWidth={DEFAULT_ICON_STROKE} aria-hidden="true" className="mt-0.5 shrink-0" />
            <span>{consequenceText}</span>
          </div>
        )}
        {requireRationale && (
          <FormField label={rationaleLabel} required error={submittedError}>
            {(controlProps) => (
              <Textarea
                {...controlProps}
                value={rationale}
                onChange={(e) => {
                  setRationale(e.target.value)
                  if (submittedError) setSubmittedError(null)
                }}
                placeholder={rationalePlaceholder}
                invalid={Boolean(submittedError)}
              />
            )}
          </FormField>
        )}
      </div>
    </ModalDialog>
  )
}
