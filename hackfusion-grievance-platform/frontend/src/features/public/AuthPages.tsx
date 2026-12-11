import React, { useEffect, useRef, useState } from 'react'
import './auth-theme.css'
import { AccessibilityDialog } from '../../components/AccessibilityDialog'
import { LanguageSelector } from '../../components/LanguageSelector'
import {
  classifyRoleLookupError,
  resolveAuthenticatedPortalRole,
} from '../../services/roleResolution'
import { validateSafeReturnPath } from '../../routes/routeRegistry'
import {
  processAuthCallbackAndRestoreSession,
  signInWithEmailPassword,
  signInWithGoogle,
  signUpWithEmailPassword,
  subscribeCitizenAuthState,
} from '../../services/authService'
export { CitizenRegisterPage, EmailConfirmPage, ForgotPasswordPage } from './RegisterAndRecoveryPages'

export interface CitizenLoginPageProps {
  onRedirect?: (path: string) => void
  initialMode?: 'citizen' | 'officer'
  returnTo?: string
}

const FALCON_VIDEO_URL =
  'https://d8j0ntlcm91z4.cloudfront.net/user_38xzZboKViGWJOttwIXH07lWA1P/hf_20260813_052122_e77a27e6-17f1-4794-889b-3ceaa0e9e8cb.mp4'

