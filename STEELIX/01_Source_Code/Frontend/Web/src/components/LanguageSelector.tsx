import React, { useId } from 'react'
import { ChevronDown, Globe } from 'lucide-react'
import { GOOGLE_INDIAN_LANGUAGES, NATIVE_LANGUAGES } from '../i18n/locales'
import { useLocale } from '../i18n/localeContextState'
import { DEFAULT_ICON_STROKE } from './icons/iconSizes'

interface LanguageSelectorProps {
  className?: string
  compact?: boolean
}

export const LanguageSelector: React.FC<LanguageSelectorProps> = ({
  className = '',
  compact = false,
}) => {
  const selectId = useId()
  const {
    language,
    isUpdatingPreference,
    selectLanguage,
    t,
  } = useLocale()

  return (
    <div className={`relative inline-flex items-center gap-1.5 ${className}`}>
      <label
        htmlFor={selectId}
        className={compact ? 'sr-only' : 'text-xs font-medium text-[var(--ls-muted)]'}
      >
        {t('languageSelector.label')}
      </label>
      <div className="relative inline-flex items-center">
        {compact ? (
          <Globe
            size={14}
            strokeWidth={DEFAULT_ICON_STROKE}
            aria-hidden="true"
            className="pointer-events-none absolute left-2.5 text-[var(--ls-ink-secondary)]"
          />
        ) : null}
        <select
          id={selectId}
          data-support-target="citizen.language_selector"
          aria-label={t('languageSelector.ariaLabel')}
          disabled={isUpdatingPreference}
          value={language}
          onChange={(e) => {
            void selectLanguage(e.target.value)
          }}
          className={`notranslate min-w-0 appearance-none rounded-[var(--ls-radius-button)] border border-[var(--ls-border)] bg-[var(--ls-surface)] text-xs font-medium text-[var(--ls-ink)] ls-transition-color hover:border-[var(--ls-border-strong)] hover:bg-[var(--ls-hover)] disabled:opacity-60 ${
            compact ? 'h-8 max-w-[7.25rem] pl-7 pr-6' : 'min-h-8 max-w-[11rem] pl-2.5 pr-7 py-1.5 sm:max-w-[13rem]'
          }`}
        >
          <optgroup label={t('languageSelector.primaryGroup')}>
            {NATIVE_LANGUAGES.map((lang) => (
              <option key={lang.code} value={lang.code}>
                {lang.nativeName}
              </option>
            ))}
          </optgroup>
          <optgroup label={t('languageSelector.otherIndianGroup')}>
            {GOOGLE_INDIAN_LANGUAGES.map((lang) => (
              <option key={lang.code} value={lang.code}>
                {lang.nativeName} ({lang.englishName})
              </option>
            ))}
          </optgroup>
        </select>
        <ChevronDown
          size={13}
          strokeWidth={DEFAULT_ICON_STROKE}
          aria-hidden="true"
          className="pointer-events-none absolute right-2 text-[var(--ls-muted)]"
        />
      </div>
    </div>
  )
}
