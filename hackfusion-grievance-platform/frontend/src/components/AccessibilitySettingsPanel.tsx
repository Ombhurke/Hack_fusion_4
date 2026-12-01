import React, { useId, useState } from 'react'
import { useAccessibility } from '../accessibility/accessibilityContextState'
import type {
  ReducedMotionPreference,
  TextSizeOption,
} from '../accessibility/accessibilityTypes'
import { useLocale } from '../i18n/localeContextState'

interface AccessibilitySettingsPanelProps {
  idPrefix?: string
}

const TEXT_SIZES: readonly TextSizeOption[] = ['small', 'normal', 'large']
const MOTION_MODES: readonly ReducedMotionPreference[] = ['system', 'reduce', 'allow']

export const AccessibilitySettingsPanel: React.FC<AccessibilitySettingsPanelProps> = ({
  idPrefix = 'a11y',
}) => {
  const uid = useId()
  const prefix = `${idPrefix}-${uid}`
  const { t } = useLocale()
  const {
    preferences,
    systemReducedMotion,
    setTextSize,
    setHighContrast,
    setReducedMotion,
    resetPreferences,
  } = useAccessibility()

  const [announcement, setAnnouncement] = useState('')
  const contrastDescId = `${prefix}-contrast-desc`
  const motionSystemStatusId = `${prefix}-motion-system-status`

  const handleTextSizeChange = (size: TextSizeOption) => {
    setTextSize(size)
    setAnnouncement(
      t('accessibility.announcements.textSizeChanged', {
        size: t(`accessibility.textSizeOptions.${size}`),
      }),
    )
  }

  const handleHighContrastToggle = (checked: boolean) => {
    setHighContrast(checked)
    setAnnouncement(
      checked
        ? t('accessibility.announcements.highContrastOn')
        : t('accessibility.announcements.highContrastOff'),
    )
  }

  const handleReducedMotionChange = (mode: ReducedMotionPreference) => {
    setReducedMotion(mode)
    setAnnouncement(
      t('accessibility.announcements.reducedMotionChanged', {
        mode: t(`accessibility.reducedMotionOptions.${mode}`),
      }),
    )
  }

  const handleReset = () => {
    resetPreferences()
    setAnnouncement(t('accessibility.announcements.reset'))
  }

  return (
    <div className="space-y-5">
      <p role="status" aria-live="polite" className="sr-only">
        {announcement}
      </p>

      <fieldset className="space-y-2">
        <legend className="text-sm font-medium text-[var(--ls-ink)]">
          {t('accessibility.textSizeLegend')}
        </legend>
        <div className="flex flex-wrap gap-2">
          {TEXT_SIZES.map((size) => {
            const inputId = `${prefix}-text-size-${size}`
            const checked = preferences.textSize === size
            return (
              <label
                key={size}
                htmlFor={inputId}
                className={`inline-flex cursor-pointer items-center gap-2 rounded-md border px-3 py-1.5 text-sm font-medium transition-colors ${
                  checked
                    ? 'border-[var(--ls-brand-800)] bg-[var(--ls-brand-800)] text-white'
                    : 'border-[var(--ls-border)] bg-white text-[var(--ls-ink)] hover:bg-[var(--ls-surface-paper)]'
                }`}
              >
                <input
                  id={inputId}
                  type="radio"
                  name={`${prefix}-text-size`}
                  value={size}
                  checked={checked}
                  onChange={() => handleTextSizeChange(size)}
                  className="h-3.5 w-3.5 accent-[var(--ls-brand-800)]"
                />
                <span>{t(`accessibility.textSizeOptions.${size}`)}</span>
              </label>
            )
          })}
        </div>
      </fieldset>

      <div className="rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface-paper)] p-3.5">
        <div className="flex items-start gap-2.5">
          <input
            id={`${prefix}-high-contrast`}
            type="checkbox"
            checked={preferences.highContrast}
            aria-describedby={contrastDescId}
            onChange={(e) => handleHighContrastToggle(e.target.checked)}
            className="mt-0.5 h-4 w-4 shrink-0 accent-[var(--ls-brand-800)]"
          />
          <div>
            <label
              htmlFor={`${prefix}-high-contrast`}
              className="block cursor-pointer text-sm font-medium text-[var(--ls-ink)]"
            >
              {t('accessibility.highContrastLabel')}
            </label>
            <p id={contrastDescId} className="mt-0.5 text-xs text-[var(--ls-muted)]">
              {t('accessibility.highContrastHint')}
            </p>
          </div>
        </div>
      </div>

      <fieldset className="space-y-2" aria-describedby={motionSystemStatusId}>
        <legend className="text-sm font-medium text-[var(--ls-ink)]">
          {t('accessibility.reducedMotionLegend')}
        </legend>
        <p id={motionSystemStatusId} className="text-xs text-[var(--ls-muted)]">
          {systemReducedMotion
            ? t('accessibility.systemReducedStatusOn')
            : t('accessibility.systemReducedStatusOff')}
        </p>
        <div className="space-y-1.5">
          {MOTION_MODES.map((mode) => {
            const inputId = `${prefix}-motion-${mode}`
            const checked = preferences.reducedMotion === mode
            return (
              <label
                key={mode}
                htmlFor={inputId}
                className="flex cursor-pointer items-center gap-2.5 rounded-md border border-[var(--ls-border)] bg-white px-3 py-2 text-sm text-[var(--ls-ink)] hover:bg-[var(--ls-surface-paper)]"
              >
                <input
                  id={inputId}
                  type="radio"
                  name={`${prefix}-reduced-motion`}
                  value={mode}
                  checked={checked}
                  onChange={() => handleReducedMotionChange(mode)}
                  className="h-4 w-4 shrink-0 accent-[var(--ls-brand-800)]"
                />
                <span>{t(`accessibility.reducedMotionOptions.${mode}`)}</span>
              </label>
            )
          })}
        </div>
      </fieldset>

      <div>
        <button
          type="button"
          onClick={handleReset}
          className="rounded-md border border-[var(--ls-border)] bg-white px-3.5 py-1.5 text-xs font-medium text-[var(--ls-ink)] hover:bg-[var(--ls-surface-paper)]"
        >
          {t('accessibility.resetButton')}
        </button>
      </div>
    </div>
  )
}
