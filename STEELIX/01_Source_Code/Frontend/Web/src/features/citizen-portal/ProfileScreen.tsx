import React, { useEffect, useId, useMemo, useRef, useState } from 'react'
import { ProfilePhotoUploader } from '../../components/ProfilePhotoUploader'
import { resolveJurisdictionLabel } from '../../i18n/controlledCatalog'
import { useLocale } from '../../i18n/localeContextState'
import { NATIVE_LANGUAGES } from '../../i18n/locales'
import { updateAccountPassword } from '../../services/authService'
import {
  confirmContactVerification,
  fetchContactVerificationStatus,
  fetchMyProfile,
  LokSunoApiError,
  requestContactVerification,
  updateMyProfile,
} from '../../services/loksunoApi'
import type {
  CitizenProfile,
  ContactVerificationAvailability,
  ContactVerificationChallenge,
  GenderCode,
  JurisdictionItem,
  LanguageCode,
  ResidencyStatusCode,
} from '../../types/citizen'
import { ConsentPreferencesPanel } from '../consent'

export type ProfileSectionId = 'account' | 'personal' | 'home' | 'security' | 'privacy'

interface ProfileScreenProps {
  profile: CitizenProfile
  jurisdictions?: JurisdictionItem[]
  districts?: JurisdictionItem[]
  isFirstTimeSetup: boolean
  requirePasswordSetup?: boolean
  suggestedDisplayName?: string | null
  onPasswordConfigured?: () => void
  onSaved: (updated: CitizenProfile) => void
  onBack?: () => void
  onSignOut?: () => void
}

const PHONE_CLEAN_RE = /[\s\-().]+/g
const PHONE_VALID_RE = /^\+?[1-9][0-9]{9,14}$/
const POSTAL_VALID_RE = /^[1-9][0-9]{5}$/

const REQUIREMENT_LABELS: Record<string, string> = {
  full_name: 'Full name',
  email_verification: 'Verified email',
  contact_phone: 'Mobile number',
  country_code: 'Country',
  home_state: 'State',
  home_district: 'District',
  home_taluka: 'Taluka',
  home_locality: 'Locality',
  home_postal_code: '6-digit PIN code',
  phone_verification: 'Mobile OTP verification',
}

const COUNTRY_OPTIONS = [
  { code: 'IN', label: 'India' },
  { code: 'US', label: 'United States' },
  { code: 'GB', label: 'United Kingdom' },
  { code: 'AE', label: 'United Arab Emirates' },
  { code: 'SG', label: 'Singapore' },
  { code: 'AU', label: 'Australia' },
]

function normalizePhoneForInput(raw: string): string {
  return raw.trim().replace(PHONE_CLEAN_RE, '')
}

function normalizePhoneToE164(raw: string): string {
  const cleaned = normalizePhoneForInput(raw)
  if (!cleaned) return ''
  if (/^0[6-9][0-9]{9}$/.test(cleaned)) return `+91${cleaned.slice(1)}`
  if (/^91[6-9][0-9]{9}$/.test(cleaned)) return `+${cleaned}`
  if (/^[6-9][0-9]{9}$/.test(cleaned)) return `+91${cleaned}`
  return cleaned
}

function LineIcon({ path }: { path: string }) {
  return (
    <svg
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth={1.5}
      strokeLinecap="round"
      strokeLinejoin="round"
      className="h-4 w-4 shrink-0"
      aria-hidden="true"
    >
      <path d={path} />
    </svg>
  )
}

const ICON_PHONE = 'M7 2h10a2 2 0 0 1 2 2v16a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2Zm5 16h.01'
const ICON_USER = 'M20 21v-2a4 4 0 0 0-4-4H8a4 4 0 0 0-4 4v2M12 11a4 4 0 1 0 0-8 4 4 0 0 0 0 8Z'
const ICON_PIN = 'M20 10c0 6-8 12-8 12s-8-6-8-12a8 8 0 0 1 16 0ZM12 13a3 3 0 1 0 0-6 3 3 0 0 0 0 6Z'
const ICON_KEY = 'M15 7a4 4 0 1 0-3.46 6L4 20.54V22h3v-2h2v-2h2l2.46-2.46A4 4 0 0 0 15 7Z'
const ICON_SHIELD = 'M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10Z'
const ICON_ALERT = 'M12 8v4m0 4h.01M22 12a10 10 0 1 1-20 0 10 10 0 0 1 20 0Z'
const ICON_CHECK = 'M9 12l2 2 4-4m6 2a10 10 0 1 1-20 0 10 10 0 0 1 20 0Z'