export const CitizenLoginPage: React.FC<CitizenLoginPageProps> = ({
  onRedirect,
  returnTo,
}) => {
  const [isSignUp, setIsSignUp] = useState(false)
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [showPassword, setShowPassword] = useState(false)
  const [submitting, setSubmitting] = useState(false)
  const [googleSubmitting, setGoogleSubmitting] = useState(false)
  const [errorMsg, setErrorMsg] = useState<string | null>(null)
  const [infoMsg, setInfoMsg] = useState<string | null>(null)
  const manualSubmitInFlightRef = useRef(false)
  const stageRef = useRef<HTMLDivElement | null>(null)

  const navigateToDashboard = (path: string) => {
    if (onRedirect) {
      onRedirect(path)
    } else if (typeof window !== 'undefined') {
      window.location.assign(path)
    }
  }

  const resolvePostLoginRoute = async (): Promise<string | null> => {
    try {
      const role = await resolveAuthenticatedPortalRole()
      const searchCandidate =
        typeof window !== 'undefined'
          ? new URLSearchParams(window.location.search).get('returnTo')
          : null
      const safeReturn = validateSafeReturnPath(returnTo ?? searchCandidate, role)
      if (safeReturn) {
        return safeReturn
      }
      if (role === 'admin') return '/admin'
      if (role === 'officer') return '/officer'
      return '/portal'
    } catch (err) {
      const classified = classifyRoleLookupError(err)
      setErrorMsg(
        `${classified.message} Please try signing in again instead of assuming citizen access.`,
      )
      return null
    }
  }

  useEffect(() => {
    let active = true

    const redirectAuthenticatedUser = async () => {
      const target = await resolvePostLoginRoute()
      if (!active || !target) return
      navigateToDashboard(target)
    }

    void processAuthCallbackAndRestoreSession().then((res) => {
      if (!active) return
      if (res.error) {
        setErrorMsg(res.error.message)
      }
      if (res.session?.isAuthenticated) {
        void redirectAuthenticatedUser()
      }
    })

    const unsubscribe = subscribeCitizenAuthState((nextSession) => {
      if (!active || manualSubmitInFlightRef.current) return
      if (nextSession?.isAuthenticated) {
        void redirectAuthenticatedUser()
      }
    })

    return () => {
      active = false
      unsubscribe()
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault()
    setErrorMsg(null)
    setInfoMsg(null)

    if (!email.trim() || !password) {
      setErrorMsg('Please enter both your email address and password.')
      return
    }

    manualSubmitInFlightRef.current = true
    setSubmitting(true)
    try {
      if (isSignUp) {
        const res = await signUpWithEmailPassword(email, password)
        if (res.error) {
          setErrorMsg(res.error.message)
          return
        }
        if (res.needsConfirmation) {
          setInfoMsg('Account created. If email confirmation is enabled, check your inbox or sign in now.')
          setIsSignUp(false)
          return
        }
        if (res.session?.isAuthenticated) {
          const target = await resolvePostLoginRoute()
          if (target) {
            navigateToDashboard(target)
          }
        }
        return
      }

      const { session, error } = await signInWithEmailPassword(email, password)
      if (error || !session) {
        setErrorMsg(error?.message ?? 'Invalid email or password.')
        return
      }

      const target = await resolvePostLoginRoute()
      if (target) {
        navigateToDashboard(target)
      }
    } finally {
      manualSubmitInFlightRef.current = false
      setSubmitting(false)
    }
  }

  const handleGoogleLogin = async () => {
    setErrorMsg(null)
    setInfoMsg(null)
    setGoogleSubmitting(true)
    try {
      const res = await signInWithGoogle()
      if (!res.ok) {
        setErrorMsg(res.error?.message ?? 'Unable to start Google sign-in.')
      }
    } finally {
      setGoogleSubmitting(false)
    }
  }

  useEffect(() => {
    const stage = stageRef.current
    if (!stage || typeof window === 'undefined') return

    document.body.classList.add('auth-signal-body')

    const photo = stage.querySelector<HTMLElement>('.photo')
    const pane = stage.querySelector<HTMLElement>('.pane')
    const card = stage.querySelector<HTMLElement>('#card')
    const cardIn = stage.querySelector<HTMLElement>('#cardIn')
    const hero = stage.querySelector<HTMLElement>('#hero')
    const hl1 = stage.querySelector<HTMLElement>('#hl1')
    const hl2 = stage.querySelector<HTMLElement>('#hl2')
    const hlWrap = stage.querySelector<HTMLElement>('.hl-wrap')

    const REF_W = 1464
    const PANE_W = 628
    const CARD_W = 613
    const CONTENT_H = 697
    const IMG_W = 1177
    const IMG_H = 1336
    const IMG_REF_SCALE = 836 / 1177
    const PANE_RATIO = PANE_W / REF_W
    const HERO_W = 681
    const REF_CARD_ASPECT = 692 / 855
    const RAMP_HI = 1280
    const RAMP_LO = 1000
    const PHOTO_MIN = 0.42
    const RAMP_LO2 = 820
    const PHOTO_MIN2 = 0.36

    const TP: Record<string, number> = {
      pad: 0.1076,
      h1Top: 0.08656,
      h1Fs: 0.06839,
      subTop: 0.17368,
      subFs: 0.0309,
      emTop: 0.25435,
      emH: 0.10257,
      emR: 0.0202,
      ephFs: 0.02702,
      ephPad: 0.0332,
      pwTop: 0.36851,
      pwH: 0.10839,
      btnTop: 0.50435,
      btnH: 0.10981,
      btnFs: 0.0275,
      arrow: 0.026,
      btnGap: 0.02,
      divTop: 0.68222,
      orFs: 0.02245,
      orPad: 0.051,
      divH: 0.0026,
      gTop: 0.76445,
      gH: 0.09966,
      gIcon: 0.032,
      gtFs: 0.03205,
      gGap: 0.026,
      btTop: 0.89668,
      btFs: 0.02876,
      heroFs: 0.1058,
      badgeH: 0.0742,
      heroLh: 1.1246,
      heroBot: 0.06493,
      heroGap: -0.30423,
      heroSide: 0.0525,
    }

    const mqLandscape =
      typeof window.matchMedia === 'function'
        ? window.matchMedia('(min-width:700px) and (min-aspect-ratio:51/50)')
        : null
    const mqPortrait =
      typeof window.matchMedia === 'function'
        ? window.matchMedia('(min-width:700px) and (max-aspect-ratio:51/50)')
        : null

    let currentMode = ''
    const clearInline = () => {
      if (photo) photo.style.cssText = ''
      if (pane) pane.style.cssText = ''
      if (card) card.style.cssText = ''
      if (cardIn) cardIn.style.cssText = ''
      if (hero) hero.style.cssText = ''
    }

    const setMode = (mode: string) => {
      if (mode !== currentMode) {
        clearInline()
        currentMode = mode
      }
      document.body.classList.toggle('tabport', mode === 'tabport')
      document.body.classList.toggle('stacked', mode === 'phone')
    }

    const photoRatio = (vw: number) => {
      const base = 1 - PANE_RATIO
      if (vw >= RAMP_HI) return base
      if (vw >= RAMP_LO) {
        const t = (RAMP_HI - vw) / (RAMP_HI - RAMP_LO)
        return base - t * (base - PHOTO_MIN)
      }
      const t2 = Math.min(1, (RAMP_LO - vw) / (RAMP_LO - RAMP_LO2))
      return PHOTO_MIN - t2 * (PHOTO_MIN - PHOTO_MIN2)
    }

    const placeCard = (paneW: number, vh: number) => {
      if (!card || !cardIn) return
      const cs = Math.min(paneW / PANE_W, vh / CONTENT_H)
      const gapL = 1 * cs
      const mT = 14 * cs
      const mB = 13 * cs
      const mR = 14 * cs
      const cw = Math.max(CARD_W * cs, paneW - gapL - mR)
      const ch = vh - mT - mB
      card.style.left = `${gapL}px`
      card.style.top = `${mT}px`
      card.style.width = `${cw}px`
      card.style.height = `${ch}px`
      card.style.borderRadius = `${26 * cs}px`
      card.style.borderWidth = `${Math.max(1, cs)}px`
      cardIn.style.transform = `translate(${(cw - CARD_W * cs) / 2}px,0) scale(${cs})`
      document.documentElement.style.setProperty('--cs', String(cs))
    }

    const seatHero = (photoW: number, bandH: number) => {
      if (!hero) return
      const imgScale = Math.max(photoW / IMG_W, bandH / IMG_H)
      const s = Math.min(imgScale / IMG_REF_SCALE, (photoW * 0.92) / HERO_W)
      hero.style.transform = `scale(${s})`
      hero.style.bottom = '0'
    }

    const headlineMeasure = () => {
      if (!hl1) return 0
      const cs = window.getComputedStyle(hl1)
      const span = document.createElement('span')
      span.style.cssText =
        'position:fixed;left:-9999px;top:-9999px;visibility:hidden;white-space:nowrap;'
      span.style.fontFamily = cs.fontFamily
      span.style.fontSize = cs.fontSize
      span.style.fontWeight = cs.fontWeight
      span.style.letterSpacing = cs.letterSpacing
      span.style.wordSpacing = cs.wordSpacing
      span.style.fontVariationSettings = cs.fontVariationSettings
      span.textContent = `${hl1.textContent ?? ''} ${hl2?.textContent ?? ''}`
      document.body.appendChild(span)
      const w = span.getBoundingClientRect().width
      document.body.removeChild(span)
      return w
    }

    const layout = () => {
      const vw = window.innerWidth
      const vh = window.innerHeight
      if (vw < 700) {
        setMode('phone')
        return
      }
      if (mqPortrait && mqPortrait.matches && !(mqLandscape && mqLandscape.matches)) {
        setMode('tabport')
        const band = Math.round(vh * 0.425)
        const side = Math.round(vw * TP.heroSide)
        const foot = Math.round(vh * 0.0297)
        const cardW = vw - side * 2
        const cardH = vh - band - foot
        const S = Math.min(cardH, cardW * REF_CARD_ASPECT)
        const rootStyle = document.documentElement.style
        rootStyle.setProperty('--band-h', `${band}px`)
        rootStyle.setProperty('--badge-k', String((band * TP.badgeH) / 37))
        rootStyle.setProperty('--tp-hero-side', `${side}px`)
        rootStyle.setProperty('--tp-hero-b', `${Math.round(band * TP.heroBot)}px`)
        rootStyle.setProperty('--tp-hero-gap', `${Math.round(band * TP.heroGap)}px`)
        rootStyle.setProperty('--tp-hero-fs', `${band * TP.heroFs}px`)
        rootStyle.setProperty('--tp-hero-lh', String(TP.heroLh))
        for (const key of Object.keys(TP)) {
          if (key.startsWith('hero') || key === 'badgeH') continue
          const kebab = key.replace(/([A-Z])/g, '-$1').toLowerCase()
          const base =
            key === 'pad' || key === 'orPad'
              ? cardW
              : key.endsWith('Top') || key.endsWith('H')
                ? cardH
                : S
          rootStyle.setProperty(`--tp-${kebab}`, `${base * TP[key]}px`)
        }
        if (card) {
          card.style.left = `${side}px`
          card.style.top = '0px'
          card.style.width = `${cardW}px`
          card.style.height = `${cardH}px`
        }
        if (hlWrap) {
          const m = headlineMeasure()
          if (m > 0) {
            rootStyle.setProperty('--tp-hl-measure', `${Math.round(m * 0.61)}px`)
          }
        }
        return
      }

      setMode('land')
      const pr = photoRatio(vw)
      const photoW = vw * pr
      const paneW = vw - photoW
      if (photo) photo.style.width = `${pr * 100}%`
      if (pane) pane.style.left = `${pr * 100}%`
      placeCard(paneW, vh)
      seatHero(photoW, vh)
    }

    layout()
    window.addEventListener('resize', layout, { passive: true })
    window.addEventListener('orientationchange', layout)
    mqLandscape?.addEventListener?.('change', layout)
    mqPortrait?.addEventListener?.('change', layout)

    const fontsReady = document.fonts?.ready ?? Promise.resolve()
    void fontsReady.then(layout)

    // One-shot WAAPI entrance animation
    const reducedMotion =
      typeof window.matchMedia === 'function' &&
      window.matchMedia('(prefers-reduced-motion: reduce)').matches

    const animations: Animation[] = []
    let cancelled = false

    const releaseEntrance = () => {
      document.documentElement.classList.remove('entry-pending')
      const win = window as unknown as { __entryFallback?: number }
      if (win.__entryFallback) {
        clearTimeout(win.__entryFallback)
        delete win.__entryFallback
      }
    }

    if (reducedMotion || typeof Element.prototype.animate !== 'function') {
      releaseEntrance()
    } else {
      document.documentElement.classList.add('entry-pending')
      const win = window as unknown as { __entryFallback?: number }
      win.__entryFallback = window.setTimeout(releaseEntrance, 3500)

      const ease = 'cubic-bezier(.16,1,.3,1)'
      const softEase = 'cubic-bezier(.22,1,.36,1)'
      const compact =
        typeof window.matchMedia === 'function' &&
        window.matchMedia('(max-width:699px)').matches

      const steps: Array<{
        sel: string
        delay: number
        duration: number
        easing: string
        from: Keyframe
        to: Keyframe
      }> = [
        {
          sel: '.card',
          delay: 40,
          duration: 820,
          easing: ease,
          from: {
            opacity: 0,
            transform: compact ? 'translateY(14px)' : 'translateY(12px) scale(.988)',
          },
          to: { opacity: 1, transform: 'none' },
        },
        {
          sel: '.badge',
          delay: 120,
          duration: 480,
          easing: softEase,
          from: { opacity: 0, transform: 'translateY(8px)' },
          to: { opacity: 1, transform: 'none' },
        },
        {
          sel: '#hl1',
          delay: 240,
          duration: 760,
          easing: ease,
          from: {
            opacity: 0,
            transform: compact ? 'translateY(12px)' : 'translateY(16px)',
            clipPath: 'inset(100% 0 0 0)',
          },
          to: { opacity: 1, transform: 'none', clipPath: 'inset(0 0 0 0)' },
        },
        {
          sel: '#hl2',
          delay: 330,
          duration: 760,
          easing: ease,
          from: {
            opacity: 0,
            transform: compact ? 'translateY(12px)' : 'translateY(16px)',
            clipPath: 'inset(100% 0 0 0)',
          },
          to: { opacity: 1, transform: 'none', clipPath: 'inset(0 0 0 0)' },
        },
        {
          sel: '#h1',
          delay: 470,
          duration: 620,
          easing: ease,
          from: { opacity: 0, transform: 'translateY(10px)' },
          to: { opacity: 1, transform: 'none' },
        },
        {
          sel: '#sub',
          delay: 570,
          duration: 560,
          easing: ease,
          from: { opacity: 0, transform: 'translateY(10px)' },
          to: { opacity: 1, transform: 'none' },
        },
        {
          sel: '#email',
          delay: 720,
          duration: 520,
          easing: softEase,
          from: { opacity: 0, transform: 'translateY(8px)' },
          to: { opacity: 1, transform: 'none' },
        },
        {
          sel: '#pw',
          delay: 790,
          duration: 520,
          easing: softEase,
          from: { opacity: 0, transform: 'translateY(8px)' },
          to: { opacity: 1, transform: 'none' },
        },
        {
          sel: '#loginBtn',
          delay: 930,
          duration: 560,
          easing: ease,
          from: { opacity: 0, transform: 'translateY(8px)' },
          to: { opacity: 1, transform: 'none' },
        },
        {
          sel: '.divider',
          delay: 1060,
          duration: 440,
          easing: softEase,
          from: { opacity: 0, transform: 'translateY(6px)' },
          to: { opacity: 1, transform: 'none' },
        },
        {
          sel: '#gBtn',
          delay: 1150,
          duration: 540,
          easing: ease,
          from: { opacity: 0, transform: 'translateY(8px)' },
          to: { opacity: 1, transform: 'none' },
        },
        {
          sel: '#bottom',
          delay: 1260,
          duration: 500,
          easing: softEase,
          from: { opacity: 0, transform: 'translateY(6px)' },
          to: { opacity: 1, transform: 'none' },
        },
      ]

      void Promise.race([fontsReady, new Promise((r) => setTimeout(r, 650))]).then(() => {
        if (cancelled) return
        requestAnimationFrame(() => {
          if (cancelled) return
          requestAnimationFrame(() => {
            if (cancelled) return
            for (const step of steps) {
              const el = stage.querySelector<HTMLElement>(step.sel)
              if (!el) continue
              const anim = el.animate([step.from, step.to], {
                delay: step.delay,
                duration: step.duration,
                easing: step.easing,
                fill: 'both',
              })
              animations.push(anim)
            }
            document.documentElement.classList.remove('entry-pending')
            void Promise.allSettled(animations.map((a) => a.finished)).then(() => {
              for (const a of animations) {
                try {
                  a.cancel()
                } catch {
                  // ignore
                }
              }
              animations.length = 0
              releaseEntrance()
            })
          })
        })
      })
    }

    return () => {
      cancelled = true
      for (const a of animations) {
        try {
          a.cancel()
        } catch {
          // ignore
        }
      }
      releaseEntrance()
      window.removeEventListener('resize', layout)
      window.removeEventListener('orientationchange', layout)
      mqLandscape?.removeEventListener?.('change', layout)
      mqPortrait?.removeEventListener?.('change', layout)
      document.body.classList.remove('auth-signal-body', 'tabport', 'stacked')
    }
  }, [])

  return (
    <div ref={stageRef} className="auth-signal-stage">
      <section className="photo">
        <video
          className="photo-img photo-img--tall"
          autoPlay
          muted
          loop
          playsInline
          preload="auto"
          aria-label="Peregrine falcon in high-speed dive"
        >
          <source src={FALCON_VIDEO_URL} type="video/mp4" />
        </video>
        <video
          className="photo-img photo-img--wide"
          aria-hidden="true"
          autoPlay
          muted
          loop
          playsInline
          preload="auto"
        >
          <source src={FALCON_VIDEO_URL} type="video/mp4" />
        </video>
        <div className="scrim" />
        <div className="hero" id="hero">
          <div className="badge">
            <svg
              className="badge-icon"
              viewBox="0 0 582 557"
              fill="none"
              aria-hidden="true"
            >
              <path
                fill="#fff"
                fillRule="evenodd"
                d="M449.0 0.0 435.0 0.0 415.0 10.0 200.0 249.0 187.0 276.0 189.0 299.0 212.0 326.0 232.0 332.0 289.0 334.0 289.0 516.0 301.0 543.0 324.0 556.0 346.0 556.0 374.0 536.0 573.0 311.0 582.0 288.0 579.0 264.0 559.0 240.0 539.0 233.0 478.0 230.0 478.0 32.0 470.0 13.0ZM442.0 38.0 446.0 250.0 466.0 267.0 540.0 270.0 547.0 285.0 341.0 520.0 332.0 522.0 324.0 514.0 321.0 314.0 307.0 300.0 295.0 297.0 233.0 297.0 224.0 291.0 221.0 282.0ZM1.0 67.0 4.0 81.0 17.0 90.0 216.0 90.0 223.0 87.0 232.0 74.0 228.0 57.0 215.0 49.0 18.0 49.0 5.0 57.0ZM0.0 285.0 4.0 300.0 17.0 308.0 105.0 308.0 118.0 299.0 121.0 291.0 119.0 278.0 111.0 270.0 103.0 267.0 17.0 267.0 4.0 275.0ZM1.0 495.0 4.0 511.0 10.0 517.0 23.0 520.0 179.0 520.0 191.0 516.0 200.0 500.0 196.0 488.0 182.0 479.0 18.0 479.0 9.0 483.0Z"
              />
            </svg>
            <span id="badgeTxt">Built for transparent governance</span>
          </div>
          <div className="hl-wrap">
            <span className="hl" id="hl1">
              From Grievance to Action
            </span>
            <span className="hl" id="hl2">
              Instantly
            </span>
          </div>
        </div>
      </section>

      <section className="pane">
        <div className="card" id="card">
          <div className="card-in" id="cardIn">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <a href="/" className="auth-back-link">
                <span aria-hidden="true">&larr;</span> Back to Home
              </a>
              <div className="flex items-center gap-2">
                <LanguageSelector compact />
                <AccessibilityDialog />
              </div>
            </div>

            <h1 className="col center" id="h1">
              {isSignUp ? 'Create Citizen Account' : 'Citizen Sign In'}
            </h1>
            <p className="col center" id="sub">
              <b>{isSignUp ? 'Sign up' : 'Log in'}</b> to continue tracking your civic grievances.
            </p>

            {errorMsg && (
              <div role="alert" className="auth-alert auth-alert--error">
                {errorMsg}
              </div>
            )}

            {infoMsg && (
              <div role="status" className="auth-alert auth-alert--info">
                {infoMsg}
              </div>
            )}

            <form onSubmit={handleSubmit} noValidate>
              <div className="field" id="email">
                <input
                  id="auth-email"
                  type="email"
                  autoComplete="email"
                  aria-label="Email address"
                  required
                  value={email}
                  onChange={(e) => setEmail(e.target.value)}
                  placeholder="Eg. johndoe@gmail.com"
                />
              </div>

              <div className="field" id="pw">
                <input
                  id="auth-password"
                  type={showPassword ? 'text' : 'password'}
                  autoComplete={isSignUp ? 'new-password' : 'current-password'}
                  aria-label="Password"
                  required
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  placeholder="Password"
                />
                <button
                  type="button"
                  onClick={() => setShowPassword((prev) => !prev)}
                  className="pw-toggle"
                >
                  {showPassword ? 'Hide' : 'Show'}
                </button>
              </div>

              <button
                id="loginBtn"
                type="submit"
                disabled={submitting || googleSubmitting}
              >
                <span>
                  {submitting
                    ? 'Please wait...'
                    : isSignUp
                      ? 'Create Citizen Account'
                      : 'Sign In'}
                </span>
                <svg viewBox="0 0 22 22" fill="none" aria-hidden="true">
                  <path
                    d="M3 11h15.4M11 3.3l7.7 7.7-7.7 7.7"
                    stroke="#fff"
                    strokeWidth="2.6"
                    strokeLinecap="round"
                    strokeLinejoin="round"
                  />
                </svg>
              </button>
            </form>

            <div className="divider">
              <i />
              <b>OR</b>
              <i />
            </div>

            <button
              id="gBtn"
              type="button"
              disabled={googleSubmitting || submitting}
              onClick={() => void handleGoogleLogin()}
            >
              <svg viewBox="0 0 48 48" aria-hidden="true">
                <path
                  fill="#EA4335"
                  d="M24 9.5c3.54 0 6.71 1.22 9.21 3.6l6.85-6.85C35.9 2.38 30.47 0 24 0 14.62 0 6.51 5.38 2.56 13.22l7.98 6.19C12.43 13.72 17.74 9.5 24 9.5z"
                />
                <path
                  fill="#4285F4"
                  d="M46.98 24.55c0-1.57-.15-3.09-.38-4.55H24v9.02h12.94c-.58 2.96-2.26 5.48-4.78 7.18l7.73 6c4.51-4.18 7.09-10.36 7.09-17.65z"
                />
                <path
                  fill="#FBBC05"
                  d="M10.53 28.59c-.48-1.45-.76-2.99-.76-4.59s.27-3.14.76-4.59l-7.98-6.19C.92 16.46 0 20.12 0 24c0 3.88.92 7.54 2.56 10.78l7.97-6.19z"
                />
                <path
                  fill="#34A853"
                  d="M24 48c6.48 0 11.93-2.13 15.89-5.81l-7.73-6c-2.15 1.45-4.92 2.3-8.16 2.3-6.26 0-11.57-4.22-13.47-9.91l-7.98 6.19C6.51 42.62 14.62 48 24 48z"
                />
              </svg>
              <span>{googleSubmitting ? 'Connecting to Google...' : 'Continue with Google'}</span>
            </button>

            <p id="bottom">
              {isSignUp ? 'Already have an account?' : 'Don\u2019t have an account?'}{' '}
              <button
                type="button"
                onClick={() => {
                  setIsSignUp((prev) => !prev)
                  setErrorMsg(null)
                  setInfoMsg(null)
                }}
              >
                {isSignUp ? 'Sign In' : 'Create Account'}
              </button>
            </p>
          </div>
        </div>
      </section>
    </div>
  )
}

