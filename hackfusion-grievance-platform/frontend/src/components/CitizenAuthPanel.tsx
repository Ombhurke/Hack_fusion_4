import React, { useEffect, useId, useRef, useState } from 'react'
import { EmergencyCallButton } from '../components/EmergencyCallButton'
import { useLocale } from '../i18n/localeContextState'
import { PublicLayout } from '../layouts/PublicLayout'
import {
  isAuthServiceAvailable,
  sendCitizenMagicLink,
  type AuthActionError,
} from '../services/authService'
import { MailIcon } from './Icons'

interface CitizenAuthPanelProps {
  isVerifyingCallback: boolean
  callbackError: AuthActionError | null
  onClearAuthFeedback: () => void
  compactAuthOnly?: boolean
}

const FEATURED_SERVICES = [
  {
    slug: 'water-supply',
    title: 'Water supply',
    desc: 'No supply, leakage and low pressure',
  },
  {
    slug: 'roads-transport',
    title: 'Roads & transport',
    desc: 'Potholes and damaged roads',
  },
  {
    slug: 'sanitation',
    title: 'Sanitation',
    desc: 'Waste collection and drainage',
  },
  {
    slug: 'street-lighting',
    title: 'Street lighting',
    desc: 'Non-working public lights',
  },
  {
    slug: 'environment',
    title: 'Environment',
    desc: 'Pollution and public spaces',
  },
]