function StatusBadge({
  tone,
  label,
}: {
  tone: 'verified' | 'pending' | 'unavailable'
  label: string
}) {
  const styles =
    tone === 'verified'
      ? 'border-[var(--ls-state-success-border)] bg-[var(--ls-state-success-bg)] text-[var(--ls-state-success-fg)]'
      : tone === 'pending'
        ? 'border-[var(--ls-state-warning-border)] bg-[var(--ls-state-warning-bg)] text-[var(--ls-state-warning-fg)]'
        : 'border-[var(--ls-border)] bg-[var(--ls-surface-subtle)] text-[var(--ls-ink-secondary)]'
  const dot =
    tone === 'verified'
      ? 'bg-[var(--ls-state-success-icon)]'
      : tone === 'pending'
        ? 'bg-[var(--ls-state-warning-icon)]'
        : 'bg-[var(--ls-muted)]'
  return (
    <span
      className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-xs font-medium ${styles}`}
    >
      <span className={`h-1.5 w-1.5 rounded-full ${dot}`} aria-hidden="true" />
      {label}
    </span>
  )
}

export const ProfileScreen: React.FC<ProfileScreenProps> = ({
  profile,
  jurisdictions = [],
  districts = [],
  isFirstTimeSetup,
  requirePasswordSetup = false,
  suggestedDisplayName = null,
  onPasswordConfigured,
  onSaved,
  onBack,
  onSignOut,
}) => {
  const { t, nativeLanguage, applyProfilePreference } = useLocale()
  const [activeSection, setActiveSection] = useState<ProfileSectionId>(
    isFirstTimeSetup ? 'personal' : 'account',
  )

  const initialName =
    profile.display_name || (isFirstTimeSetup && suggestedDisplayName ? suggestedDisplayName : '')
  const [displayName, setDisplayName] = useState(initialName)
  const [gender, setGender] = useState<GenderCode | ''>(profile.gender ?? '')
  const [contactPhone, setContactPhone] = useState(profile.contact_phone ?? '')
  const [countryCode, setCountryCode] = useState((profile.country_code || 'IN').toUpperCase())
  const [residencyStatus, setResidencyStatus] = useState<ResidencyStatusCode | ''>(
    profile.residency_status ?? '',
  )
  const [homeStateName, setHomeStateName] = useState(profile.home_state_name || 'Maharashtra')
  const [homeDistrictId, setHomeDistrictId] = useState(profile.home_district_jurisdiction_id ?? '')
  const [homeJurisdictionId, setHomeJurisdictionId] = useState(profile.home_jurisdiction_id ?? '')
  const [homeLocality, setHomeLocality] = useState(profile.home_locality ?? '')
  const [homePostalCode, setHomePostalCode] = useState(profile.home_postal_code ?? '')
  const [streetAddress, setStreetAddress] = useState(profile.street_address ?? '')

  const externalLanguage: LanguageCode = isFirstTimeSetup
    ? nativeLanguage
    : profile.preferred_language
  const [draftLanguage, setDraftLanguage] = useState<{
    base: LanguageCode
    value: LanguageCode
  } | null>(null)
  const preferredLanguage =
    draftLanguage?.base === externalLanguage ? draftLanguage.value : externalLanguage

  const [newPassword, setNewPassword] = useState('')
  const [confirmPassword, setConfirmPassword] = useState('')
  const [showPassword, setShowPassword] = useState(false)
  const [passwordSaved, setPasswordSaved] = useState(false)
  const [passwordSaving, setPasswordSaving] = useState(false)
  const [passwordError, setPasswordError] = useState<string | null>(null)
  const [passwordSuccess, setPasswordSuccess] = useState<string | null>(null)

  const [isSaving, setIsSaving] = useState(false)
  const [errorMessage, setErrorMessage] = useState<string | null>(null)
  const [invalidField, setInvalidField] = useState<
    'name' | 'phone' | 'postal' | 'password' | 'confirm_password' | 'district' | 'taluka' | null
  >(null)
  const [successMessage, setSuccessMessage] = useState<string | null>(null)

  // Contact verification state (fail-closed; real backend status)
  const [verifAvailability, setVerifAvailability] = useState<ContactVerificationAvailability[]>([])
  const [otpChallenge, setOtpChallenge] = useState<ContactVerificationChallenge | null>(null)
  const [otpChallengePhone, setOtpChallengePhone] = useState<string | null>(null)
  const [verifiedPhoneOverride, setVerifiedPhoneOverride] = useState<string | null>(null)
  const [otpCode, setOtpCode] = useState('')
  const [otpBusy, setOtpBusy] = useState(false)
  const [otpMessage, setOtpMessage] = useState<string | null>(null)
  const [otpError, setOtpError] = useState<string | null>(null)
  const [cooldownLeft, setCooldownLeft] = useState(0)

  const nameInputRef = useRef<HTMLInputElement | null>(null)
  const phoneInputRef = useRef<HTMLInputElement | null>(null)
  const postalInputRef = useRef<HTMLInputElement | null>(null)
  const passwordInputRef = useRef<HTMLInputElement | null>(null)
  const confirmPasswordInputRef = useRef<HTMLInputElement | null>(null)

  const emailId = useId()
  const nameId = useId()
  const genderId = useId()
  const langId = useId()
  const phoneId = useId()
  const otpCodeId = useId()
  const countryId = useId()
  const residencyId = useId()
  const stateId = useId()
  const districtId = useId()
  const homeTalukaId = useId()
  const homeLocalityId = useId()
  const homePostalId = useId()
  const streetId = useId()
  const passwordId = useId()
  const confirmPasswordId = useId()
  const errorId = useId()

  useEffect(() => {
    let active = true
    void fetchContactVerificationStatus()
      .then((rows) => {
        if (active) setVerifAvailability(rows)
      })
      .catch(() => {
        // Keep server-provided profile flags as honest fallback
      })
    return () => {
      active = false
    }
  }, [])

  useEffect(() => {
    if (cooldownLeft <= 0) return
    const timer = window.setTimeout(() => setCooldownLeft((prev) => Math.max(0, prev - 1)), 1000)
    return () => window.clearTimeout(timer)
  }, [cooldownLeft])

  const needsPasswordField = isFirstTimeSetup && requirePasswordSetup && !passwordSaved

  const talukaOptions = useMemo(
    () => jurisdictions.filter((j) => j.jurisdiction_level === 'TALUKA'),
    [jurisdictions],
  )
  const districtOptions = useMemo(() => {
    if (districts.length > 0) return districts
    const byId = new Map<string, JurisdictionItem>()
    for (const j of talukaOptions) {
      if (j.parent_jurisdiction_id && j.district_name) {
        byId.set(j.parent_jurisdiction_id, {
          id: j.parent_jurisdiction_id,
          jurisdiction_code: j.parent_jurisdiction_id,
          name: j.district_name,
          jurisdiction_level: 'DISTRICT',
        })
      }
    }
    return Array.from(byId.values()).sort((a, b) => a.name.localeCompare(b.name))
  }, [districts, talukaOptions])

  const selectedTaluka = useMemo(
    () => talukaOptions.find((j) => j.id === homeJurisdictionId) ?? null,
    [talukaOptions, homeJurisdictionId],
  )
  const derivedDistrictName =
    selectedTaluka?.district_name ||
    districtOptions.find((d) => d.id === homeDistrictId)?.name ||
    profile.home_district_name ||
    ''

  const filteredTalukas = useMemo(() => {
    if (!homeDistrictId) return talukaOptions
    const matching = talukaOptions.filter(
      (tItem) => !tItem.parent_jurisdiction_id || tItem.parent_jurisdiction_id === homeDistrictId,
    )
    return matching.length > 0 ? matching : talukaOptions
  }, [talukaOptions, homeDistrictId])

  const phoneAvail = verifAvailability.find((item) => item.channel === 'phone')
  const phoneOtpAvailable =
    typeof phoneAvail?.available === 'boolean'
      ? phoneAvail.available
      : Boolean(profile.phone_otp_available)
  const phoneOtpReason =
    phoneAvail?.reason ??
    profile.phone_otp_unavailable_reason ??
    'Mobile SMS OTP delivery is not configured in this environment.'

  const missingReqs = profile.missing_profile_requirements ?? []
  const totalChecklist = 9
  const completedChecklist = Math.max(0, totalChecklist - missingReqs.length)
  const progressPct = Math.min(100, Math.round((completedChecklist / totalChecklist) * 100))

  const isDirty = useMemo(() => {
    return (
      displayName !== initialName ||
      gender !== (profile.gender ?? '') ||
      contactPhone !== (profile.contact_phone ?? '') ||
      countryCode !== (profile.country_code || 'IN').toUpperCase() ||
      residencyStatus !== (profile.residency_status ?? '') ||
      homeStateName !== (profile.home_state_name || 'Maharashtra') ||
      homeDistrictId !== (profile.home_district_jurisdiction_id ?? '') ||
      homeJurisdictionId !== (profile.home_jurisdiction_id ?? '') ||
      homeLocality !== (profile.home_locality ?? '') ||
      homePostalCode !== (profile.home_postal_code ?? '') ||
      streetAddress !== (profile.street_address ?? '') ||
      preferredLanguage !== externalLanguage
    )
  }, [
    displayName,
    initialName,
    gender,
    contactPhone,
    countryCode,
    residencyStatus,
    homeStateName,
    homeDistrictId,
    homeJurisdictionId,
    homeLocality,
    homePostalCode,
    streetAddress,
    preferredLanguage,
    externalLanguage,
    profile,
  ])

  const handleCancelEdits = () => {
    setDisplayName(initialName)
    setGender(profile.gender ?? '')
    setContactPhone(profile.contact_phone ?? '')
    setCountryCode((profile.country_code || 'IN').toUpperCase())
    setResidencyStatus(profile.residency_status ?? '')
    setHomeStateName(profile.home_state_name || 'Maharashtra')
    setHomeDistrictId(profile.home_district_jurisdiction_id ?? '')
    setHomeJurisdictionId(profile.home_jurisdiction_id ?? '')
    setHomeLocality(profile.home_locality ?? '')
    setHomePostalCode(profile.home_postal_code ?? '')
    setStreetAddress(profile.street_address ?? '')
    setDraftLanguage(null)
    setErrorMessage(null)
    setInvalidField(null)
    setSuccessMessage(null)
  }

  const handleRequestPhoneOtp = async () => {
    setOtpError(null)
    setOtpMessage(null)
    const cleaned = normalizePhoneToE164(contactPhone)
    if (!cleaned || !PHONE_VALID_RE.test(cleaned)) {
      setOtpError('Enter a valid mobile number (e.g. +919876543210) before requesting OTP.')
      phoneInputRef.current?.focus()
      return
    }
    setOtpBusy(true)
    try {
      const challenge = await requestContactVerification({
        channel: 'phone',
        target_value: cleaned,
      })
      setOtpChallenge(challenge)
      setOtpChallengePhone(cleaned)
      setOtpCode('')
      setOtpMessage(challenge.message)
      const waitSec = Math.max(
        0,
        Math.ceil((new Date(challenge.resend_available_at).getTime() - Date.now()) / 1000),
      )
      setCooldownLeft(waitSec)
    } catch (err) {
      if (err instanceof LokSunoApiError) {
        setOtpError(err.message)
        if (err.detail && typeof err.detail === 'object' && !Array.isArray(err.detail)) {
          const retryRaw = (err.detail as { retry_after_seconds?: unknown }).retry_after_seconds
          if (typeof retryRaw === 'number' && Number.isFinite(retryRaw) && retryRaw > 0) {
            setCooldownLeft(Math.ceil(retryRaw))
          }
        }
      } else {
        setOtpError('Unable to initiate mobile OTP verification right now.')
      }
    } finally {
      setOtpBusy(false)
    }
  }

  const handleConfirmPhoneOtp = async () => {
    if (!otpChallenge) return
    setOtpError(null)
    setOtpMessage(null)
    const cleanedCode = otpCode.replace(/\s+/g, '')
    if (!/^[0-9]{4,10}$/.test(cleanedCode)) {
      setOtpError('Enter the 4–10 digit numeric verification code sent to your mobile number.')
      return
    }
    setOtpBusy(true)
    try {
      const verified = await confirmContactVerification({
        challenge_id: otpChallenge.challenge_id,
        code: cleanedCode,
      })
      setOtpChallenge(verified)
      setOtpCode('')
      if (otpChallengePhone) {
        setVerifiedPhoneOverride(otpChallengePhone)
      }
      setOtpMessage(verified.message)
      try {
        const refreshed = await fetchMyProfile()
        if (refreshed.verified_phone_e164) {
          setVerifiedPhoneOverride(refreshed.verified_phone_e164)
        }
        if (!isFirstTimeSetup) {
          onSaved(refreshed)
        }
      } catch {
        // Keep verified confirmation visible even if background profile refresh fails.
      }
    } catch (err) {
      if (err instanceof LokSunoApiError) {
        setOtpError(err.message)
        if (
          err.code === 'OTP_EXPIRED' ||
          err.code === 'OTP_ATTEMPTS_EXCEEDED' ||
          err.code === 'CHALLENGE_NOT_DISPATCHED' ||
          (err.code && err.code.startsWith('CHALLENGE_'))
        ) {
          setOtpChallenge(null)
          setOtpChallengePhone(null)
          setOtpCode('')
        }
      } else {
        setOtpError('Could not confirm verification code. Please try again.')
      }
    } finally {
      setOtpBusy(false)
    }
  }

  const handleSavePasswordOnly = async () => {
    setPasswordError(null)
    setPasswordSuccess(null)
    if (newPassword.length < 6) {
      setPasswordError('Password must be at least 6 characters long.')
      passwordInputRef.current?.focus()
      return
    }
    if (newPassword !== confirmPassword) {
      setPasswordError('Passwords do not match. Please re-enter carefully.')
      confirmPasswordInputRef.current?.focus()
      return
    }
    setPasswordSaving(true)
    try {
      const res = await updateAccountPassword(newPassword)
      if (!res.ok) {
        setPasswordError(res.error?.message ?? 'Could not update password right now.')
        return
      }
      setNewPassword('')
      setConfirmPassword('')
      setPasswordSaved(true)
      setPasswordSuccess('Password updated for email sign-in.')
      onPasswordConfigured?.()
    } finally {
      setPasswordSaving(false)
    }
  }

  const handleSubmit = async (event: React.FormEvent) => {
    event.preventDefault()
    setErrorMessage(null)
    setInvalidField(null)
    setSuccessMessage(null)

    const trimmed = displayName.trim()
    if (trimmed.length < 2) {
      setErrorMessage(t('profile.validationNameLength'))
      setInvalidField('name')
      setActiveSection('personal')
      nameInputRef.current?.focus()
      return
    }

    const trimmedEmail = (profile.email ?? '').trim()
    if (!trimmedEmail) {
      setErrorMessage('A verified email address is required for your citizen account.')
      setActiveSection('account')
      return
    }

    const cleanedPhone = normalizePhoneToE164(contactPhone)
    if (!cleanedPhone) {
      setErrorMessage('Mobile number is required. Please enter a valid 10-digit or +91 number.')
      setInvalidField('phone')
      setActiveSection('account')
      phoneInputRef.current?.focus()
      return
    }
    if (!PHONE_VALID_RE.test(cleanedPhone)) {
      setErrorMessage(t('profile.validationPhoneInvalid'))
      setInvalidField('phone')
      setActiveSection('account')
      phoneInputRef.current?.focus()
      return
    }

    const cleanedPostal = homePostalCode.trim().replace(/\s+/g, '')
    if (cleanedPostal && countryCode === 'IN' && !POSTAL_VALID_RE.test(cleanedPostal)) {
      setErrorMessage(t('profile.validationPostalInvalid'))
      setInvalidField('postal')
      setActiveSection('home')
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
        country_code: countryCode || 'IN',
        residency_status: residencyStatus || null,
        gender: gender || null,
        contact_phone: cleanedPhone || null,
        home_state_name: homeStateName.trim() || 'Maharashtra',
        home_district_jurisdiction_id:
          selectedTaluka?.parent_jurisdiction_id || homeDistrictId || null,
        home_jurisdiction_id: homeJurisdictionId || null,
        home_locality: homeLocality.trim() || null,
        home_postal_code: cleanedPostal || null,
        street_address: streetAddress.trim() || null,
      })
      setDraftLanguage(null)
      setContactPhone(updated.contact_phone ?? '')
      setCountryCode((updated.country_code || 'IN').toUpperCase())
      setResidencyStatus(updated.residency_status ?? '')
      setGender(updated.gender ?? '')
      setHomeStateName(updated.home_state_name || 'Maharashtra')
      setHomeDistrictId(updated.home_district_jurisdiction_id ?? '')
      setHomeJurisdictionId(updated.home_jurisdiction_id ?? '')
      setHomeLocality(updated.home_locality ?? '')
      setHomePostalCode(updated.home_postal_code ?? '')
      setStreetAddress(updated.street_address ?? '')
      applyProfilePreference(updated.preferred_language)
      setSuccessMessage(t('profile.saveSuccess'))
      onSaved(updated)
    } catch (err) {
      setErrorMessage(err instanceof LokSunoApiError ? err.message : t('profile.saveError'))
    } finally {
      setIsSaving(false)
    }
  }

  const navSections: { id: ProfileSectionId; label: string; icon: React.ReactNode }[] = [
    { id: 'account', label: 'Account & contact', icon: <LineIcon path={ICON_PHONE} /> },
    { id: 'personal', label: 'Personal details', icon: <LineIcon path={ICON_USER} /> },
    { id: 'home', label: 'Home area & language', icon: <LineIcon path={ICON_PIN} /> },
    { id: 'security', label: 'Security', icon: <LineIcon path={ICON_KEY} /> },
    { id: 'privacy', label: 'Privacy & consent', icon: <LineIcon path={ICON_SHIELD} /> },
  ]

  const effectiveVerifiedPhone = verifiedPhoneOverride ?? profile.verified_phone_e164 ?? null
  const isPhoneVerified = Boolean(effectiveVerifiedPhone) || Boolean(profile.phone_verified)
  const normalizedPhoneInput = normalizePhoneToE164(contactPhone)
  const isCurrentInputVerified =
    isPhoneVerified &&
    Boolean(effectiveVerifiedPhone) &&
    Boolean(normalizedPhoneInput) &&
    normalizedPhoneInput === normalizePhoneToE164(effectiveVerifiedPhone ?? '')
  const phonePendingSwitch =
    Boolean(effectiveVerifiedPhone) &&
    Boolean(normalizedPhoneInput) &&
    !isCurrentInputVerified
  const challengeMatchesDifferentInput =
    otpChallenge?.status === 'PENDING' &&
    Boolean(otpChallengePhone) &&
    Boolean(normalizedPhoneInput) &&
    normalizedPhoneInput !== normalizePhoneToE164(otpChallengePhone ?? '')

  return (
    <div className="mx-auto w-full max-w-6xl space-y-6">
      <div className="flex flex-wrap items-start justify-between gap-4 border-b border-[var(--ls-divider)] pb-5">
        <div className="min-w-0">
          <h1 className="ls-serif text-2xl font-bold tracking-tight text-[var(--ls-ink)] sm:text-[30px]">
            {isFirstTimeSetup ? t('profile.firstTimeTitle') : 'Account settings'}
          </h1>
          <p className="mt-1 text-sm text-[var(--ls-muted)]">
            {isFirstTimeSetup
              ? 'Complete your contact and home area details to unlock grievance submission.'
              : 'Manage verified contact details, personal information, home area, security, and privacy consent.'}
          </p>
        </div>
        {onBack && !isFirstTimeSetup ? (
          <button
            type="button"
            onClick={onBack}
            className="inline-flex shrink-0 items-center gap-2 rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface)] px-4 py-2 text-sm font-medium text-[var(--ls-ink)] transition-colors hover:bg-[var(--ls-surface-paper)]"
          >
            <span aria-hidden="true">&larr;</span>
            <span>{t('common.backToDashboard')}</span>
          </button>
        ) : null}
      </div>

      {/* Completion & Verification Overview Strip */}
      <section
        aria-label="Profile verification status"
        className="rounded-xl border border-[var(--ls-border)] bg-[var(--ls-surface)] p-5"
      >
        <div className="flex flex-wrap items-center justify-between gap-4">
          <div className="space-y-1">
            <div className="flex flex-wrap items-center gap-2">
              <span className="text-sm font-medium text-[var(--ls-heading)]">
                {profile.submission_eligible
                  ? 'Ready for grievance submission'
                  : profile.profile_complete && !profile.phone_verified && profile.phone_verification_required
                    ? 'Mobile OTP verification required before new submissions'
                    : 'Profile completion required before new submissions'}
              </span>
              <span className="font-mono text-xs tabular-nums text-[var(--ls-ink-secondary)]">
                {completedChecklist}/{totalChecklist} ({progressPct}%)
              </span>
            </div>
            <p className="text-xs text-[var(--ls-ink-secondary)]">
              {profile.submission_eligible
                ? profile.phone_verified
                  ? 'Your profile and verified mobile number satisfy submission eligibility.'
                  : 'Your profile is complete. Mobile OTP verification is currently optional under the active rollout policy and remains unverified until completed.'
                : 'You can track existing grievances and use Sahayak at any time. Complete missing items below before filing a new grievance.'}
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <StatusBadge
              tone={profile.email_verified ? 'verified' : 'pending'}
              label={profile.email_verified ? 'Email verified' : 'Email unverified'}
            />
            <StatusBadge
              tone={
                isPhoneVerified
                  ? 'verified'
                  : phoneOtpAvailable
                    ? 'pending'
                    : 'unavailable'
              }
              label={
                isPhoneVerified
                  ? 'Mobile verified'
                  : phoneOtpAvailable
                    ? 'Mobile OTP pending'
                    : 'Mobile OTP unavailable'
              }
            />
          </div>
        </div>
        <div className="mt-4 h-2 w-full overflow-hidden rounded-full bg-[var(--ls-surface-subtle)]">
          <div
            className="h-full rounded-full bg-[var(--ls-brand)] transition-[width]"
            style={{ width: `${progressPct}%` }}
          />
        </div>
        {missingReqs.length > 0 ? (
          <div className="mt-3 flex flex-wrap gap-2">
            {missingReqs.map((code) => (
              <span
                key={code}
                className="rounded-md border border-[var(--ls-border)] bg-[var(--ls-surface-subtle)] px-2 py-1 text-xs text-[var(--ls-ink-secondary)]"
              >
                {REQUIREMENT_LABELS[code] ?? code}
              </span>
            ))}
          </div>
        ) : null}
      </section>

      {errorMessage ? (
        <div
          id={errorId}
          role="alert"
          className="flex items-start gap-2.5 rounded-lg border border-[var(--ls-state-danger-border)] bg-[var(--ls-state-danger-bg)] px-4 py-3 text-sm text-[var(--ls-state-danger-fg)]"
        >
          <span className="mt-0.5 shrink-0">
            <LineIcon path={ICON_ALERT} />
          </span>
          <span>{errorMessage}</span>
        </div>
      ) : null}

      {successMessage && !isFirstTimeSetup ? (
        <div
          role="status"
          aria-live="polite"
          className="flex items-start gap-2.5 rounded-lg border border-[var(--ls-state-success-border)] bg-[var(--ls-state-success-bg)] px-4 py-3 text-sm text-[var(--ls-state-success-fg)]"
        >
          <span className="mt-0.5 shrink-0">
            <LineIcon path={ICON_CHECK} />
          </span>
          <span>{successMessage}</span>
        </div>
      ) : null}

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-12">
        {/* Section navigation rail */}
        <nav
          aria-label="Account settings sections"
          className="flex gap-2 overflow-x-auto pb-1 lg:col-span-3 lg:flex-col lg:overflow-visible lg:pb-0"
        >
          {navSections.map((item) => {
            const active = activeSection === item.id
            return (
              <button
                key={item.id}
                type="button"
                aria-current={active ? 'page' : undefined}
                onClick={() => setActiveSection(item.id)}
                className={`flex shrink-0 items-center gap-2.5 rounded-lg px-3 py-2 text-left text-sm font-medium transition-colors lg:w-full ${
                  active
                    ? 'bg-[var(--ls-brand)] text-[var(--ls-on-brand)]'
                    : 'text-[var(--ls-ink-secondary)] hover:bg-[var(--ls-surface-subtle)] hover:text-[var(--ls-heading)]'
                }`}
              >
                <span className="shrink-0" aria-hidden="true">
                  {item.icon}
                </span>
                <span className="whitespace-nowrap">{item.label}</span>
              </button>
            )
          })}
        </nav>

        {/* Main section card */}
        <div className="min-w-0 space-y-6 lg:col-span-9">
          <form onSubmit={(e) => void handleSubmit(e)} noValidate className="space-y-6">
            {(activeSection === 'account' || isFirstTimeSetup) && (
              <section className="rounded-xl border border-[var(--ls-border)] bg-[var(--ls-surface)] p-6">
                <div className="border-b border-[var(--ls-divider)] pb-4">
                  <h2 className="text-base font-semibold text-[var(--ls-heading)]">
                    Account and verified contact
                  </h2>
                  <p className="mt-1 text-sm text-[var(--ls-ink-secondary)]">
                    Email confirmation from Google or password sign-in verifies your email address
                    only. Mobile verification requires a real OTP confirmation.
                  </p>
                </div>

                <div className="mt-5 space-y-5">
                  <div>
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <label htmlFor={emailId} className="text-sm font-medium text-[var(--ls-heading)]">
                        Email address <span className="text-[var(--ls-state-danger-fg)]">*</span>
                      </label>
                      <StatusBadge
                        tone={profile.email_verified ? 'verified' : 'pending'}
                        label={profile.email_verified ? 'Verified by auth provider' : 'Not verified'}
                      />
                    </div>
                    <input
                      id={emailId}
                      type="email"
                      translate="no"
                      readOnly
                      value={profile.email ?? ''}
                      className="notranslate mt-1.5 w-full rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface-subtle)] px-3 py-2 text-sm text-[var(--ls-ink-secondary)]"
                    />
                    <p className="mt-1.5 text-xs text-[var(--ls-muted)]">
                      To switch your verified email, confirm the new address through the verification
                      link sent by Supabase Auth before it replaces the active address.
                    </p>
                  </div>

                  <div className="border-t border-[var(--ls-divider)] pt-5">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <label htmlFor={phoneId} className="text-sm font-medium text-[var(--ls-heading)]">
                        Mobile number <span className="text-[var(--ls-state-danger-fg)]">*</span>
                      </label>
                      <StatusBadge
                        tone={
                          isPhoneVerified
                            ? 'verified'
                            : phoneOtpAvailable
                              ? 'pending'
                              : 'unavailable'
                        }
                        label={
                          isPhoneVerified
                            ? `Verified (${effectiveVerifiedPhone})`
                            : phoneOtpAvailable
                              ? 'Pending OTP'
                              : 'OTP unavailable'
                        }
                      />
                    </div>
                    <div className="mt-1.5 flex flex-col gap-3 sm:flex-row">
                      <input
                        ref={phoneInputRef}
                        id={phoneId}
                        type="tel"
                        inputMode="tel"
                        translate="no"
                        aria-invalid={invalidField === 'phone'}
                        aria-describedby={invalidField === 'phone' ? errorId : undefined}
                        value={contactPhone}
                        onChange={(e) => {
                          setContactPhone(e.target.value)
                          if (invalidField === 'phone') setInvalidField(null)
                          if (otpError) setOtpError(null)
                        }}
                        placeholder="+919876543210"
                        className="notranslate min-w-0 flex-1 rounded-lg border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-3 py-2 font-mono text-sm text-[var(--ls-heading)] focus:border-[var(--ls-brand)] focus:outline-none"
                      />
                      <button
                        type="button"
                        disabled={
                          otpBusy ||
                          cooldownLeft > 0 ||
                          !phoneOtpAvailable ||
                          isCurrentInputVerified
                        }
                        onClick={() => void handleRequestPhoneOtp()}
                        className="shrink-0 rounded-lg border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-4 py-2 text-sm font-medium text-[var(--ls-ink)] transition-colors hover:bg-[var(--ls-surface-subtle)] disabled:cursor-not-allowed disabled:opacity-50"
                      >
                        {isCurrentInputVerified
                          ? 'Verified'
                          : cooldownLeft > 0
                            ? `Resend in ${cooldownLeft}s`
                            : otpBusy
                              ? 'Requesting...'
                              : otpChallenge?.status === 'PENDING'
                                ? 'Resend OTP'
                                : 'Send OTP'}
                      </button>
                    </div>

                    {phonePendingSwitch ? (
                      <p className="mt-2 text-xs text-[var(--ls-state-warning-fg)]">
                        Your previously verified mobile ({effectiveVerifiedPhone}) stays active
                        until the new number completes OTP verification.
                      </p>
                    ) : null}

                    {challengeMatchesDifferentInput ? (
                      <p className="mt-2 text-xs text-[var(--ls-state-warning-fg)]">
                        The pending code below belongs to {otpChallenge?.target_masked}. Send a new
                        OTP to verify the updated number.
                      </p>
                    ) : null}

                    {!phoneOtpAvailable ? (
                      <div className="mt-3 rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface-subtle)] p-3.5 text-xs text-[var(--ls-ink-secondary)]">
                        <p className="font-medium text-[var(--ls-heading)]">
                          SMS OTP verification is currently unavailable
                        </p>
                        <p className="mt-1 leading-relaxed">{phoneOtpReason}</p>
                        <p className="mt-1.5">
                          Need assistance completing verification?{' '}
                          <a href="/help" className="font-medium text-[var(--ls-brand)] underline">
                            Visit LokSuno Help & Support
                          </a>
                          .
                        </p>
                      </div>
                    ) : null}

                    {otpError ? (
                      <p role="alert" className="mt-2 text-xs font-medium text-[var(--ls-state-danger-fg)]">
                        {otpError}
                      </p>
                    ) : null}
                    {otpMessage ? (
                      <p role="status" className="mt-2 text-xs font-medium text-[var(--ls-state-success-fg)]">
                        {otpMessage}
                      </p>
                    ) : null}

                    {otpChallenge && otpChallenge.status === 'PENDING' ? (
                      <div className="mt-3 flex flex-col gap-2 rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface-subtle)] p-3.5 sm:flex-row sm:items-end">
                        <div className="flex-1">
                          <label htmlFor={otpCodeId} className="block text-xs font-medium text-[var(--ls-ink-secondary)]">
                            Enter OTP sent to {otpChallenge.target_masked}
                          </label>
                          <input
                            id={otpCodeId}
                            type="text"
                            inputMode="numeric"
                            autoComplete="one-time-code"
                            maxLength={10}
                            value={otpCode}
                            onChange={(e) => {
                              setOtpCode(e.target.value.replace(/[^0-9]/g, ''))
                              if (otpError) setOtpError(null)
                            }}
                            placeholder="Enter 4-digit SMS code"
                            className="mt-1 w-full rounded-lg border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-3 py-2 font-mono text-sm text-[var(--ls-heading)] focus:border-[var(--ls-brand)] focus:outline-none"
                          />
                        </div>
                        <button
                          type="button"
                          disabled={otpBusy}
                          onClick={() => void handleConfirmPhoneOtp()}
                          className="rounded-lg bg-[var(--ls-brand)] px-4 py-2 text-sm font-medium text-[var(--ls-on-brand)] hover:bg-[var(--ls-brand-hover)] disabled:opacity-50"
                        >
                          {otpBusy ? 'Verifying...' : 'Verify code'}
                        </button>
                      </div>
                    ) : null}
                  </div>
                </div>
              </section>
            )}

            {(activeSection === 'personal' || isFirstTimeSetup) && (
              <section className="rounded-xl border border-[var(--ls-border)] bg-[var(--ls-surface)] p-6">
                <div className="border-b border-[var(--ls-divider)] pb-4">
                  <h2 className="text-base font-semibold text-[var(--ls-heading)]">Personal details</h2>
                  <p className="mt-1 text-sm text-[var(--ls-ink-secondary)]">
                    No Aadhaar, PAN, or government ID upload is required to register or report civic
                    issues.
                  </p>
                </div>

                <div className="mt-5 space-y-5">
                  <ProfilePhotoUploader
                    initials={(displayName.trim() || profile.email || 'LS').slice(0, 2).toUpperCase()}
                    displayName={displayName.trim() || profile.email}
                    userId={profile.id}
                  />

                  <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
                    <div>
                      <label htmlFor={nameId} className="block text-sm font-medium text-[var(--ls-heading)]">
                        Full name <span className="text-[var(--ls-state-danger-fg)]">*</span>
                      </label>
                      <input
                        ref={nameInputRef}
                        id={nameId}
                        type="text"
                        translate="no"
                        required
                        aria-required="true"
                        aria-invalid={invalidField === 'name'}
                        aria-describedby={invalidField === 'name' ? errorId : undefined}
                        value={displayName}
                        onChange={(e) => {
                          setDisplayName(e.target.value)
                          if (invalidField === 'name') setInvalidField(null)
                        }}
                        placeholder={t('profile.fullNamePlaceholder')}
                        className="notranslate mt-1.5 w-full rounded-lg border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-3 py-2 text-sm text-[var(--ls-heading)] focus:border-[var(--ls-brand)] focus:outline-none"
                      />
                    </div>

                    <div>
                      <label htmlFor={genderId} className="block text-sm font-medium text-[var(--ls-heading)]">
                        Gender <span className="text-xs font-normal text-[var(--ls-muted)]">(optional)</span>
                      </label>
                      <select
                        id={genderId}
                        value={gender}
                        onChange={(e) => setGender(e.target.value as GenderCode | '')}
                        className="mt-1.5 w-full rounded-lg border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-3 py-2 text-sm text-[var(--ls-heading)] focus:border-[var(--ls-brand)] focus:outline-none"
                      >
                        <option value="">Prefer not to specify</option>
                        <option value="female">Female</option>
                        <option value="male">Male</option>
                        <option value="non_binary">Non-binary</option>
                        <option value="prefer_not_to_say">Prefer not to say</option>
                      </select>
                    </div>
                  </div>
                </div>
              </section>
            )}

            {(activeSection === 'home' || isFirstTimeSetup) && (
              <section className="rounded-xl border border-[var(--ls-border)] bg-[var(--ls-surface)] p-6">
                <div className="border-b border-[var(--ls-divider)] pb-4">
                  <h2 className="text-base font-semibold text-[var(--ls-heading)]">Home area and language</h2>
                  <p className="mt-1 text-sm text-[var(--ls-ink-secondary)]">
                    Updating your home area never modifies existing grievance incident locations or
                    routing. Exact home GPS is never required.
                  </p>
                </div>

                <div className="mt-5 grid grid-cols-1 gap-4 sm:grid-cols-2">
                  <div>
                    <label htmlFor={countryId} className="block text-sm font-medium text-[var(--ls-heading)]">
                      Country <span className="text-[var(--ls-state-danger-fg)]">*</span>
                    </label>
                    <select
                      id={countryId}
                      value={countryCode}
                      onChange={(e) => setCountryCode(e.target.value)}
                      className="mt-1.5 w-full rounded-lg border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-3 py-2 text-sm text-[var(--ls-heading)] focus:border-[var(--ls-brand)] focus:outline-none"
                    >
                      {COUNTRY_OPTIONS.map((c) => (
                        <option key={c.code} value={c.code}>
                          {c.label}
                        </option>
                      ))}
                    </select>
                  </div>

                  <div>
                    <label htmlFor={residencyId} className="block text-sm font-medium text-[var(--ls-heading)]">
                      Residency <span className="text-xs font-normal text-[var(--ls-muted)]">(optional)</span>
                    </label>
                    <select
                      id={residencyId}
                      value={residencyStatus}
                      onChange={(e) => setResidencyStatus(e.target.value as ResidencyStatusCode | '')}
                      className="mt-1.5 w-full rounded-lg border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-3 py-2 text-sm text-[var(--ls-heading)] focus:border-[var(--ls-brand)] focus:outline-none"
                    >
                      <option value="">Select residency status</option>
                      <option value="resident_citizen">Resident citizen</option>
                      <option value="nri_overseas">Overseas / NRI</option>
                      <option value="non_resident_visitor">Visitor</option>
                    </select>
                  </div>

                  <div>
                    <label htmlFor={stateId} className="block text-sm font-medium text-[var(--ls-heading)]">
                      State <span className="text-[var(--ls-state-danger-fg)]">*</span>
                    </label>
                    <input
                      id={stateId}
                      type="text"
                      value={homeStateName}
                      onChange={(e) => setHomeStateName(e.target.value)}
                      placeholder="Maharashtra"
                      className="mt-1.5 w-full rounded-lg border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-3 py-2 text-sm text-[var(--ls-heading)] focus:border-[var(--ls-brand)] focus:outline-none"
                    />
                  </div>

                  <div>
                    <label htmlFor={districtId} className="block text-sm font-medium text-[var(--ls-heading)]">
                      District <span className="text-[var(--ls-state-danger-fg)]">*</span>
                    </label>
                    {districtOptions.length > 0 ? (
                      <select
                        id={districtId}
                        value={selectedTaluka?.parent_jurisdiction_id || homeDistrictId}
                        onChange={(e) => {
                          setHomeDistrictId(e.target.value)
                          if (
                            selectedTaluka?.parent_jurisdiction_id &&
                            selectedTaluka.parent_jurisdiction_id !== e.target.value
                          ) {
                            setHomeJurisdictionId('')
                          }
                        }}
                        className="mt-1.5 w-full rounded-lg border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-3 py-2 text-sm text-[var(--ls-heading)] focus:border-[var(--ls-brand)] focus:outline-none"
                      >
                        <option value="">Select district</option>
                        {districtOptions.map((d) => (
                          <option key={d.id} value={d.id}>
                            {d.name}
                          </option>
                        ))}
                      </select>
                    ) : (
                      <input
                        id={districtId}
                        type="text"
                        readOnly
                        value={derivedDistrictName || 'Derived from selected taluka'}
                        className="mt-1.5 w-full rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface-subtle)] px-3 py-2 text-sm text-[var(--ls-ink-secondary)]"
                      />
                    )}
                  </div>

                  <div>
                    <label htmlFor={homeTalukaId} className="block text-sm font-medium text-[var(--ls-heading)]">
                      Taluka <span className="text-[var(--ls-state-danger-fg)]">*</span>
                    </label>
                    <select
                      id={homeTalukaId}
                      value={homeJurisdictionId}
                      onChange={(e) => {
                        const nextId = e.target.value
                        setHomeJurisdictionId(nextId)
                        const match = talukaOptions.find((j) => j.id === nextId)
                        if (match?.parent_jurisdiction_id) {
                          setHomeDistrictId(match.parent_jurisdiction_id)
                        }
                      }}
                      className="mt-1.5 w-full rounded-lg border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-3 py-2 text-sm text-[var(--ls-heading)] focus:border-[var(--ls-brand)] focus:outline-none"
                    >
                      <option value="">Select taluka</option>
                      {filteredTalukas.map((j) => (
                        <option key={j.id} value={j.id} translate="no" className="notranslate">
                          {resolveJurisdictionLabel(j, nativeLanguage)}
                          {j.district_name ? ` (${j.district_name})` : ''}
                        </option>
                      ))}
                    </select>
                  </div>

                  <div>
                    <label htmlFor={homeLocalityId} className="block text-sm font-medium text-[var(--ls-heading)]">
                      Locality / Area <span className="text-[var(--ls-state-danger-fg)]">*</span>
                    </label>
                    <input
                      id={homeLocalityId}
                      type="text"
                      translate="no"
                      maxLength={200}
                      value={homeLocality}
                      onChange={(e) => setHomeLocality(e.target.value)}
                      placeholder="Neighborhood, colony, or village"
                      className="notranslate mt-1.5 w-full rounded-lg border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-3 py-2 text-sm text-[var(--ls-heading)] focus:border-[var(--ls-brand)] focus:outline-none"
                    />
                  </div>

                  <div>
                    <label htmlFor={homePostalId} className="block text-sm font-medium text-[var(--ls-heading)]">
                      PIN code {countryCode === 'IN' ? <span className="text-[var(--ls-state-danger-fg)]">*</span> : null}
                    </label>
                    <input
                      ref={postalInputRef}
                      id={homePostalId}
                      type="text"
                      inputMode="numeric"
                      translate="no"
                      maxLength={10}
                      aria-invalid={invalidField === 'postal'}
                      aria-describedby={invalidField === 'postal' ? errorId : undefined}
                      value={homePostalCode}
                      onChange={(e) => {
                        setHomePostalCode(e.target.value)
                        if (invalidField === 'postal') setInvalidField(null)
                      }}
                      placeholder={countryCode === 'IN' ? '6-digit PIN code' : 'Postal code'}
                      className="notranslate mt-1.5 w-full rounded-lg border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-3 py-2 font-mono text-sm text-[var(--ls-heading)] focus:border-[var(--ls-brand)] focus:outline-none"
                    />
                  </div>

                  <div>
                    <label htmlFor={langId} className="block text-sm font-medium text-[var(--ls-heading)]">
                      Preferred language <span className="text-[var(--ls-state-danger-fg)]">*</span>
                    </label>
                    <select
                      id={langId}
                      value={preferredLanguage}
                      onChange={(e) =>
                        setDraftLanguage({
                          base: externalLanguage,
                          value: e.target.value as LanguageCode,
                        })
                      }
                      className="mt-1.5 w-full rounded-lg border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-3 py-2 text-sm text-[var(--ls-heading)] focus:border-[var(--ls-brand)] focus:outline-none"
                    >
                      {NATIVE_LANGUAGES.map((lang) => (
                        <option key={lang.code} value={lang.code}>
                          {lang.nativeName}
                        </option>
                      ))}
                    </select>
                  </div>

                  <div className="sm:col-span-2">
                    <label htmlFor={streetId} className="block text-sm font-medium text-[var(--ls-heading)]">
                      Street address <span className="text-xs font-normal text-[var(--ls-muted)]">(optional)</span>
                    </label>
                    <input
                      id={streetId}
                      type="text"
                      maxLength={300}
                      value={streetAddress}
                      onChange={(e) => setStreetAddress(e.target.value)}
                      placeholder="Building, flat, or street name"
                      className="mt-1.5 w-full rounded-lg border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-3 py-2 text-sm text-[var(--ls-heading)] focus:border-[var(--ls-brand)] focus:outline-none"
                    />
                  </div>
                </div>
              </section>
            )}

            {(activeSection === 'account' ||
              activeSection === 'personal' ||
              activeSection === 'home' ||
              isFirstTimeSetup) && (
              <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-[var(--ls-border)] bg-[var(--ls-surface-subtle)] px-5 py-3.5">
                <p className="text-xs text-[var(--ls-ink-secondary)]">
                  {isDirty ? 'You have unsaved profile changes.' : 'All saved profile details are up to date.'}
                </p>
                <div className="flex items-center gap-2">
                  {isDirty && !isFirstTimeSetup ? (
                    <button
                      type="button"
                      onClick={handleCancelEdits}
                      className="rounded-lg border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-4 py-2 text-sm font-medium text-[var(--ls-ink-secondary)] hover:bg-[var(--ls-surface-subtle)]"
                    >
                      Cancel
                    </button>
                  ) : null}
                  <button
                    type="submit"
                    disabled={isSaving}
                    aria-busy={isSaving}
                    className="rounded-lg bg-[var(--ls-brand)] px-5 py-2 text-sm font-medium text-[var(--ls-on-brand)] transition-colors hover:bg-[var(--ls-brand-hover)] disabled:opacity-50"
                  >
                    {isSaving
                      ? t('profile.saving')
                      : isFirstTimeSetup
                        ? t('profile.saveAndContinue')
                        : 'Save changes'}
                  </button>
                </div>
              </div>
            )}
          </form>

          {(activeSection === 'security' || (isFirstTimeSetup && requirePasswordSetup)) && (
            <section className="rounded-xl border border-[var(--ls-border)] bg-[var(--ls-surface)] p-6">
              <div className="border-b border-[var(--ls-divider)] pb-4">
                <h2 className="text-base font-semibold text-[var(--ls-heading)]">Security</h2>
                <p className="mt-1 text-sm text-[var(--ls-ink-secondary)]">
                  {requirePasswordSetup
                    ? 'You signed in with Google. Set a password if you also want to sign in using email and password.'
                    : 'Update your sign-in password or sign out of this browser session.'}
                </p>
              </div>

              <div className="mt-5 space-y-4">
                {passwordError ? (
                  <p role="alert" className="rounded-lg border border-[var(--ls-state-danger-border)] bg-[var(--ls-state-danger-bg)] px-3 py-2 text-xs text-[var(--ls-state-danger-fg)]">
                    {passwordError}
                  </p>
                ) : null}
                {passwordSuccess ? (
                  <p role="status" className="rounded-lg border border-[var(--ls-state-success-border)] bg-[var(--ls-state-success-bg)] px-3 py-2 text-xs text-[var(--ls-state-success-fg)]">
                    {passwordSuccess}
                  </p>
                ) : null}

                <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
                  <div>
                    <label htmlFor={passwordId} className="block text-sm font-medium text-[var(--ls-heading)]">
                      New password
                    </label>
                    <div className="relative mt-1.5">
                      <input
                        ref={passwordInputRef}
                        id={passwordId}
                        type={showPassword ? 'text' : 'password'}
                        autoComplete="new-password"
                        value={newPassword}
                        onChange={(e) => setNewPassword(e.target.value)}
                        placeholder="At least 6 characters"
                        className="w-full rounded-lg border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-3 py-2 pr-14 text-sm text-[var(--ls-heading)] focus:border-[var(--ls-brand)] focus:outline-none"
                      />
                      <button
                        type="button"
                        onClick={() => setShowPassword((prev) => !prev)}
                        className="absolute right-2 top-1/2 -translate-y-1/2 px-2 py-1 text-xs font-medium text-[var(--ls-ink-secondary)] hover:text-[var(--ls-heading)]"
                      >
                        {showPassword ? 'Hide' : 'Show'}
                      </button>
                    </div>
                  </div>
                  <div>
                    <label htmlFor={confirmPasswordId} className="block text-sm font-medium text-[var(--ls-heading)]">
                      Confirm password
                    </label>
                    <input
                      ref={confirmPasswordInputRef}
                      id={confirmPasswordId}
                      type={showPassword ? 'text' : 'password'}
                      autoComplete="new-password"
                      value={confirmPassword}
                      onChange={(e) => setConfirmPassword(e.target.value)}
                      placeholder="Re-enter password"
                      className="mt-1.5 w-full rounded-lg border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-3 py-2 text-sm text-[var(--ls-heading)] focus:border-[var(--ls-brand)] focus:outline-none"
                    />
                  </div>
                </div>

                <div className="flex flex-wrap items-center justify-between gap-3 pt-1">
                  {!isFirstTimeSetup ? (
                    <button
                      type="button"
                      disabled={passwordSaving}
                      onClick={() => void handleSavePasswordOnly()}
                      className="rounded-lg border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-4 py-2 text-sm font-medium text-[var(--ls-ink)] hover:bg-[var(--ls-surface-subtle)] disabled:opacity-50"
                    >
                      {passwordSaving ? 'Updating...' : 'Update password'}
                    </button>
                  ) : (
                    <span className="text-xs text-[var(--ls-muted)]">
                      Password saves together with your profile above.
                    </span>
                  )}
                  {onSignOut ? (
                    <button
                      type="button"
                      onClick={onSignOut}
                      className="rounded-lg border border-[var(--ls-state-danger-border)] bg-[var(--ls-surface)] px-4 py-2 text-sm font-medium text-[var(--ls-state-danger-fg)] hover:bg-[var(--ls-state-danger-bg)]"
                    >
                      Sign out
                    </button>
                  ) : null}
                </div>
              </div>
            </section>
          )}

          {activeSection === 'privacy' && !isFirstTimeSetup ? (
            <ConsentPreferencesPanel />
          ) : null}
        </div>
      </div>
    </div>
  )
}
