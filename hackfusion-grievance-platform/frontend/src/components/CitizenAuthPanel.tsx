import React, { useEffect, useState } from 'react'
import { useLocale } from '../i18n/localeContextState'
import {
  isAuthServiceAvailable,
  sendCitizenMagicLink,
  type AuthActionError,
} from '../services/authService'
import { MailIcon } from './Icons'
import { LanguageSelector } from './LanguageSelector'

interface CitizenAuthPanelProps {
  isVerifyingCallback: boolean
  callbackError: AuthActionError | null
  onClearAuthFeedback: () => void
}

export const CitizenAuthPanel: React.FC<CitizenAuthPanelProps> = ({
  isVerifyingCallback,
  callbackError,
  onClearAuthFeedback,
}) => {
  const { t, tDynamic, isGoogleTranslated, googleTranslateUnavailable } = useLocale()
  const [email, setEmail] = useState('')
  const [sentToEmail, setSentToEmail] = useState<string | null>(null)
  const [isSending, setIsSending] = useState(false)
  const [localError, setLocalError] = useState<AuthActionError | null>(null)
  const [cooldownSeconds, setCooldownSeconds] = useState(0)

  const authConfigured = isAuthServiceAvailable()
  const activeError = localError ?? callbackError

  useEffect(() => {
    if (cooldownSeconds <= 0) return
    const timer = window.setInterval(() => {
      setCooldownSeconds((prev) => (prev <= 1 ? 0 : prev - 1))
    }, 1000)
    return () => window.clearInterval(timer)
  }, [cooldownSeconds])

  const formatAuthError = (error: AuthActionError): string => {
    const vars =
      error.code === 'rate_limited'
        ? { seconds: error.cooldownSeconds ?? 60 }
        : undefined
    return tDynamic(`auth.errors.${error.code}`, vars, error.message)
  }

  const triggerMagicLink = async (targetEmail: string) => {
    onClearAuthFeedback()
    setLocalError(null)
    setIsSending(true)
    try {
      const result = await sendCitizenMagicLink(targetEmail)
      if (!result.ok) {
        setLocalError(result.error ?? null)
        if (result.error?.code === 'rate_limited' && result.error.cooldownSeconds) {
          setCooldownSeconds(result.error.cooldownSeconds)
        }
        return
      }
      setSentToEmail(result.normalizedEmail)
      setCooldownSeconds(60)
    } finally {
      setIsSending(false)
    }
  }

  const handleSubmit = async (event: React.FormEvent) => {
    event.preventDefault()
    await triggerMagicLink(email)
  }

  const renderCheckEmailPrompt = (address: string) => {
    const template = t('auth.checkEmailPrompt', { email: '__EMAIL__' })
    const [before, after = ''] = template.split('__EMAIL__')
    return (
      <>
        {before}
        <span translate="no" className="notranslate font-medium text-slate-900">
          {address}
        </span>
        {after}
      </>
    )
  }

  return (
    <div className="flex min-h-screen items-center justify-center bg-slate-50 px-4 py-12">
      <div className="w-full max-w-md space-y-6 rounded-xl border border-slate-200 bg-white p-6 shadow-xs sm:p-8">
        <div className="flex flex-wrap items-start justify-between gap-3 border-b border-slate-100 pb-5">
          <div>
            <h1
              translate="no"
              className="notranslate text-2xl font-semibold tracking-tight text-slate-900"
            >
              {t('brand.name')}
            </h1>
            <p className="mt-1 text-sm text-slate-600">{t('brand.subtitle')}</p>
          </div>
          <LanguageSelector compact />
        </div>

        {isGoogleTranslated ? (
          <p
            role="status"
            className="rounded-md border border-slate-200 bg-slate-50 px-3 py-2 text-xs text-slate-600"
          >
            {googleTranslateUnavailable
              ? t('languageSelector.googleTranslateUnavailable')
              : t('languageSelector.googleTranslateActive')}
          </p>
        ) : null}

        {isVerifyingCallback ? (
          <div aria-live="polite" className="flex items-start gap-3 py-2">
            <MailIcon className="mt-0.5 h-5 w-5 shrink-0 text-blue-700" />
            <div>
              <h2 className="text-sm font-semibold text-slate-900">
                {t('auth.verifyingTitle')}
              </h2>
              <p className="mt-1 text-sm text-slate-600">{t('auth.verifyingDescription')}</p>
            </div>
          </div>
        ) : sentToEmail ? (
          <div className="space-y-4">
            <div className="flex items-start gap-3">
              <MailIcon className="mt-0.5 h-5 w-5 shrink-0 text-blue-700" />
              <div>
                <h2 className="text-base font-semibold text-slate-900">
                  {t('auth.checkEmailTitle')}
                </h2>
                <p className="mt-1.5 text-sm leading-relaxed text-slate-600">
                  {renderCheckEmailPrompt(sentToEmail)}
                </p>
              </div>
            </div>

            {activeError ? (
              <p
                role="alert"
                className="rounded-md border border-red-200 bg-red-50 px-3 py-2 text-xs text-red-900"
              >
                {formatAuthError(activeError)}
              </p>
            ) : null}

            <div className="flex flex-wrap items-center gap-3 pt-2">
              <button
                type="button"
                disabled={isSending || cooldownSeconds > 0}
                onClick={() => void triggerMagicLink(sentToEmail)}
                className="rounded-md border border-slate-300 bg-white px-3.5 py-2 text-sm font-medium text-slate-800 hover:bg-slate-50 disabled:opacity-50"
              >
                {cooldownSeconds > 0
                  ? t('auth.resendInSeconds', { seconds: cooldownSeconds })
                  : t('auth.resendLink')}
              </button>
              <button
                type="button"
                onClick={() => {
                  setSentToEmail(null)
                  setLocalError(null)
                  onClearAuthFeedback()
                }}
                className="px-2 py-2 text-sm font-medium text-blue-700 hover:underline"
              >
                {t('auth.useDifferentEmail')}
              </button>
            </div>
          </div>
        ) : (
          <div className="space-y-4">
            <p className="text-sm leading-relaxed text-slate-600">{t('auth.intro')}</p>

            {!authConfigured ? (
              <p
                role="alert"
                className="rounded-md border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-900"
              >
                {t('auth.missingConfig')}
              </p>
            ) : null}

            {activeError ? (
              <p
                role="alert"
                className="rounded-md border border-red-200 bg-red-50 px-3 py-2 text-xs text-red-900"
              >
                {formatAuthError(activeError)}
              </p>
            ) : null}

            <form onSubmit={(e) => void handleSubmit(e)} className="space-y-4" noValidate>
              <label className="block">
                <span className="text-sm font-medium text-slate-900">
                  {t('auth.emailLabel')}
                </span>
                <input
                  type="email"
                  translate="no"
                  autoComplete="email"
                  required
                  value={email}
                  onChange={(e) => setEmail(e.target.value)}
                  placeholder={t('auth.emailPlaceholder')}
                  className="notranslate mt-1.5 w-full rounded-md border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 placeholder:text-slate-400 focus:border-blue-600 focus:outline-none focus:ring-2 focus:ring-blue-600/20"
                />
              </label>

              <button
                type="submit"
                disabled={isSending || !authConfigured}
                className="w-full rounded-md bg-blue-700 px-4 py-2.5 text-sm font-medium text-white hover:bg-blue-800 disabled:opacity-50"
              >
                {isSending ? t('auth.sendingLink') : t('auth.sendLoginLink')}
              </button>
            </form>
          </div>
        )}
      </div>
    </div>
  )
}
