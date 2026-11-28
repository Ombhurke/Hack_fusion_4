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
        <legend className="text-sm font-medium text-slate-900">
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
                    ? 'border-blue-700 bg-blue-700 text-white'
                    : 'border-slate-300 bg-white text-slate-800 hover:bg-slate-50'
                }`}
              >
                <input
                  id={inputId}
                  type="radio"
                  name={`${prefix}-text-size`}
                  value={size}
                  checked={checked}
                  onChange={() => handleTextSizeChange(size)}
                  className="h-3.5 w-3.5 accent-blue-700"
                />
                <span>{t(`accessibility.textSizeOptions.${size}`)}</span>
              </label>
            )
          })}
        </div>
      </fieldset>

      <div className="rounded-lg border border-slate-200 bg-slate-50 p-3.5">
        <div className="flex items-start gap-2.5">
          <input
            id={`${prefix}-high-contrast`}
            type="checkbox"
            checked={preferences.highContrast}
            aria-describedby={contrastDescId}
            onChange={(e) => handleHighContrastToggle(e.target.checked)}
            className="mt-0.5 h-4 w-4 shrink-0 accent-blue-700"
          />
          <div>
            <label
              htmlFor={`${prefix}-high-contrast`}
              className="block cursor-pointer text-sm font-medium text-slate-900"
            >
              {t('accessibility.highContrastLabel')}
            </label>
            <p id={contrastDescId} className="mt-0.5 text-xs text-slate-600">
              {t('accessibility.highContrastHint')}
            </p>
          </div>
        </div>
      </div>

      <fieldset className="space-y-2" aria-describedby={motionSystemStatusId}>
        <legend className="text-sm font-medium text-slate-900">
          {t('accessibility.reducedMotionLegend')}
        </legend>
        <p id={motionSystemStatusId} className="text-xs text-slate-600">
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
                className="flex cursor-pointer items-center gap-2.5 rounded-md border border-slate-200 bg-white px-3 py-2 text-sm text-slate-900 hover:bg-slate-50"
              >
                <input
                  id={inputId}
                  type="radio"
                  name={`${prefix}-reduced-motion`}
                  value={mode}
                  checked={checked}
                  onChange={() => handleReducedMotionChange(mode)}
                  className="h-4 w-4 shrink-0 accent-blue-700"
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
          className="rounded-md border border-slate-300 bg-white px-3.5 py-1.5 text-xs font-medium text-slate-800 hover:bg-slate-50"
        >
          {t('accessibility.resetButton')}
        </button>
      </div>
    </div>
  )
}
