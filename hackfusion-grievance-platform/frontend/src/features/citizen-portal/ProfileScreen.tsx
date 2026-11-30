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
}

export const ProfileScreen: React.FC<ProfileScreenProps> = ({
  profile,
  isFirstTimeSetup,
  onSaved,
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
    <div className="mx-auto max-w-xl space-y-6">
      <section className="rounded-xl border border-slate-200 bg-white p-6 shadow-xs sm:p-8">
        <div className="border-b border-slate-100 pb-4">
          <h1 className="text-xl font-semibold text-slate-900">
            {isFirstTimeSetup ? t('profile.firstTimeTitle') : t('profile.title')}
          </h1>
          <p className="mt-1 text-sm text-slate-600">
            {isFirstTimeSetup ? t('profile.firstTimeSubtitle') : t('profile.subtitle')}
          </p>
        </div>

        {errorMessage ? (
          <p
            id={errorId}
            role="alert"
            className="mt-4 rounded-md border border-red-200 bg-red-50 px-3 py-2 text-xs text-red-900"
          >
            {errorMessage}
          </p>
        ) : null}

        {successMessage && !isFirstTimeSetup ? (
          <p
            role="status"
            aria-live="polite"
            className="mt-4 rounded-md border border-emerald-200 bg-emerald-50 px-3 py-2 text-xs text-emerald-900"
          >
            {successMessage}
          </p>
        ) : null}

        <form onSubmit={(e) => void handleSubmit(e)} className="mt-5 space-y-4" noValidate>
          <div>
            <label htmlFor={emailId} className="block text-sm font-medium text-slate-900">
              {t('profile.emailLabel')}
            </label>
            <input
              id={emailId}
              type="email"
              translate="no"
              readOnly
              aria-describedby={emailHintId}
              value={profile.email ?? ''}
              className="notranslate mt-1.5 w-full rounded-md border border-slate-200 bg-slate-50 px-3 py-2 text-sm text-slate-600"
            />
            <span id={emailHintId} className="mt-1 block text-xs text-slate-500">
              {t('profile.emailReadonlyHint')}
            </span>
          </div>

          <div>
            <label htmlFor={nameId} className="block text-sm font-medium text-slate-900">
              {t('profile.fullNameLabel')}{' '}
              <span aria-hidden="true" className="text-red-700">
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
              className="notranslate mt-1.5 w-full rounded-md border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 focus:border-blue-600 focus:outline-none focus:ring-2 focus:ring-blue-600/20"
            />
          </div>

          <div>
            <label htmlFor={langId} className="block text-sm font-medium text-slate-900">
              {t('profile.preferredLanguageLabel')}{' '}
              <span aria-hidden="true" className="text-red-700">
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
              className="mt-1.5 w-full rounded-md border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 focus:border-blue-600 focus:outline-none focus:ring-2 focus:ring-blue-600/20"
            >
              {NATIVE_LANGUAGES.map((lang) => (
                <option key={lang.code} value={lang.code}>
                  {lang.nativeName}
                </option>
              ))}
            </select>
          </div>

          <p className="rounded-md border border-slate-200 bg-slate-50 px-3 py-2 text-xs text-slate-600">
            {t('profile.roleNotice')}
          </p>

          <div className="pt-2">
            <button
              type="submit"
              disabled={isSaving}
              aria-busy={isSaving}
              className="rounded-md bg-blue-700 px-5 py-2.5 text-sm font-medium text-white hover:bg-blue-800 disabled:opacity-50"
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
        className="rounded-xl border border-slate-200 bg-white p-6 shadow-xs sm:p-8"
      >
        <div className="border-b border-slate-100 pb-4">
          <h2 id={a11yHeadingId} className="text-lg font-semibold text-slate-900">
            {t('accessibility.profileSectionTitle')}
          </h2>
          <p className="mt-1 text-sm text-slate-600">
            {t('accessibility.profileSectionSubtitle')}
          </p>
        </div>

        <div className="mt-5">
          <AccessibilitySettingsPanel idPrefix="profile-a11y" />
        </div>
      </section>

      {!isFirstTimeSetup ? <ConsentPreferencesPanel /> : null}
    </div>
  )
}
