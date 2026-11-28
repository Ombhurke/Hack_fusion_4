import React, { useState } from 'react'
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
  const [displayName, setDisplayName] = useState(profile.display_name ?? '')
  const [preferredLanguage, setPreferredLanguage] = useState<LanguageCode>(
    profile.preferred_language,
  )
  const [isSaving, setIsSaving] = useState(false)
  const [errorMessage, setErrorMessage] = useState<string | null>(null)
  const [successMessage, setSuccessMessage] = useState<string | null>(null)

  const handleSubmit = async (event: React.FormEvent) => {
    event.preventDefault()
    setErrorMessage(null)
    setSuccessMessage(null)

    const trimmed = displayName.trim()
    if (trimmed.length < 2) {
      setErrorMessage('Please enter your full name (at least 2 characters).')
      return
    }

    setIsSaving(true)
    try {
      const updated = await updateMyProfile({
        display_name: trimmed,
        preferred_language: preferredLanguage,
      })
      setSuccessMessage('Profile saved successfully.')
      onSaved(updated)
    } catch (err) {
      setErrorMessage(
        err instanceof LokSunoApiError
          ? err.message
          : 'Unable to save your profile right now. Please try again.',
      )
    } finally {
      setIsSaving(false)
    }
  }

  return (
    <section className="mx-auto max-w-xl rounded-xl border border-slate-200 bg-white p-6 shadow-xs sm:p-8">
      <div className="border-b border-slate-100 pb-4">
        <h1 className="text-xl font-semibold text-slate-900">
          {isFirstTimeSetup ? 'Complete your citizen profile' : 'Citizen profile'}
        </h1>
        <p className="mt-1 text-sm text-slate-600">
          {isFirstTimeSetup
            ? 'Please enter your name and preferred language before raising a grievance.'
            : 'Update your display name and preferred language.'}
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
          <span className="text-sm font-medium text-slate-900">Email address</span>
          <input
            type="email"
            readOnly
            value={profile.email ?? ''}
            className="mt-1.5 w-full rounded-md border border-slate-200 bg-slate-50 px-3 py-2 text-sm text-slate-600"
          />
          <span className="mt-1 block text-xs text-slate-500">
            Verified from your Supabase sign-in session (read-only).
          </span>
        </label>

        <label className="block">
          <span className="text-sm font-medium text-slate-900">
            Full name <span className="text-red-700">*</span>
          </span>
          <input
            type="text"
            required
            value={displayName}
            onChange={(e) => setDisplayName(e.target.value)}
            placeholder="Enter your full name"
            className="mt-1.5 w-full rounded-md border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 focus:border-blue-600 focus:outline-none focus:ring-2 focus:ring-blue-600/20"
          />
        </label>

        <label className="block">
          <span className="text-sm font-medium text-slate-900">
            Preferred language <span className="text-red-700">*</span>
          </span>
          <select
            value={preferredLanguage}
            onChange={(e) => setPreferredLanguage(e.target.value as LanguageCode)}
            className="mt-1.5 w-full rounded-md border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 focus:border-blue-600 focus:outline-none focus:ring-2 focus:ring-blue-600/20"
          >
            <option value="en">English</option>
            <option value="hi">Hindi (हिन्दी)</option>
            <option value="mr">Marathi (मराठी)</option>
          </select>
        </label>

        <p className="rounded-md border border-slate-200 bg-slate-50 px-3 py-2 text-xs text-slate-600">
          Account role: Citizen. Officer and supervisor access are granted separately through
          administrative assignment.
        </p>

        <div className="pt-2">
          <button
            type="submit"
            disabled={isSaving}
            className="rounded-md bg-blue-700 px-5 py-2.5 text-sm font-medium text-white hover:bg-blue-800 disabled:opacity-50"
          >
            {isSaving
              ? 'Saving profile...'
              : isFirstTimeSetup
                ? 'Save & Continue to Dashboard'
                : 'Save Changes'}
          </button>
        </div>
      </form>
    </section>
  )
}
