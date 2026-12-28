import React, { useId, useRef, useState } from 'react'
import { ProfilePhotoUploader } from '../../components/ProfilePhotoUploader'
import { resolveJurisdictionLabel } from '../../i18n/controlledCatalog'
import { useLocale } from '../../i18n/localeContextState'
import { NATIVE_LANGUAGES } from '../../i18n/locales'
import { updateAccountPassword } from '../../services/authService'
import { LokSunoApiError, updateMyProfile } from '../../services/loksunoApi'
import type { CitizenProfile, JurisdictionItem, LanguageCode } from '../../types/citizen'

interface ProfileScreenProps {
  profile: CitizenProfile
  jurisdictions?: JurisdictionItem[]
  isFirstTimeSetup: boolean
  requirePasswordSetup?: boolean
  suggestedDisplayName?: string | null
  onPasswordConfigured?: () => void
  onSaved: (updated: CitizenProfile) => void
  onBack?: () => void
}

const PHONE_CLEAN_RE = /[\s\-().]+/g
const PHONE_VALID_RE = /^\+?[1-9][0-9]{9,14}$/
const POSTAL_VALID_RE = /^[1-9][0-9]{5}$/

export const ProfileScreen: React.FC<ProfileScreenProps> = ({
  profile,
  jurisdictions = [],
  isFirstTimeSetup,
  requirePasswordSetup = false,
  suggestedDisplayName = null,
  onPasswordConfigured,
  onSaved,
  onBack,
}) => {
  const { t, nativeLanguage, applyProfilePreference } = useLocale()
  const [displayName, setDisplayName] = useState(
    profile.display_name || (isFirstTimeSetup && suggestedDisplayName ? suggestedDisplayName : ''),
  )
  const [contactPhone, setContactPhone] = useState(profile.contact_phone ?? '')
  const [homeJurisdictionId, setHomeJurisdictionId] = useState(profile.home_jurisdiction_id ?? '')
  const [homeLocality, setHomeLocality] = useState(profile.home_locality ?? '')
  const [homePostalCode, setHomePostalCode] = useState(profile.home_postal_code ?? '')
  const [newPassword, setNewPassword] = useState('')
  const [confirmPassword, setConfirmPassword] = useState('')
  const [showPassword, setShowPassword] = useState(false)
  const [passwordSaved, setPasswordSaved] = useState(false)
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
  const [invalidField, setInvalidField] = useState<
    'name' | 'phone' | 'postal' | 'password' | 'confirm_password' | null
  >(null)
  const [successMessage, setSuccessMessage] = useState<string | null>(null)

  const nameInputRef = useRef<HTMLInputElement | null>(null)
  const phoneInputRef = useRef<HTMLInputElement | null>(null)
  const postalInputRef = useRef<HTMLInputElement | null>(null)
  const passwordInputRef = useRef<HTMLInputElement | null>(null)
  const confirmPasswordInputRef = useRef<HTMLInputElement | null>(null)
  const emailId = useId()
  const emailHintId = useId()
  const nameId = useId()
  const langId = useId()
  const phoneId = useId()
  const phoneHintId = useId()
  const homeTalukaId = useId()
  const homeLocalityId = useId()
  const homePostalId = useId()
  const passwordId = useId()
  const confirmPasswordId = useId()
  const errorId = useId()

  const needsPasswordField = isFirstTimeSetup && requirePasswordSetup && !passwordSaved

  const talukaOptions = jurisdictions.filter((j) => j.jurisdiction_level === 'TALUKA')
  const districtStateSummary = [
    profile.home_district_name || '',
    profile.home_state_name || 'Maharashtra',
  ]
    .filter(Boolean)
    .join(', ')

  const handleSubmit = async (event: React.FormEvent) => {
    event.preventDefault()
    setErrorMessage(null)
    setInvalidField(null)
    setSuccessMessage(null)

    const trimmed = displayName.trim()
    if (trimmed.length < 2) {
      setErrorMessage(t('profile.validationNameLength'))
      setInvalidField('name')
      nameInputRef.current?.focus()
      return
    }

    const cleanedPhone = contactPhone.trim().replace(PHONE_CLEAN_RE, '')
    if (cleanedPhone && !PHONE_VALID_RE.test(cleanedPhone)) {
      setErrorMessage(t('profile.validationPhoneInvalid'))
      setInvalidField('phone')
      phoneInputRef.current?.focus()
      return
    }

    const cleanedPostal = homePostalCode.trim().replace(/\s+/g, '')
    if (cleanedPostal && !POSTAL_VALID_RE.test(cleanedPostal)) {
      setErrorMessage(t('profile.validationPostalInvalid'))
      setInvalidField('postal')
      postalInputRef.current?.focus()
      return
    }

    if (needsPasswordField) {
      if (newPassword.length < 6) {
        setErrorMessage('Please create a password of at least 6 characters for email sign-in.')
        setInvalidField('password')
        passwordInputRef.current?.focus()
        return
      }
      if (newPassword !== confirmPassword) {
        setErrorMessage('Passwords do not match. Please re-enter carefully.')
        setInvalidField('confirm_password')
        confirmPasswordInputRef.current?.focus()
        return
      }
    }

    const cleanedHomeLocality = homeLocality.trim()

    setIsSaving(true)
    try {
      if (needsPasswordField) {
        const pwRes = await updateAccountPassword(newPassword)
        if (!pwRes.ok) {
          setErrorMessage(
            pwRes.error?.message ?? 'Could not save your password right now. Please try again.',
          )
          setInvalidField('password')
          passwordInputRef.current?.focus()
          return
        }
        setPasswordSaved(true)
        onPasswordConfigured?.()
      }

      const updated = await updateMyProfile({
        display_name: trimmed,
        preferred_language: preferredLanguage,
        contact_phone: cleanedPhone || null,
        home_jurisdiction_id: homeJurisdictionId || null,
        home_locality: cleanedHomeLocality || null,
        home_postal_code: cleanedPostal || null,
      })
      setDraftLanguage(null)
      setContactPhone(updated.contact_phone ?? '')
      setHomeJurisdictionId(updated.home_jurisdiction_id ?? '')
      setHomeLocality(updated.home_locality ?? '')
      setHomePostalCode(updated.home_postal_code ?? '')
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
        <div className="flex flex-wrap items-center justify-between gap-4 border-b border-[var(--ls-divider)] pb-4">
          <div>
            <h1 className="ls-serif text-2xl font-bold tracking-tight text-[var(--ls-ink)] sm:text-[30px]">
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
              className="inline-flex shrink-0 items-center gap-2 rounded-lg border border-[var(--ls-border)] bg-white px-4 py-2 text-sm font-medium text-[var(--ls-ink)] transition hover:bg-[var(--ls-surface-paper)]"
            >
              <span aria-hidden="true">&larr;</span>
              <span>{t('common.backToDashboard')}</span>
            </button>
          ) : null}
        </div>

        <form onSubmit={(e) => void handleSubmit(e)} noValidate>
          <div
            className={
              isFirstTimeSetup
                ? 'mx-auto w-full max-w-2xl space-y-6'
                : 'grid grid-cols-1 items-start gap-6 lg:grid-cols-12'
            }
          >
            <section
              className={`space-y-5 rounded-xl border border-[var(--ls-border)] bg-[var(--ls-surface)] p-6 shadow-xs sm:p-7 ${
                isFirstTimeSetup ? '' : 'lg:col-span-5'
              }`}
            >
              <ProfilePhotoUploader
                initials={(displayName.trim() || profile.email || 'LS').slice(0, 2).toUpperCase()}
                displayName={displayName.trim() || profile.email}
                userId={profile.id}
              />

              {errorMessage ? (
                <p
                  id={errorId}
                  role="alert"
                  className="rounded-md border border-red-300 bg-[#FDECEC] px-3 py-2 text-xs text-red-900"
                >
                  {errorMessage}
                </p>
              ) : null}

              {successMessage && !isFirstTimeSetup ? (
                <p
                  role="status"
                  aria-live="polite"
                  className="rounded-md border border-emerald-300 bg-[#E6F4EA] px-3 py-2 text-xs text-[#166534]"
                >
                  {successMessage}
                </p>
              ) : null}

              <div className="space-y-4">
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
              aria-invalid={invalidField === 'name'}
              aria-describedby={invalidField === 'name' && errorMessage ? errorId : undefined}
              value={displayName}
              onChange={(e) => {
                setDisplayName(e.target.value)
                if (invalidField === 'name') setInvalidField(null)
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

          {isFirstTimeSetup && requirePasswordSetup ? (
            <fieldset className="space-y-3 rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface-paper)]/70 p-4">
              <legend className="px-1 text-xs font-semibold uppercase tracking-wide text-[var(--ls-muted)]">
                Set a password for email sign-in
              </legend>
              <p className="text-xs leading-relaxed text-[var(--ls-muted)]">
                You signed in with Google. Add a password so you can also sign in directly with
                your email and password anytime.
              </p>
              {passwordSaved ? (
                <p
                  role="status"
                  className="rounded-md border border-emerald-300 bg-[#E6F4EA] px-3 py-2 text-xs text-[#166534]"
                >
                  Password saved. Finish saving your profile details below to continue.
                </p>
              ) : (
                <>
                  <div>
                    <label
                      htmlFor={passwordId}
                      className="block text-sm font-semibold text-[var(--ls-ink)]"
                    >
                      Password{' '}
                      <span aria-hidden="true" className="text-[var(--ls-danger)]">
                        {t('common.requiredMark')}
                      </span>
                      <span className="sr-only"> ({t('common.required')})</span>
                    </label>
                    <div className="relative mt-1.5">
                      <input
                        ref={passwordInputRef}
                        id={passwordId}
                        type={showPassword ? 'text' : 'password'}
                        autoComplete="new-password"
                        required
                        minLength={6}
                        aria-required="true"
                        aria-invalid={invalidField === 'password'}
                        aria-describedby={invalidField === 'password' && errorMessage ? errorId : undefined}
                        value={newPassword}
                        onChange={(e) => {
                          setNewPassword(e.target.value)
                          if (invalidField === 'password') setInvalidField(null)
                        }}
                        placeholder={t('profile.newPasswordPlaceholder')}
                        className="w-full rounded-md border border-[var(--ls-border-strong)]/40 bg-white px-3 py-2 pr-14 text-sm text-[var(--ls-ink)] focus:border-[var(--ls-brand-800)] focus:outline-none"
                      />
                      <button
                        type="button"
                        onClick={() => setShowPassword((prev) => !prev)}
                        aria-label={showPassword ? 'Hide password' : 'Show password'}
                        className="absolute right-2 top-1/2 -translate-y-1/2 rounded px-2 py-1 text-xs font-medium text-[var(--ls-muted)] hover:text-[var(--ls-ink)]"
                      >
                        {showPassword ? 'Hide' : 'Show'}
                      </button>
                    </div>
                  </div>
                  <div>
                    <label
                      htmlFor={confirmPasswordId}
                      className="block text-sm font-semibold text-[var(--ls-ink)]"
                    >
                      Confirm password{' '}
                      <span aria-hidden="true" className="text-[var(--ls-danger)]">
                        {t('common.requiredMark')}
                      </span>
                      <span className="sr-only"> ({t('common.required')})</span>
                    </label>
                    <input
                      ref={confirmPasswordInputRef}
                      id={confirmPasswordId}
                      type={showPassword ? 'text' : 'password'}
                      autoComplete="new-password"
                      required
                      minLength={6}
                      aria-required="true"
                      aria-invalid={invalidField === 'confirm_password'}
                      aria-describedby={
                        invalidField === 'confirm_password' && errorMessage ? errorId : undefined
                      }
                      value={confirmPassword}
                      onChange={(e) => {
                        setConfirmPassword(e.target.value)
                        if (invalidField === 'confirm_password') setInvalidField(null)
                      }}
                      placeholder={t('profile.confirmPasswordPlaceholder')}
                      className="mt-1.5 w-full rounded-md border border-[var(--ls-border-strong)]/40 bg-white px-3 py-2 text-sm text-[var(--ls-ink)] focus:border-[var(--ls-brand-800)] focus:outline-none"
                    />
                  </div>
                </>
              )}
            </fieldset>
          ) : null}

              </div>
            </section>

            <section
              className={`space-y-5 rounded-xl border border-[var(--ls-border)] bg-[var(--ls-surface)] p-6 shadow-xs sm:p-7 ${
                isFirstTimeSetup ? '' : 'lg:col-span-7'
              }`}
            >
              <fieldset className="space-y-4 rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface-paper)]/70 p-4 sm:p-5">
            <legend className="px-1 text-xs font-semibold uppercase tracking-wide text-[var(--ls-muted)]">
              {t('profile.optionalContactSectionTitle')}
            </legend>
            <p className="text-xs leading-relaxed text-[var(--ls-muted)]">
              {t('profile.optionalSectionNote')}
            </p>

            <div>
              <label htmlFor={phoneId} className="block text-sm font-semibold text-[var(--ls-ink)]">
                {t('profile.contactPhoneLabel')}{' '}
                <span className="text-xs font-normal text-[var(--ls-muted)]">
                  ({t('profile.optionalTag')})
                </span>
              </label>
              <input
                ref={phoneInputRef}
                id={phoneId}
                type="tel"
                inputMode="tel"
                translate="no"
                aria-invalid={invalidField === 'phone'}
                aria-describedby={`${phoneHintId}${invalidField === 'phone' && errorMessage ? ` ${errorId}` : ''}`}
                value={contactPhone}
                onChange={(e) => {
                  setContactPhone(e.target.value)
                  if (invalidField === 'phone') setInvalidField(null)
                }}
                placeholder={t('profile.contactPhonePlaceholder')}
                className="notranslate mt-1.5 w-full rounded-md border border-[var(--ls-border-strong)]/40 bg-white px-3 py-2 text-sm text-[var(--ls-ink)] focus:border-[var(--ls-brand-800)] focus:outline-none"
              />
              <span id={phoneHintId} className="mt-1 block text-xs text-[var(--ls-muted)]">
                {t('profile.contactPhoneHint')}
              </span>
            </div>

            {talukaOptions.length > 0 ? (
              <div>
                <label
                  htmlFor={homeTalukaId}
                  className="block text-sm font-semibold text-[var(--ls-ink)]"
                >
                  {t('profile.homeTalukaLabel')}{' '}
                  <span className="text-xs font-normal text-[var(--ls-muted)]">
                    ({t('profile.optionalTag')})
                  </span>
                </label>
                <select
                  id={homeTalukaId}
                  value={homeJurisdictionId}
                  onChange={(e) => setHomeJurisdictionId(e.target.value)}
                  className="mt-1.5 w-full rounded-md border border-[var(--ls-border-strong)]/40 bg-white px-3 py-2 text-sm text-[var(--ls-ink)] focus:border-[var(--ls-brand-800)] focus:outline-none"
                >
                  <option value="">{t('profile.homeTalukaNoneOption')}</option>
                  {talukaOptions.map((j) => (
                    <option
                      key={j.id}
                      value={j.id}
                      translate="no"
                      className="notranslate"
                    >
                      {resolveJurisdictionLabel(j, nativeLanguage)}
                    </option>
                  ))}
                </select>
              </div>
            ) : null}

            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <div>
                <label
                  htmlFor={homeLocalityId}
                  className="block text-sm font-semibold text-[var(--ls-ink)]"
                >
                  {t('profile.homeLocalityLabel')}{' '}
                  <span className="text-xs font-normal text-[var(--ls-muted)]">
                    ({t('profile.optionalTag')})
                  </span>
                </label>
                <input
                  id={homeLocalityId}
                  type="text"
                  translate="no"
                  maxLength={200}
                  value={homeLocality}
                  onChange={(e) => setHomeLocality(e.target.value)}
                  placeholder={t('profile.homeLocalityPlaceholder')}
                  className="notranslate mt-1.5 w-full rounded-md border border-[var(--ls-border-strong)]/40 bg-white px-3 py-2 text-sm text-[var(--ls-ink)] focus:border-[var(--ls-brand-800)] focus:outline-none"
                />
              </div>

              <div>
                <label
                  htmlFor={homePostalId}
                  className="block text-sm font-semibold text-[var(--ls-ink)]"
                >
                  {t('profile.homePostalLabel')}{' '}
                  <span className="text-xs font-normal text-[var(--ls-muted)]">
                    ({t('profile.optionalTag')})
                  </span>
                </label>
                <input
                  ref={postalInputRef}
                  id={homePostalId}
                  type="text"
                  inputMode="numeric"
                  translate="no"
                  maxLength={10}
                  aria-invalid={invalidField === 'postal'}
                  aria-describedby={invalidField === 'postal' && errorMessage ? errorId : undefined}
                  value={homePostalCode}
                  onChange={(e) => {
                    setHomePostalCode(e.target.value)
                    if (invalidField === 'postal') setInvalidField(null)
                  }}
                  placeholder={t('profile.homePostalPlaceholder')}
                  className="notranslate mt-1.5 w-full rounded-md border border-[var(--ls-border-strong)]/40 bg-white px-3 py-2 text-sm text-[var(--ls-ink)] focus:border-[var(--ls-brand-800)] focus:outline-none"
                />
              </div>
            </div>

            <div className="flex flex-wrap items-center justify-between gap-2 pt-1 text-xs text-[var(--ls-muted)]">
              <span>
                {t('profile.derivedDistrictState', { region: districtStateSummary })}
              </span>
              {(contactPhone || homeJurisdictionId || homeLocality || homePostalCode) ? (
                <button
                  type="button"
                  onClick={() => {
                    setContactPhone('')
                    setHomeJurisdictionId('')
                    setHomeLocality('')
                    setHomePostalCode('')
                  }}
                  className="font-medium text-[var(--ls-ink)] underline hover:text-[var(--ls-brand-800)]"
                >
                  {t('profile.clearOptionalButton')}
                </button>
              ) : null}
            </div>
          </fieldset>

              <p className="rounded-md border border-amber-300 bg-[#FDF2D6]/60 px-3.5 py-2.5 text-xs text-[var(--ls-ink)]">
                {t('profile.roleNotice')}
              </p>

              <div className="flex justify-end pt-1">
                <button
                  type="submit"
                  disabled={isSaving}
                  aria-busy={isSaving}
                  className="rounded-md bg-[var(--ls-brand-800)] px-6 py-2.5 text-sm font-semibold text-white hover:bg-[var(--ls-brand-700)] disabled:opacity-50"
                >
                  {isSaving
                    ? t('profile.saving')
                    : isFirstTimeSetup
                      ? t('profile.saveAndContinue')
                      : t('profile.saveChanges')}
                </button>
              </div>
            </section>
          </div>
        </form>
    </div>
  )
}
