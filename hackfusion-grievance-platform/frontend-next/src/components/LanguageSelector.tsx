'use client'
import React, { useId } from 'react'
import { GOOGLE_INDIAN_LANGUAGES, NATIVE_LANGUAGES } from '../i18n/locales'
import { useLocale } from '../i18n/localeContextState'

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
      {compact ? (
        <svg
          viewBox="0 0 20 20"
          className="pointer-events-none absolute left-2.5 h-3.5 w-3.5 text-[var(--ls-brand)]"
          fill="none"
          stroke="currentColor"
          strokeWidth={1.7}
          aria-hidden="true"
        >
          <circle cx="10" cy="10" r="7" />
          <path d="M3 10h14M10 3a11 11 0 0 1 0 14M10 3a11 11 0 0 0 0 14" strokeLinecap="round" />
        </svg>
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
        className={`notranslate min-w-0 rounded-full border border-[var(--ls-divider)] bg-[var(--ls-surface)] text-xs font-medium text-[var(--ls-ink)] transition-colors hover:bg-[var(--ls-hover)] focus:border-[var(--ls-brand)] focus:outline-none focus:ring-2 focus:ring-[var(--ls-brand)]/20 disabled:opacity-60 ${
          compact ? 'h-8 max-w-[6.75rem] pl-7 pr-2' : 'max-w-[11rem] px-2.5 py-1.5 sm:max-w-[13rem]'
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
    </div>
  )
}
