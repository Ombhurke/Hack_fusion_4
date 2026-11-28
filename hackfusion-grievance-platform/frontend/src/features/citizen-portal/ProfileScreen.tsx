import React, { useState } from 'react'
import { useLocale } from '../../i18n/localeContextState'
import { NATIVE_LANGUAGES } from '../../i18n/locales'
import { LokSunoApiError, updateMyProfile } from '../../services/loksunoApi'
import type { CitizenProfile, LanguageCode } from '../../types/citizen'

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
  const [successMessage, setSuccessMessage] = useState<string | null>(null)

  const handleSubmit = async (event: React.FormEvent) => {
    event.preventDefault()
    setErrorMessage(null)
    setSuccessMessage(null)

    const trimmed = displayName.trim()
    if (trimmed.length < 2) {
      setErrorMessage(t('profile.validationNameLength'))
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
    <section className="mx-auto max-w-xl rounded-xl border border-slate-200 bg-white p-6 shadow-xs sm:p-8">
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
          role="alert"
          className="mt-4 rounded-md border border-red-200 bg-red-50 px-3 py-2 text-xs text-red-900"
        >
          {errorMessage}
        </p>
      ) : null}

      {successMessage && !isFirstTimeSetup ? (
        <p
          role="status"
          className="mt-4 rounded-md border border-emerald-200 bg-emerald-50 px-3 py-2 text-xs text-emerald-900"
        >
          {successMessage}
        </p>
      ) : null}

      <form onSubmit={(e) => void handleSubmit(e)} className="mt-5 space-y-4" noValidate>
        <label className="block">
          <span className="text-sm font-medium text-slate-900">{t('profile.emailLabel')}</span>
          <input
            type="email"
            translate="no"
            readOnly
            value={profile.email ?? ''}
            className="notranslate mt-1.5 w-full rounded-md border border-slate-200 bg-slate-50 px-3 py-2 text-sm text-slate-600"
          />
          <span className="mt-1 block text-xs text-slate-500">
            {t('profile.emailReadonlyHint')}
          </span>
        </label>

        <label className="block">
          <span className="text-sm font-medium text-slate-900">
            {t('profile.fullNameLabel')} <span className="text-red-700">{t('common.requiredMark')}</span>
          </span>
          <input
            type="text"
            translate="no"
            required
            value={displayName}
            onChange={(e) => setDisplayName(e.target.value)}
            placeholder={t('profile.fullNamePlaceholder')}
            className="notranslate mt-1.5 w-full rounded-md border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 focus:border-blue-600 focus:outline-none focus:ring-2 focus:ring-blue-600/20"
          />
        </label>

        <label className="block">
          <span className="text-sm font-medium text-slate-900">
            {t('profile.preferredLanguageLabel')}{' '}
            <span className="text-red-700">{t('common.requiredMark')}</span>
          </span>
          <select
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
        </label>

        <p className="rounded-md border border-slate-200 bg-slate-50 px-3 py-2 text-xs text-slate-600">
          {t('profile.roleNotice')}
        </p>

        <div className="pt-2">
          <button
            type="submit"
            disabled={isSaving}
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
  )
}