export const CitizenAuthPanel: React.FC<CitizenAuthPanelProps> = ({
  isVerifyingCallback,
  callbackError,
  onClearAuthFeedback,
  compactAuthOnly = false,
}) => {
  const { t, tDynamic, isGoogleTranslated, googleTranslateUnavailable } = useLocale()
  const [email, setEmail] = useState('')
  const [sentToEmail, setSentToEmail] = useState<string | null>(null)
  const [isSending, setIsSending] = useState(false)
  const [localError, setLocalError] = useState<AuthActionError | null>(null)
  const [cooldownSeconds, setCooldownSeconds] = useState(0)

  const emailId = useId()
  const introId = useId()
  const errorId = useId()
  const emailInputRef = useRef<HTMLInputElement | null>(null)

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
        emailInputRef.current?.focus()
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
        <span translate="no" className="notranslate font-medium text-[var(--ls-ink)]">
          {address}
        </span>
        {after}
      </>
    )
  }

  const describedByIds = [introId, activeError ? errorId : null].filter(Boolean).join(' ')

  const authCard = (
    <div className="w-full rounded-xl border border-[var(--ls-border)] bg-[var(--ls-surface)] p-6 shadow-xs sm:p-8">
      <div className="border-b border-[var(--ls-border)] pb-4">
        <h1
          translate="no"
          className="notranslate text-2xl font-bold tracking-tight text-[var(--ls-ink)]"
        >
          {t('brand.name')}
        </h1>
        <p className="mt-1 text-sm text-[var(--ls-muted)]">{t('brand.subtitle')}</p>
      </div>

      <div className="mt-5 space-y-4">
        {isGoogleTranslated ? (
          <p
            role="status"
            aria-live="polite"
            className="rounded-md border border-[var(--ls-border)] bg-[var(--ls-brand-50)] px-3 py-2 text-xs text-[var(--ls-muted)]"
          >
            {googleTranslateUnavailable
              ? t('languageSelector.googleTranslateUnavailable')
              : t('languageSelector.googleTranslateActive')}
          </p>
        ) : null}

        {isVerifyingCallback && !activeError ? (
          <div role="status" aria-live="polite" className="flex items-start gap-3 py-2">
            <MailIcon className="mt-0.5 h-5 w-5 shrink-0 text-[var(--ls-brand-700)]" />
            <div>
              <h2 className="text-sm font-semibold text-[var(--ls-ink)]">
                {t('auth.verifyingTitle')}
              </h2>
              <p className="mt-1 text-sm text-[var(--ls-muted)]">{t('auth.verifyingDescription')}</p>
            </div>
          </div>
        ) : sentToEmail ? (
          <div className="space-y-4">
            <div role="status" aria-live="polite" className="flex items-start gap-3">
              <MailIcon className="mt-0.5 h-5 w-5 shrink-0 text-[var(--ls-brand-700)]" />
              <div>
                <h2 className="text-base font-semibold text-[var(--ls-ink)]">
                  {t('auth.checkEmailTitle')}
                </h2>
                <p className="mt-1.5 text-sm leading-relaxed text-[var(--ls-muted)]">
                  {renderCheckEmailPrompt(sentToEmail)}
                </p>
              </div>
            </div>

            {activeError ? (
              <p
                id={errorId}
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
                className="rounded-lg border border-[var(--ls-border)] bg-white px-3.5 py-2 text-sm font-medium text-[var(--ls-ink)] hover:bg-[var(--ls-brand-50)] disabled:opacity-50"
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
                className="px-2 py-2 text-sm font-medium text-[var(--ls-brand-700)] hover:underline"
              >
                {t('auth.useDifferentEmail')}
              </button>
            </div>
          </div>
        ) : (
          <div className="space-y-4">
            <p id={introId} className="text-sm leading-relaxed text-[var(--ls-muted)]">
              {t('auth.intro')}
            </p>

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
                id={errorId}
                role="alert"
                className="rounded-md border border-red-200 bg-red-50 px-3 py-2 text-xs text-red-900"
              >
                {formatAuthError(activeError)}
              </p>
            ) : null}

            <form onSubmit={(e) => void handleSubmit(e)} className="space-y-4" noValidate>
              <div>
                <label
                  htmlFor={emailId}
                  className="block text-sm font-medium text-[var(--ls-ink)]"
                >
                  {t('auth.emailLabel')}{' '}
                  <span aria-hidden="true" className="text-[var(--ls-danger)]">
                    {t('common.requiredMark')}
                  </span>
                  <span className="sr-only"> ({t('common.required')})</span>
                </label>
                <input
                  ref={emailInputRef}
                  id={emailId}
                  type="email"
                  translate="no"
                  autoComplete="email"
                  required
                  aria-required="true"
                  aria-invalid={Boolean(activeError)}
                  aria-describedby={describedByIds}
                  value={email}
                  onChange={(e) => setEmail(e.target.value)}
                  placeholder={t('auth.emailPlaceholder')}
                  className="notranslate mt-1.5 w-full rounded-lg border border-[var(--ls-border)] bg-white px-3.5 py-2.5 text-sm text-[var(--ls-ink)] placeholder:text-slate-400 focus:border-[var(--ls-brand-700)] focus:outline-none"
                />
              </div>

              <button
                type="submit"
                disabled={isSending || !authConfigured}
                aria-busy={isSending}
                className="w-full rounded-lg bg-[var(--ls-brand-800)] px-4 py-2.5 text-sm font-semibold text-white hover:bg-[var(--ls-brand-700)] disabled:opacity-50"
              >
                {isSending ? t('auth.sendingLink') : t('auth.sendLoginLink')}
              </button>
            </form>
          </div>
        )}
      </div>
    </div>
  )

  if (compactAuthOnly) {
    return (
      <PublicLayout activePath="/login" showAuthActions={false}>
        <div className="mx-auto max-w-md px-4 py-12">{authCard}</div>
      </PublicLayout>
    )
  }

  return (
    <PublicLayout activePath="/" showAuthActions={false}>
      <a
        href="#main-content"
        className="sr-only focus:not-sr-only focus:fixed focus:left-4 focus:top-4 focus:z-50 focus:rounded focus:bg-[var(--ls-brand-800)] focus:px-3 focus:py-2 focus:text-xs focus:font-medium focus:text-white"
      >
        {t('nav.skipToContent')}
      </a>

      <div className="mx-auto max-w-[1360px] space-y-10 px-4 py-8 sm:px-6 lg:px-8">
        {/* Hero + Sign In Split */}
        <section className="grid grid-cols-1 gap-6 rounded-2xl border border-[var(--ls-border)] bg-gradient-to-br from-[var(--ls-brand-50)] to-[var(--ls-brand-100)] p-6 sm:p-8 lg:grid-cols-12 lg:items-center">
          <div className="space-y-4 lg:col-span-7">
            <span className="inline-flex rounded-full bg-white/80 px-3 py-1 text-xs font-semibold text-[var(--ls-brand-800)]">
              A clearer way to resolve civic issues
            </span>
            <h2 className="text-3xl font-bold tracking-tight text-[var(--ls-ink)] sm:text-4xl">
              Your voice. Better public services.
            </h2>
            <p className="max-w-xl text-base text-[var(--ls-muted)]">
              Report local problems, track progress, and stay informed as your grievance moves
              through the right department.
            </p>
            <div className="flex flex-wrap items-center gap-3 pt-1">
              <button
                type="button"
                onClick={() => emailInputRef.current?.focus()}
                className="rounded-lg bg-[var(--ls-brand-800)] px-4 py-2.5 text-sm font-semibold text-white hover:bg-[var(--ls-brand-700)]"
              >
                Report a problem
              </button>
              <a
                href="/track"
                className="rounded-lg border border-[var(--ls-border)] bg-white px-4 py-2.5 text-sm font-semibold text-[var(--ls-ink)] hover:bg-[var(--ls-brand-50)]"
              >
                Track a request
              </a>
              <EmergencyCallButton />
            </div>
            <p className="text-xs text-[var(--ls-muted)]">
              Emergency calling opens your phone dialler directly. It does not use the AI assistant.
            </p>
          </div>

          <div className="lg:col-span-5">{authCard}</div>
        </section>

        {/* What can we help with? */}
        <section className="space-y-4">
          <div className="flex flex-wrap items-end justify-between gap-2">
            <div>
              <h2 className="text-xl font-bold text-[var(--ls-ink)]">{t('landing.whatCanWeHelp')}</h2>
              <p className="text-sm text-[var(--ls-muted)]">
                Choose a service area to see the right way to report an issue.
              </p>
            </div>
            <a
              href="/services"
              className="text-sm font-semibold text-[var(--ls-brand-700)] hover:underline"
            >
              View all services &rarr;
            </a>
          </div>
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-5">
            {FEATURED_SERVICES.map((svc) => (
              <a
                key={svc.slug}
                href={`/services/${svc.slug}`}
                className="rounded-xl border border-[var(--ls-border)] bg-[var(--ls-surface)] p-4 transition-colors hover:border-[var(--ls-brand-600)]"
              >
                <h3 className="text-sm font-bold text-[var(--ls-ink)]">{svc.title}</h3>
                <p className="mt-1 text-xs text-[var(--ls-muted)]">{svc.desc}</p>
              </a>
            ))}
          </div>
        </section>

        {/* How LokSuno works */}
        <section className="space-y-4">
          <h2 className="text-xl font-bold text-[var(--ls-ink)]">{t('landing.howItWorks')}</h2>
          <div className="grid grid-cols-1 gap-4 rounded-xl border border-[var(--ls-border)] bg-[var(--ls-surface)] p-6 sm:grid-cols-2 lg:grid-cols-4">
            {[
              { n: '1', t: 'Report', d: 'Explain the issue and add evidence.' },
              { n: '2', t: 'Review', d: 'The right team receives the request.' },
              { n: '3', t: 'Track', d: 'Follow updates and actions.' },
              { n: '4', t: 'Respond', d: 'Confirm the outcome or request review.' },
            ].map((step) => (
              <div key={step.n} className="space-y-1.5 text-center">
                <span className="mx-auto flex h-8 w-8 items-center justify-center rounded-full bg-[var(--ls-brand-800)] text-xs font-bold text-white">
                  {step.n}
                </span>
                <h3 className="text-sm font-bold text-[var(--ls-ink)]">{step.t}</h3>
                <p className="text-xs text-[var(--ls-muted)]">{step.d}</p>
              </div>
            ))}
          </div>
        </section>

        {/* Assistant Intro & Public Transparency */}
        <section className="grid grid-cols-1 gap-6 lg:grid-cols-2">
          <div className="rounded-xl border border-[var(--ls-border)] bg-[var(--ls-brand-50)] p-6 space-y-3">
            <h2 className="text-lg font-bold text-[var(--ls-ink)]">{t('landing.meetAssistant')}</h2>
            <p className="text-sm text-[var(--ls-muted)]">
              Draft a structured grievance in English, Hindi, or Marathi, or sign in to use
              standard registration at any time.
            </p>
            <button
              type="button"
              onClick={() => emailInputRef.current?.focus()}
              className="rounded-lg bg-[var(--ls-brand-800)] px-4 py-2 text-sm font-semibold text-white hover:bg-[var(--ls-brand-700)]"
            >
              Sign in to start
            </button>
          </div>
          <div className="rounded-xl border border-[var(--ls-border)] bg-[var(--ls-surface)] p-6 space-y-3">
            <h2 className="text-lg font-bold text-[var(--ls-ink)]">{t('landing.publicLookup')}</h2>
            <p className="text-sm text-[var(--ls-muted)]">
              Already submitted a grievance? Look up public-safe status information by reference
              number without signing in.
            </p>
            <a
              href="/track"
              className="inline-flex rounded-lg border border-[var(--ls-border)] bg-white px-4 py-2 text-sm font-semibold text-[var(--ls-ink)] hover:bg-[var(--ls-brand-50)]"
            >
              Track a request &rarr;
            </a>
          </div>
        </section>
      </div>
    </PublicLayout>
  )
}
