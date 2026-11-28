import React, { useCallback, useEffect, useId, useRef, useState } from 'react'
import { useLocale } from '../i18n/localeContextState'
import { AccessibilitySettingsPanel } from './AccessibilitySettingsPanel'

export const AccessibilityDialog: React.FC = () => {
  const { t } = useLocale()
  const [isOpen, setIsOpen] = useState(false)
  const triggerRef = useRef<HTMLButtonElement | null>(null)
  const dialogRef = useRef<HTMLDivElement | null>(null)
  const closeBtnRef = useRef<HTMLButtonElement | null>(null)

  const titleId = useId()
  const descId = useId()
  const dialogId = useId()

  const closeAndRestoreFocus = useCallback(() => {
    setIsOpen(false)
    window.setTimeout(() => {
      triggerRef.current?.focus()
    }, 0)
  }, [])

  useEffect(() => {
    if (!isOpen) return

    const focusTimer = window.setTimeout(() => {
      closeBtnRef.current?.focus()
    }, 0)

    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        event.preventDefault()
        closeAndRestoreFocus()
        return
      }

      if (event.key === 'Tab' && dialogRef.current) {
        const focusable = Array.from(
          dialogRef.current.querySelectorAll<HTMLElement>(
            'button:not([disabled]), [href], input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])',
          ),
        )
        if (focusable.length === 0) return
        const first = focusable[0]
        const last = focusable[focusable.length - 1]
        if (event.shiftKey && document.activeElement === first) {
          event.preventDefault()
          last.focus()
        } else if (!event.shiftKey && document.activeElement === last) {
          event.preventDefault()
          first.focus()
        }
      }
    }

    document.addEventListener('keydown', onKeyDown)
    return () => {
      window.clearTimeout(focusTimer)
      document.removeEventListener('keydown', onKeyDown)
    }
  }, [isOpen, closeAndRestoreFocus])

  return (
    <div className="relative inline-block">
      <button
        ref={triggerRef}
        type="button"
        aria-haspopup="dialog"
        aria-expanded={isOpen}
        aria-controls={dialogId}
        aria-label={t('accessibility.triggerAriaLabel')}
        onClick={() => setIsOpen((prev) => !prev)}
        className="whitespace-nowrap rounded-md border border-slate-200 bg-white px-2.5 py-1.5 text-xs font-medium text-slate-800 shadow-2xs transition-colors hover:border-slate-300 hover:bg-slate-50"
      >
        {t('accessibility.triggerLabel')}
      </button>

      {isOpen ? (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/40 p-4"
          onClick={(e) => {
            if (e.target === e.currentTarget) {
              closeAndRestoreFocus()
            }
          }}
        >
          <div
            ref={dialogRef}
            id={dialogId}
            role="dialog"
            aria-modal="true"
            aria-labelledby={titleId}
            aria-describedby={descId}
            className="max-h-[90vh] w-full max-w-md overflow-y-auto rounded-xl border border-slate-200 bg-white p-6 shadow-lg"
          >
            <div className="flex items-start justify-between gap-3 border-b border-slate-100 pb-3">
              <div>
                <h2 id={titleId} className="text-base font-semibold text-slate-900">
                  {t('accessibility.dialogTitle')}
                </h2>
                <p id={descId} className="mt-1 text-xs text-slate-600">
                  {t('accessibility.dialogDescription')}
                </p>
              </div>
              <button
                ref={closeBtnRef}
                type="button"
                onClick={closeAndRestoreFocus}
                className="rounded-md border border-slate-300 bg-white px-2.5 py-1 text-xs font-medium text-slate-800 hover:bg-slate-50"
              >
                {t('common.close')}
              </button>
            </div>

            <div className="mt-4">
              <AccessibilitySettingsPanel idPrefix="dialog-a11y" />
            </div>
          </div>
        </div>
      ) : null}
    </div>
  )
}
