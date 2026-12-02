import React, { useId, useRef, useState } from 'react'
import { AccessibilitySettingsPanel } from '../../components/AccessibilitySettingsPanel'
import { useLocale } from '../../i18n/localeContextState'
import { NATIVE_LANGUAGES } from '../../i18n/locales'
import { LokSunoApiError, updateMyProfile } from '../../services/loksunoApi'
import type { CitizenProfile, LanguageCode } from '../../types/citizen'
import { ConsentPreferencesPanel } from '../consent'

interface ProfileScreenProps {
  profile: CitizenProfile
  isFirstTimeSetup: boolean
  onSaved: (updated: CitizenProfile) => void
  onBack?: () => void
}

export const ProfileScreen: React.FC<ProfileScreenProps> = ({
  profile,
  isFirstTimeSetup,
  onSaved,
  onBack,
}) => {
  const { t, nativeLanguage, applyProfilePreference } = useLocale()
  const [displayName, setDisplayName] = useState(profile.display_name ?? '')
  const externalLanguage: LanguageCode = isFirstTimeSetup
    ? nativeLanguage
    : profile.preferred_language
  const [draftLanguage, setDraftLanguage] = useState<{
    base: LanguageCode
    value: LanguageCode
  } | null>(null)
  const preferredLanguage =
    draftLanguage?.base === externalLanguage ? draftLanguage.value : externalLanguage
  const [isSaving, setIsSaving] = useState(false)
  const [errorMessage, setErrorMessage] = useState<string | null>(null)
  const [nameInvalid, setNameInvalid] = useState(false)
  const [successMessage, setSuccessMessage] = useState<string | null>(null)

  const nameInputRef = useRef<HTMLInputElement | null>(null)
  const emailId = useId()
  const emailHintId = useId()
  const nameId = useId()
  const langId = useId()
  const errorId = useId()
  const a11yHeadingId = useId()

  const handleSubmit = async (event: React.FormEvent) => {
    event.preventDefault()
    setErrorMessage(null)
    setNameInvalid(false)
    setSuccessMessage(null)

    const trimmed = displayName.trim()
    if (trimmed.length < 2) {
      setErrorMessage(t('profile.validationNameLength'))
      setNameInvalid(true)
      nameInputRef.current?.focus()
      return
    }

    setIsSaving(true)
    try {
      const updated = await updateMyProfile({
        display_name: trimmed,
        preferred_language: preferredLanguage,
      })
      setDraftLanguage(null)
      applyProfilePreference(updated.preferred_language)
      setSuccessMessage(t('profile.saveSuccess'))
      onSaved(updated)
    } catch (err) {
      setErrorMessage(
        err instanceof LokSunoApiError
          ? err.message
          : t('profile.saveError'),
      )
    } finally {
      setIsSaving(false)
    }
  }

  return (
    <div className="mx-auto w-full max-w-7xl space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-4 border-b border-[var(--ls-border-strong)] pb-4">
        <div>
          <h1 className="ls-serif text-3xl font-bold text-[var(--ls-ink)]">
            {isFirstTimeSetup ? t('profile.firstTimeTitle') : t('profile.title')}
          </h1>
          <p className="mt-1 text-sm text-[var(--ls-muted)]">
            {isFirstTimeSetup ? t('profile.firstTimeSubtitle') : t('profile.subtitle')}
          </p>
        </div>
        {onBack && !isFirstTimeSetup ? (
          <button
            type="button"
            onClick={onBack}
            className="inline-flex shrink-0 items-center gap-2 rounded-md border border-[#e5e5e5] bg-white px-4 py-2 text-sm font-medium text-[#14213d] shadow-2xs transition hover:border-[#fca311] hover:bg-[#fffbeb]"
          >
            <span aria-hidden="true">&larr;</span>
            <span>Back to Dashboard</span>
          </button>
        ) : null}
      </div>

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-2 items-stretch">
        <section className="rounded-xl border border-[var(--ls-border)] bg-[var(--ls-surface)] p-6 sm:p-8 shadow-xs">
        {errorMessage ? (
          <p
            id={errorId}
            role="alert"
            className="mb-4 rounded-md border border-red-300 bg-[#FDECEC] px-3 py-2 text-xs text-red-900"
          >
            {errorMessage}
          </p>
        ) : null}

        {successMessage && !isFirstTimeSetup ? (
          <p
            role="status"
            aria-live="polite"
            className="mb-4 rounded-md border border-emerald-300 bg-[#E6F4EA] px-3 py-2 text-xs text-[#166534]"
          >
            {successMessage}
          </p>
        ) : null}

        <form onSubmit={(e) => void handleSubmit(e)} className="space-y-4" noValidate>
          <div>
            <label htmlFor={emailId} className="block text-sm font-semibold text-[var(--ls-ink)]">
              {t('profile.emailLabel')}
            </label>
            <input
              id={emailId}
              type="email"
              translate="no"
              readOnly
              aria-describedby={emailHintId}
              value={profile.email ?? ''}
              className="notranslate mt-1.5 w-full rounded-md border border-[var(--ls-border)] bg-[var(--ls-surface-paper)] px-3 py-2 text-sm text-[var(--ls-muted)]"
            />
            <span id={emailHintId} className="mt-1 block text-xs text-[var(--ls-muted)]">
              {t('profile.emailReadonlyHint')}
            </span>
          </div>

          <div>
            <label htmlFor={nameId} className="block text-sm font-semibold text-[var(--ls-ink)]">
              {t('profile.fullNameLabel')}{' '}
              <span aria-hidden="true" className="text-[var(--ls-danger)]">
                {t('common.requiredMark')}
              </span>
              <span className="sr-only"> ({t('common.required')})</span>
            </label>
            <input
              ref={nameInputRef}
              id={nameId}
              type="text"
              translate="no"
              required
              aria-required="true"
              aria-invalid={nameInvalid}
              aria-describedby={nameInvalid && errorMessage ? errorId : undefined}
              value={displayName}
              onChange={(e) => {
                setDisplayName(e.target.value)
                if (nameInvalid) setNameInvalid(false)
              }}
              placeholder={t('profile.fullNamePlaceholder')}
              className="notranslate mt-1.5 w-full rounded-md border border-[var(--ls-border-strong)]/40 bg-white px-3 py-2 text-sm text-[var(--ls-ink)] focus:border-[var(--ls-brand-800)] focus:outline-none"
            />
          </div>

          <div>
            <label htmlFor={langId} className="block text-sm font-semibold text-[var(--ls-ink)]">
              {t('profile.preferredLanguageLabel')}{' '}
              <span aria-hidden="true" className="text-[var(--ls-danger)]">
                {t('common.requiredMark')}
              </span>
              <span className="sr-only"> ({t('common.required')})</span>
            </label>
            <select
              id={langId}
              required
              aria-required="true"
              value={preferredLanguage}
              onChange={(e) =>
                setDraftLanguage({
                  base: externalLanguage,
                  value: e.target.value as LanguageCode,
                })
              }
              className="mt-1.5 w-full rounded-md border border-[var(--ls-border-strong)]/40 bg-white px-3 py-2 text-sm text-[var(--ls-ink)] focus:border-[var(--ls-brand-800)] focus:outline-none"
            >
              {NATIVE_LANGUAGES.map((lang) => (
                <option key={lang.code} value={lang.code}>
                  {lang.nativeName}
                </option>
              ))}
            </select>
          </div>

          <p className="rounded-md border border-amber-300 bg-[#FDF2D6]/60 px-3.5 py-2.5 text-xs text-[var(--ls-ink)]">
            {t('profile.roleNotice')}
          </p>

          <div className="pt-2">
            <button
              type="submit"
              disabled={isSaving}
              aria-busy={isSaving}
              className="rounded-md bg-[var(--ls-brand-800)] px-5 py-2.5 text-sm font-semibold text-white hover:bg-[var(--ls-brand-700)] disabled:opacity-50"
            >
              {isSaving
                ? t('profile.saving')
                : isFirstTimeSetup
                  ? t('profile.saveAndContinue')
                  : t('profile.saveChanges')}
            </button>
          </div>
        </form>
      </section>

        <section
          aria-labelledby={a11yHeadingId}
          className="rounded-xl border border-[var(--ls-border)] bg-[var(--ls-surface)] p-6 sm:p-8 shadow-xs"
        >
          <div className="border-b border-[var(--ls-border)] pb-4">
            <h2 id={a11yHeadingId} className="ls-serif text-lg font-bold text-[var(--ls-ink)]">
              {t('accessibility.profileSectionTitle')}
            </h2>
            <p className="mt-1 text-sm text-[var(--ls-muted)]">
              {t('accessibility.profileSectionSubtitle')}
            </p>
          </div>

          <div className="mt-5">
            <AccessibilitySettingsPanel idPrefix="profile-a11y" />
          </div>
        </section>
      </div>

      {!isFirstTimeSetup ? <ConsentPreferencesPanel /> : null}
    </div>
  )
}
