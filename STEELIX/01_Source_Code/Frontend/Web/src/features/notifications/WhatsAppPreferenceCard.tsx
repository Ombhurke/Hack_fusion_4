import React, { useCallback, useEffect, useState } from 'react'
import { getCurrentAccessToken } from '../../services/authService'

const API_BASE = `${((import.meta.env.VITE_API_BASE_URL as string | undefined)?.trim() ?? '').replace(/\/+$/, '')}/api/v1`
const E164_RE = /^\+[1-9][0-9]{7,14}$/

export interface CitizenWhatsAppPreferences {
  whatsapp_e164: string | null
  whatsapp_verified: boolean
  whatsapp_opt_in: boolean
  whatsapp_opted_out_at: string | null
  preferred_language: 'en' | 'hi' | 'mr'
  milestone_events_enabled: boolean
  verification_requests_enabled: boolean
}

export interface WhatsAppVerificationStatus {
  status: 'unverified' | 'pending' | 'verified' | 'expired' | 'unavailable'
  verification_available?: boolean
  unavailable_reason?: string | null
  whatsapp_e164: string | null
  expires_at: string | null
  verified_at: string | null
  business_number: string | null
}

/** Normalize optional E.164 input by stripping spaces, dashes, and parentheses. */
export function normalizePhoneInput(raw: string): string {
  return raw.trim().replace(/[\s\-()]/g, '')
}

/** Parse FastAPI / Pydantic v2 error responses cleanly — never returns `[object Object]`. */
export function formatWhatsAppApiError(body: unknown, fallback: string): string {
  if (!body || typeof body !== 'object') return fallback
  const detail = (body as { detail?: unknown }).detail
  if (typeof detail === 'string' && detail.trim()) return detail.trim()
  if (Array.isArray(detail)) {
    const msgs = detail
      .map((item) => {
        if (typeof item === 'string') return item.trim()
        if (item && typeof item === 'object') {
          const rec = item as { msg?: unknown; loc?: unknown }
          const msg = typeof rec.msg === 'string' ? rec.msg.replace(/^Value error,\s*/i, '').trim() : ''
          const loc = Array.isArray(rec.loc)
            ? rec.loc.filter((part) => typeof part === 'string' && part !== 'body').join('.')
            : ''
          if (msg && loc) return `${loc}: ${msg}`
          if (msg) return msg
        }
        return ''
      })
      .filter(Boolean)
    if (msgs.length > 0) return msgs.join(' ')
  }
  if (detail && typeof detail === 'object') {
    const msg = (detail as { message?: unknown }).message
    if (typeof msg === 'string' && msg.trim()) return msg.trim()
  }
  return fallback
}

export const WhatsAppPreferenceCard: React.FC = () => {
  const [prefs, setPrefs] = useState<CitizenWhatsAppPreferences>({
    whatsapp_e164: null,
    whatsapp_verified: false,
    whatsapp_opt_in: false,
    whatsapp_opted_out_at: null,
    preferred_language: 'en',
    milestone_events_enabled: true,
    verification_requests_enabled: true,
  })
  const [phoneInput, setPhoneInput] = useState('')
  const [loading, setLoading] = useState(true)
  const [loadError, setLoadError] = useState<string | null>(null)
  const [saving, setSaving] = useState(false)
  const [notice, setNotice] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)

  const [verifyStatus, setVerifyStatus] = useState<WhatsAppVerificationStatus>({
    status: 'unavailable',
    verification_available: false,
    unavailable_reason: null,
    whatsapp_e164: null,
    expires_at: null,
    verified_at: null,
    business_number: null,
  })
  const [challengeCode, setChallengeCode] = useState<string | null>(null)
  const [startingVerify, setStartingVerify] = useState(false)
  const [verifyError, setVerifyError] = useState<string | null>(null)
  const [copied, setCopied] = useState(false)

  const loadPreferences = useCallback(async () => {
    setLoading(true)
    setLoadError(null)
    try {
      const token = await getCurrentAccessToken()
      if (!token) {
        setLoadError('Please sign in to load your WhatsApp preferences.')
        return
      }
      const res = await fetch(`${API_BASE}/whatsapp/preferences`, {
        headers: { Authorization: `Bearer ${token}` },
      })
      if (!res.ok) {
        const body = await res.json().catch(() => null)
        throw new Error(formatWhatsAppApiError(body, 'Could not load WhatsApp preferences.'))
      }
      const data = (await res.json()) as CitizenWhatsAppPreferences
      setPrefs(data)
      setPhoneInput(data.whatsapp_e164 ?? '')
      setVerifyStatus((prev) => ({
        ...prev,
        status: data.whatsapp_verified ? 'verified' : prev.status === 'verified' ? 'unverified' : prev.status,
        whatsapp_e164: data.whatsapp_e164,
      }))

      // Non-blocking check for pending/expired inbound verification challenge.
      try {
        const vRes = await fetch(`${API_BASE}/whatsapp/verification/status`, {
          headers: { Authorization: `Bearer ${token}` },
        })
        if (vRes.ok) {
          const vData = (await vRes.json()) as WhatsAppVerificationStatus
          setVerifyStatus(vData)
          if (vData.status === 'verified') {
            setChallengeCode(null)
            setPrefs((prev) => ({ ...prev, whatsapp_verified: true }))
          }
        }
      } catch {
        // Leave preference state intact if optional verification status endpoint is unavailable.
      }
    } catch (err) {
      setLoadError(err instanceof Error ? err.message : 'Could not load WhatsApp preferences.')
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    void loadPreferences()
  }, [loadPreferences])

  const normalizedPhone = normalizePhoneInput(phoneInput)
  const phoneInvalid = Boolean(normalizedPhone && !E164_RE.test(normalizedPhone))

  const handleSave = async (e: React.FormEvent) => {
    e.preventDefault()
    if (loading || loadError) return
    setNotice(null)
    setError(null)
    if (normalizedPhone && !E164_RE.test(normalizedPhone)) {
      setError('Enter a valid E.164 phone number including country code (e.g. +919876543210).')
      return
    }
    setSaving(true)
    try {
      const token = await getCurrentAccessToken()
      if (!token) throw new Error('Please sign in to update WhatsApp preferences.')
      const res = await fetch(`${API_BASE}/whatsapp/preferences`, {
        method: 'PUT',
        headers: {
          'Content-Type': 'application/json',
          Authorization: `Bearer ${token}`,
        },
        body: JSON.stringify({
          whatsapp_e164: normalizedPhone || null,
          whatsapp_opt_in: prefs.whatsapp_opt_in,
          preferred_language: prefs.preferred_language,
          milestone_events_enabled: prefs.milestone_events_enabled,
          verification_requests_enabled: prefs.verification_requests_enabled,
        }),
      })
      if (!res.ok) {
        const body = await res.json().catch(() => null)
        throw new Error(formatWhatsAppApiError(body, 'Could not save WhatsApp preferences.'))
      }
      const updated = (await res.json()) as CitizenWhatsAppPreferences
      const phoneChanged = updated.whatsapp_e164 !== prefs.whatsapp_e164
      setPrefs(updated)
      setPhoneInput(updated.whatsapp_e164 ?? '')
      if (phoneChanged || !updated.whatsapp_verified) {
        setChallengeCode(null)
        setVerifyStatus((prev) => ({
          ...prev,
          status: updated.whatsapp_verified ? 'verified' : 'unverified',
          whatsapp_e164: updated.whatsapp_e164,
          expires_at: null,
        }))
      }
      setNotice('Preferences saved. In-app updates remain active regardless of WhatsApp status.')
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not save WhatsApp preferences.')
    } finally {
      setSaving(false)
    }
  }

  const handleStartVerification = async () => {
    setVerifyError(null)
    setCopied(false)
    if (!normalizedPhone || !E164_RE.test(normalizedPhone)) {
      setVerifyError('Enter a valid E.164 WhatsApp number (e.g. +919876543210) before verifying.')
      return
    }
    setStartingVerify(true)
    try {
      const token = await getCurrentAccessToken()
      if (!token) throw new Error('Please sign in to verify your WhatsApp number.')
      const res = await fetch(`${API_BASE}/whatsapp/verification/start`, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          Authorization: `Bearer ${token}`,
        },
        body: JSON.stringify({ whatsapp_e164: normalizedPhone }),
      })
      if (!res.ok) {
        const body = await res.json().catch(() => null)
        throw new Error(formatWhatsAppApiError(body, 'Could not start WhatsApp verification.'))
      }
      const data = (await res.json()) as {
        status: 'pending' | 'verified' | 'unavailable'
        verification_available?: boolean
        unavailable_reason?: string | null
        whatsapp_e164: string
        verification_code: string | null
        expires_at: string | null
        business_number: string | null
        already_verified: boolean
      }
      setVerifyStatus({
        status: data.status,
        verification_available: data.verification_available ?? true,
        unavailable_reason: data.unavailable_reason ?? null,
        whatsapp_e164: data.whatsapp_e164,
        expires_at: data.expires_at,
        verified_at: null,
        business_number: data.business_number,
      })
      setChallengeCode(data.verification_code)
      if (data.already_verified) {
        setPrefs((prev) => ({
          ...prev,
          whatsapp_e164: data.whatsapp_e164,
          whatsapp_verified: true,
        }))
      }
    } catch (err) {
      setVerifyError(err instanceof Error ? err.message : 'Could not start WhatsApp verification.')
    } finally {
      setStartingVerify(false)
    }
  }

  const handleCopyCode = async () => {
    if (!challengeCode) return
    try {
      await navigator.clipboard.writeText(challengeCode)
      setCopied(true)
    } catch {
      setCopied(false)
    }
  }

  const effectiveBadge: 'verified' | 'pending' | 'expired' | 'unverified' | 'unavailable' =
    prefs.whatsapp_verified
      ? 'verified'
      : verifyStatus.status === 'unavailable' || verifyStatus.verification_available === false
        ? 'unavailable'
        : verifyStatus.status

  const badgeStyle =
    effectiveBadge === 'verified'
      ? 'border-[var(--ls-state-success-border)] bg-[var(--ls-state-success-bg)] text-[var(--ls-state-success-fg)]'
      : effectiveBadge === 'pending'
        ? 'border-[var(--ls-state-info-border)] bg-[var(--ls-state-info-bg)] text-[var(--ls-state-info-fg)]'
        : effectiveBadge === 'expired'
          ? 'border-[var(--ls-state-warning-border)] bg-[var(--ls-state-warning-bg)] text-[var(--ls-state-warning-fg)]'
          : 'border-[var(--ls-border)] bg-[var(--ls-surface-subtle)] text-[var(--ls-ink-secondary)]'

  const badgeLabel =
    effectiveBadge === 'verified'
      ? 'Verified'
      : effectiveBadge === 'pending'
        ? 'Pending'
        : effectiveBadge === 'expired'
          ? 'Expired'
          : effectiveBadge === 'unavailable'
            ? 'Unavailable'
            : 'Unverified'

  return (
    <form
      onSubmit={handleSave}
      className="rounded-lg border border-[var(--ls-border)] bg-[var(--ls-surface)] p-5 text-[var(--ls-heading)]"
    >
      <div className="mb-4 flex items-center justify-between gap-3">
        <div>
          <h3 className="text-sm font-semibold text-[var(--ls-heading)]">WhatsApp Updates & Verification</h3>
          <p className="mt-0.5 text-xs text-[var(--ls-ink-secondary)]">
            Optional E.164 number for case milestone updates and YES/NO resolution checks.
          </p>
        </div>
        <span className={`rounded border px-2 py-0.5 text-xs font-medium ${badgeStyle}`}>
          {badgeLabel}
        </span>
      </div>

      {loading ? (
        <p className="py-4 text-xs text-[var(--ls-muted)]">Loading WhatsApp preferences…</p>
      ) : loadError ? (
        <div
          role="alert"
          className="rounded border border-[var(--ls-state-danger-border)] bg-[var(--ls-state-danger-bg)] p-3 text-xs text-[var(--ls-state-danger-fg)]"
        >
          <p>{loadError}</p>
          <button
            type="button"
            onClick={() => void loadPreferences()}
            className="mt-2 rounded border border-[var(--ls-state-danger-border)] bg-[var(--ls-surface)] px-3 py-1 text-xs font-medium text-[var(--ls-state-danger-fg)] hover:bg-[var(--ls-state-danger-bg)]"
          >
            Retry
          </button>
        </div>
      ) : (
        <>
          <div className="grid gap-4 sm:grid-cols-2">
            <label className="block">
              <span className="mb-1 block text-xs font-medium text-[var(--ls-ink-secondary)]">
                WhatsApp number (E.164)
              </span>
              <input
                type="tel"
                value={phoneInput}
                onChange={(e) => {
                  setPhoneInput(e.target.value)
                  if (error) setError(null)
                }}
                placeholder="+919876543210"
                aria-invalid={phoneInvalid}
                className={`w-full rounded border bg-[var(--ls-surface)] px-3 py-2 text-sm text-[var(--ls-heading)] focus:outline-none ${
                  phoneInvalid
                    ? 'border-[var(--ls-state-danger-border)] focus:border-[var(--ls-state-danger-fg)]'
                    : 'border-[var(--ls-border-strong)] focus:border-[var(--ls-focus-ring)]'
                }`}
              />
              {phoneInvalid ? (
                <span className="mt-1 block text-[11px] text-[var(--ls-state-danger-fg)]">
                  Use international E.164 format (e.g. +919876543210).
                </span>
              ) : (
                <span className="mt-1 block text-[11px] text-[var(--ls-muted)]">
                  Changing or clearing your number resets verification and notification consent.
                </span>
              )}
            </label>

            <label className="block">
              <span className="mb-1 block text-xs font-medium text-[var(--ls-ink-secondary)]">Message language</span>
              <select
                value={prefs.preferred_language}
                onChange={(e) =>
                  setPrefs((p) => ({
                    ...p,
                    preferred_language: e.target.value as 'en' | 'hi' | 'mr',
                  }))
                }
                className="w-full rounded border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-3 py-2 text-sm text-[var(--ls-heading)] focus:border-[var(--ls-focus-ring)] focus:outline-none"
              >
                <option value="en">English</option>
                <option value="mr">Marathi</option>
                <option value="hi">Hindi</option>
              </select>
            </label>
          </div>

          <div className="mt-4 rounded border border-[var(--ls-border)] bg-[var(--ls-surface-subtle)] p-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div>
                <p className="text-xs font-medium text-[var(--ls-ink)]">Phone ownership verification</p>
                <p className="mt-0.5 text-[11px] text-[var(--ls-ink-secondary)]">
                  Verify by sending a one-time code from your WhatsApp number (separate from notification opt-in).
                </p>
              </div>
              <div className="flex items-center gap-2">
                {effectiveBadge === 'pending' ? (
                  <button
                    type="button"
                    onClick={() => void loadPreferences()}
                    className="rounded border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-3 py-1.5 text-xs font-medium text-[var(--ls-ink-secondary)] hover:bg-[var(--ls-surface-subtle)]"
                  >
                    Refresh status
                  </button>
                ) : null}
                {effectiveBadge !== 'verified' && effectiveBadge !== 'unavailable' ? (
                  <button
                    type="button"
                    onClick={() => void handleStartVerification()}
                    disabled={startingVerify || phoneInvalid || !normalizedPhone}
                    className="rounded border border-[var(--ls-focus-ring)] bg-[var(--ls-surface)] px-3 py-1.5 text-xs font-medium text-[var(--ls-focus-ring)] hover:bg-[var(--ls-surface-subtle)] disabled:opacity-50"
                  >
                    {startingVerify ? 'Generating...' : 'Verify via WhatsApp'}
                  </button>
                ) : null}
              </div>
            </div>

            {challengeCode ? (
              <div className="mt-3 rounded border border-[var(--ls-state-info-border)] bg-[var(--ls-surface)] p-3 text-xs text-[var(--ls-ink)]">
                <p className="text-[11px] text-[var(--ls-ink-secondary)]">
                  Send this exact code from <strong>{verifyStatus.whatsapp_e164 ?? normalizedPhone}</strong>
                  {verifyStatus.business_number ? (
                    <>
                      {' '}
                      to <strong>{verifyStatus.business_number}</strong>
                    </>
                  ) : (
                    ' to the LokSuno WhatsApp business number'
                  )}
                  :
                </p>
                <div className="mt-2 flex flex-wrap items-center gap-2">
                  <code className="rounded border border-[var(--ls-border)] bg-[var(--ls-surface-subtle)] px-2.5 py-1 font-mono text-sm font-semibold tracking-wide text-[var(--ls-heading)]">
                    {challengeCode}
                  </code>
                  <button
                    type="button"
                    onClick={() => void handleCopyCode()}
                    className="rounded border border-[var(--ls-border-strong)] bg-[var(--ls-surface)] px-2.5 py-1 text-[11px] font-medium text-[var(--ls-ink-secondary)] hover:bg-[var(--ls-surface-subtle)]"
                  >
                    {copied ? 'Copied' : 'Copy code'}
                  </button>
                </div>
                {verifyStatus.expires_at ? (
                  <p className="mt-1.5 text-[11px] text-[var(--ls-muted)]">
                    Expires at {new Date(verifyStatus.expires_at).toLocaleTimeString()}. Single use only.
                  </p>
                ) : null}
              </div>
            ) : effectiveBadge === 'pending' && verifyStatus.expires_at ? (
              <p className="mt-2 text-[11px] text-[var(--ls-state-info-fg)]">
                Verification pending until {new Date(verifyStatus.expires_at).toLocaleTimeString()}. Send your code from WhatsApp, then refresh status.
              </p>
            ) : effectiveBadge === 'expired' ? (
              <p className="mt-2 text-[11px] text-[var(--ls-state-warning-fg)]">
                Previous verification code expired. Click Verify via WhatsApp to generate a new code.
              </p>
            ) : effectiveBadge === 'unavailable' ? (
              <p className="mt-2 text-[11px] text-[var(--ls-ink-secondary)]">
                {verifyStatus.unavailable_reason ||
                  'WhatsApp ownership verification is not enabled yet. You can still save preferences or use SMS OTP where available.'}
              </p>
            ) : effectiveBadge === 'verified' ? (
              <p className="mt-2 text-[11px] text-[var(--ls-state-success-fg)]">
                Ownership verified for {prefs.whatsapp_e164}. Opt-in below controls whether messages are sent.
              </p>
            ) : null}

            {verifyError ? <p className="mt-2 text-xs text-[var(--ls-state-danger-fg)]">{verifyError}</p> : null}
          </div>

          <div className="mt-4 space-y-2 border-t border-[var(--ls-divider)] pt-3">
            <label className="flex items-center gap-2 text-xs text-[var(--ls-ink-secondary)]">
              <input
                type="checkbox"
                checked={prefs.whatsapp_opt_in}
                onChange={(e) => setPrefs((p) => ({ ...p, whatsapp_opt_in: e.target.checked }))}
              />
              Opt in to WhatsApp notifications (you can withdraw consent anytime)
            </label>
            <label className="flex items-center gap-2 text-xs text-[var(--ls-ink-secondary)]">
              <input
                type="checkbox"
                checked={prefs.milestone_events_enabled}
                onChange={(e) =>
                  setPrefs((p) => ({ ...p, milestone_events_enabled: e.target.checked }))
                }
              />
              Receive milestone updates (assigned, work started, escalated, resolved, reopened)
            </label>
            <label className="flex items-center gap-2 text-xs text-[var(--ls-ink-secondary)]">
              <input
                type="checkbox"
                checked={prefs.verification_requests_enabled}
                onChange={(e) =>
                  setPrefs((p) => ({ ...p, verification_requests_enabled: e.target.checked }))
                }
              />
              Receive YES/NO resolution verification requests
            </label>
          </div>

          {notice ? <p className="mt-3 text-xs text-[var(--ls-state-success-fg)]">{notice}</p> : null}
          {error ? <p className="mt-3 text-xs text-[var(--ls-state-danger-fg)]">{error}</p> : null}

          <div className="mt-4 flex justify-end">
            <button
              type="submit"
              disabled={saving || phoneInvalid}
              className="rounded-[var(--ls-radius-button)] bg-[var(--ls-brand)] px-4 py-2 text-xs font-medium text-[var(--ls-on-brand)] transition-colors hover:bg-[var(--ls-brand-hover)] disabled:opacity-50"
            >
              {saving ? 'Saving...' : 'Save Preferences'}
            </button>
          </div>
        </>
      )}
    </form>
  )
}
