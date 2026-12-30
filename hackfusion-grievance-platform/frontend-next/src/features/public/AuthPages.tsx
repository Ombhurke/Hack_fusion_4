'use client'
import React, { useEffect, useRef, useState } from 'react'
import { validateSafeReturnPath } from '../../routes/routeRegistry'
import './SignalLogin.css'

const FALCON_VIDEO_URL =
  'https://d8j0ntlcm91z4.cloudfront.net/user_38xzZboKViGWJOttwIXH07lWA1P/hf_20260813_052122_e77a27e6-17f1-4794-889b-3ceaa0e9e8cb.mp4'
import {
  processAuthCallbackAndRestoreSession,
  signInWithEmailPassword,
  signInWithGoogle,
  signUpWithEmailPassword,
  subscribeCitizenAuthState,
} from '../../services/authService'
import {
  classifyRoleLookupError,
  resolveAuthenticatedPortalRole,
} from '../../services/roleResolution'

export { CitizenRegisterPage, EmailConfirmPage, ForgotPasswordPage } from './RegisterAndRecoveryPages'

const PENDING_RETURN_STORAGE_KEY = 'loksuno_pending_auth_return_to'

function savePendingReturnPath(candidate: string | null | undefined): void {
  if (typeof window === 'undefined') return
  const safe = validateSafeReturnPath(candidate)
  try {
    if (safe) {
      window.sessionStorage.setItem(PENDING_RETURN_STORAGE_KEY, safe)
    } else {
      window.sessionStorage.removeItem(PENDING_RETURN_STORAGE_KEY)
    }
  } catch {
    // ignore storage access issues
  }
}

function readPendingReturnPath(): string | null {
  if (typeof window === 'undefined') return null
  try {
    return window.sessionStorage.getItem(PENDING_RETURN_STORAGE_KEY)
  } catch {
    return null
  }
}

function clearPendingReturnPath(): void {
  if (typeof window === 'undefined') return
  try {
    window.sessionStorage.removeItem(PENDING_RETURN_STORAGE_KEY)
  } catch {
    // ignore
  }
}

export interface CitizenLoginPageProps {
  onRedirect?: (path: string) => void
  initialMode?: 'citizen' | 'officer'
  returnTo?: string
}

export const CitizenLoginPage: React.FC<CitizenLoginPageProps> = ({
  onRedirect,
  returnTo,
}) => {
  const [isSignUp, setIsSignUp] = useState(false)
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [confirmPassword, setConfirmPassword] = useState('')
  const [showPassword, setShowPassword] = useState(false)
  const [submitting, setSubmitting] = useState(false)
  const [googleSubmitting, setGoogleSubmitting] = useState(false)
  const [errorMsg, setErrorMsg] = useState<string | null>(null)
  const [infoMsg, setInfoMsg] = useState<string | null>(null)
  const [needsVerificationPending, setNeedsVerificationPending] = useState(false)
  const manualSubmitInFlightRef = useRef(false)
  const stageRef = useRef<HTMLDivElement | null>(null)
  const photoRef = useRef<HTMLElement | null>(null)
  const paneRef = useRef<HTMLElement | null>(null)
  const cardRef = useRef<HTMLDivElement | null>(null)
  const cardInRef = useRef<HTMLDivElement | null>(null)
  const heroRef = useRef<HTMLDivElement | null>(null)
  const hlWrapRef = useRef<HTMLDivElement | null>(null)
  const hl1Ref = useRef<HTMLSpanElement | null>(null)
  const entrancePlayedRef = useRef(false)

  // 3-Mode Responsive Layout Engine + One-Shot Staggered WAAPI Entrance
  useEffect(() => {
    if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') return
    const REF_W = 1464
    const PHOTO_W = 836
    const PANE_W = 628
    const CARD_W = 613
    const CONTENT_H = 697
    const IMG_W = 1177
    const IMG_H = 1336
    const IMG_REF_SCALE = PHOTO_W / IMG_W
    const PANE_RATIO = PANE_W / REF_W
    const HERO_W = 681
    const REF_CARD_ASPECT = 692 / 855
    const RAMP_HI = 1280
    const RAMP_LO = 1000
    const PHOTO_MIN = 0.42
    const RAMP_LO2 = 820
    const PHOTO_MIN2 = 0.36
    const TP: Record<string, number> = {
      pad: 0.1076, h1Top: 0.08656, h1Fs: 0.06839, subTop: 0.17368, subFs: 0.0309,
      emTop: 0.25435, emH: 0.10257, emR: 0.0202, ephFs: 0.02702, ephPad: 0.0332,
      pwTop: 0.36851, pwH: 0.10839, btnTop: 0.50435, btnH: 0.10981, btnFs: 0.0275,
      arrow: 0.026, btnGap: 0.02, divTop: 0.68222, orFs: 0.02245, orPad: 0.051,
      divH: 0.0026, gTop: 0.76445, gH: 0.09966, gIcon: 0.032, gtFs: 0.03205,
      gGap: 0.026, btTop: 0.89668, btFs: 0.02876, heroFs: 0.1058, badgeH: 0.0742,
      heroLh: 1.1246, heroBot: 0.06493, heroGap: -0.30423, heroSide: 0.0525,
    }

    const mqLandscape = window.matchMedia('(min-width:700px) and (min-aspect-ratio:51/50)')
    const mqPortrait = window.matchMedia('(min-width:700px) and (max-aspect-ratio:51/50)')
    let currentMode = ''

    const clearInline = () => {
      for (const el of [photoRef.current, paneRef.current, cardRef.current, cardInRef.current, heroRef.current]) {
        if (el) el.style.cssText = ''
      }
    }

    const setMode = (mode: string) => {
      if (mode === currentMode) return
      clearInline()
      document.body.classList.remove('tabport', 'stacked')
      if (mode === 'tabport') document.body.classList.add('tabport')
      if (mode === 'phone') document.body.classList.add('stacked')
      currentMode = mode
    }

    const photoRatio = (vw: number) => {
      const base = 1 - PANE_RATIO
      if (vw >= RAMP_HI) return base
      if (vw >= RAMP_LO) {
        const t = (vw - RAMP_LO) / (RAMP_HI - RAMP_LO)
        return PHOTO_MIN + (base - PHOTO_MIN) * t
      }
      const t2 = Math.max(0, (vw - RAMP_LO2) / (RAMP_LO - RAMP_LO2))
      return PHOTO_MIN2 + (PHOTO_MIN - PHOTO_MIN2) * t2
    }

    const headlineMeasure = () => {
      const hl1 = hl1Ref.current
      if (!hl1) return 600
      const cs = window.getComputedStyle(hl1)
      const span = document.createElement('span')
      span.style.cssText = `position:fixed;visibility:hidden;white-space:nowrap;font-family:${cs.fontFamily};font-size:${cs.fontSize};font-weight:${cs.fontWeight};letter-spacing:${cs.letterSpacing};word-spacing:${cs.wordSpacing};font-variation-settings:${cs.fontVariationSettings}`
      span.textContent = 'Turn Civic Reports Into Action'
      document.body.appendChild(span)
      const w = span.getBoundingClientRect().width
      span.remove()
      return w
    }

    const layout = () => {
      const vw = window.innerWidth
      const vh = window.innerHeight
      const photo = photoRef.current
      const pane = paneRef.current
      const card = cardRef.current
      const cardIn = cardInRef.current
      const hero = heroRef.current
      if (!photo || !pane || !card || !cardIn || !hero) return

      if (mqLandscape.matches) {
        setMode('land')
        const pr = photoRatio(vw)
        const photoW = vw * pr
        const paneW = vw - photoW
        photo.style.width = `${photoW}px`
        pane.style.left = `${photoW}px`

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
        cardIn.style.transform = `translate(${(cw - CARD_W * cs) / 2}px, 0) scale(${cs})`

        const imgScale = Math.max(photoW / IMG_W, vh / IMG_H)
        const s = Math.min(imgScale / IMG_REF_SCALE, (photoW * 0.92) / HERO_W)
        hero.style.transform = `scale(${s})`
      } else if (mqPortrait.matches) {
        setMode('tabport')
        const band = Math.round(vh * 0.425)
        const side = Math.round(vw * 0.0525)
        const footer = Math.round(vh * 0.0297)
        const cardW = vw - side * 2
        const cardH = vh - band - footer
        const stage = stageRef.current
        if (stage) {
          stage.style.setProperty('--band-h', `${band}px`)
          stage.style.setProperty('--badge-k', String((band * TP.badgeH) / 37))
          stage.style.setProperty('--tp-hero-fs', `${band * TP.heroFs}px`)
          stage.style.setProperty('--tp-hero-lh', String(TP.heroLh))
          stage.style.setProperty('--tp-hero-bot', `${band * TP.heroBot}px`)
          stage.style.setProperty('--tp-hero-side', `${vw * TP.heroSide}px`)
          stage.style.setProperty('--tp-pad', `${cardW * TP.pad}px`)
          const s = Math.min(cardH, cardW * REF_CARD_ASPECT)
          stage.style.setProperty('--tp-h1-fs', `${s * TP.h1Fs}px`)
        }
        card.style.left = `${side}px`
        card.style.top = `${band}px`
        card.style.width = `${cardW}px`
        card.style.height = `${cardH}px`
        if (hlWrapRef.current) {
          hlWrapRef.current.style.setProperty('--tp-hl-w', `${Math.round(headlineMeasure() * 0.61)}px`)
        }
      } else {
        setMode('phone')
      }
    }

    layout()
    window.addEventListener('resize', layout, { passive: true })
    window.addEventListener('orientationchange', layout)
    mqLandscape.addEventListener('change', layout)
    mqPortrait.addEventListener('change', layout)
    if (document.fonts?.ready) {
      void document.fonts.ready.then(layout)
    }

    // One-shot staggered WAAPI entrance animation
    const stage = stageRef.current
    if (!entrancePlayedRef.current && stage) {
      entrancePlayedRef.current = true
      const reduced = window.matchMedia('(prefers-reduced-motion: reduce)').matches
      if (!reduced && typeof Element.prototype.animate === 'function') {
        document.documentElement.classList.add('entry-pending')
        const fallback = window.setTimeout(() => {
          document.documentElement.classList.remove('entry-pending')
        }, 3500)

        const fontGate = document.fonts?.ready
          ? Promise.race([
              document.fonts.ready,
              new Promise<void>((r) => window.setTimeout(r, 650)),
            ])
          : Promise.resolve()

        void fontGate.then(() => {
          requestAnimationFrame(() => {
            requestAnimationFrame(() => {
              const ease = 'cubic-bezier(.16,1,.3,1)'
              const softEase = 'cubic-bezier(.22,1,.36,1)'
              const compact = window.matchMedia('(max-width:699px)').matches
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

              const anims: Animation[] = []
              for (const step of steps) {
                const target = stage.querySelector(step.sel)
                if (target) {
                  anims.push(
                    target.animate([step.from, step.to], {
                      delay: step.delay,
                      duration: step.duration,
                      easing: step.easing,
                      fill: 'both',
                    }),
                  )
                }
              }
              document.documentElement.classList.remove('entry-pending')
              void Promise.allSettled(anims.map((a) => a.finished)).then(() => {
                for (const a of anims) {
                  try {
                    a.cancel()
                  } catch {
                    // ignore
                  }
                }
                window.clearTimeout(fallback)
              })
            })
          })
        })
      }
    }

    return () => {
      window.removeEventListener('resize', layout)
      window.removeEventListener('orientationchange', layout)
      mqLandscape.removeEventListener('change', layout)
      mqPortrait.removeEventListener('change', layout)
      document.body.classList.remove('tabport', 'stacked')
      document.documentElement.classList.remove('entry-pending')
    }
  }, [])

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
      const storedCandidate = readPendingReturnPath()
      const safeReturn = validateSafeReturnPath(
        returnTo ?? searchCandidate ?? storedCandidate,
        role,
      )
      clearPendingReturnPath()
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
    setNeedsVerificationPending(false)

    if (!email.trim() || !password) {
      setErrorMsg('Please enter both your email address and password.')
      return
    }

    if (isSignUp) {
      if (password.length < 6) {
        setErrorMsg('Password must be at least 6 characters long to meet account requirements.')
        return
      }
      if (password !== confirmPassword) {
        setErrorMsg('Passwords do not match. Please re-enter carefully.')
        return
      }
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
          setNeedsVerificationPending(true)
          setInfoMsg(
            'Account created. Check your inbox and open the confirmation link in this browser to verify your email before signing in.',
          )
          setIsSignUp(false)
          setConfirmPassword('')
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
    setNeedsVerificationPending(false)
    setGoogleSubmitting(true)
    try {
      const searchCandidate =
        typeof window !== 'undefined'
          ? new URLSearchParams(window.location.search).get('returnTo')
          : null
      savePendingReturnPath(returnTo ?? searchCandidate)
      const res = await signInWithGoogle()
      if (!res.ok) {
        clearPendingReturnPath()
        setErrorMsg(res.error?.message ?? 'Unable to start Google sign-in.')
      }
    } finally {
      setGoogleSubmitting(false)
    }
  }

  return (
    <div ref={stageRef} className="ls-login-stage">
      <a href="/" className="ls-login-back" aria-label="Back to home">
        <svg viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth={2} aria-hidden="true">
          <path d="M12.5 15L7.5 10l5-5" strokeLinecap="round" strokeLinejoin="round" />
        </svg>
        <span>Back to Home</span>
      </a>
      <section ref={photoRef} className="photo" aria-label="LokSuno civic showcase">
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
        <div className="scrim" aria-hidden="true" />
        <div ref={heroRef} id="hero" className="hero">
          <div className="badge">
            <svg viewBox="0 0 582 557" fill="#ffffff" aria-hidden="true">
              <path
                fillRule="evenodd"
                d="M449.0 0.0 435.0 0.0 415.0 10.0 200.0 249.0 187.0 276.0 189.0 299.0 212.0 326.0 232.0 332.0 289.0 334.0 289.0 516.0 301.0 543.0 324.0 556.0 346.0 556.0 374.0 536.0 573.0 311.0 582.0 288.0 579.0 264.0 559.0 240.0 539.0 233.0 478.0 230.0 478.0 32.0 470.0 13.0ZM442.0 38.0 446.0 250.0 466.0 267.0 540.0 270.0 547.0 285.0 341.0 520.0 332.0 522.0 324.0 514.0 321.0 314.0 307.0 300.0 295.0 297.0 233.0 297.0 224.0 291.0 221.0 282.0ZM1.0 67.0 4.0 81.0 17.0 90.0 216.0 90.0 223.0 87.0 232.0 74.0 228.0 57.0 215.0 49.0 18.0 49.0 5.0 57.0ZM0.0 285.0 4.0 300.0 17.0 308.0 105.0 308.0 118.0 299.0 121.0 291.0 119.0 278.0 111.0 270.0 103.0 267.0 17.0 267.0 4.0 275.0ZM1.0 495.0 4.0 511.0 10.0 517.0 23.0 520.0 179.0 520.0 191.0 516.0 200.0 500.0 196.0 488.0 182.0 479.0 18.0 479.0 9.0 483.0Z"
              />
            </svg>
            <span id="badgeTxt">Built for civic accountability</span>
          </div>
          <div ref={hlWrapRef} className="hl-wrap">
            <span ref={hl1Ref} className="hl" id="hl1">
              Turn Civic Reports
            </span>
            <span className="hl" id="hl2">
              Into Action
            </span>
          </div>
        </div>
      </section>

      <section ref={paneRef} className="pane">
        <div ref={cardRef} id="card" className="card">
          <div ref={cardInRef} id="cardIn" className="card-in">
            <h1 id="h1" className="col center">
              {isSignUp ? 'Create Citizen Account' : 'Welcome Back!'}
            </h1>
            <p id="sub" className="col center">
              {isSignUp ? (
                'Public sign-up creates citizen accounts only.'
              ) : (
                <>
                  <b>Log in</b> to track your civic grievances.
                </>
              )}
            </p>

            {errorMsg ? (
              <div role="alert" className="auth-alert auth-alert--error">
                {errorMsg}
              </div>
            ) : null}

            {infoMsg ? (
              <div role="status" className="auth-alert auth-alert--info">
                <span>{infoMsg}</span>
                {needsVerificationPending ? (
                  <a href="/auth/confirm?pending=1" className="ml-2 font-semibold underline">
                    View verification instructions →
                  </a>
                ) : null}
              </div>
            ) : null}

            <form onSubmit={handleSubmit} noValidate>
              <div id="email" className="field">
                <input
                  id="auth-email"
                  type="email"
                  autoComplete="email"
                  aria-label="Email address"
                  required
                  value={email}
                  onChange={(e) => setEmail(e.target.value)}
                  placeholder="Eg. citizen@gmail.com"
                />
              </div>

              <div id="pw" className="field">
                <input
                  id="auth-password"
                  type={showPassword ? 'text' : 'password'}
                  autoComplete={isSignUp ? 'new-password' : 'current-password'}
                  aria-label="Password"
                  required
                  minLength={isSignUp ? 6 : undefined}
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  placeholder={isSignUp ? 'Create password (min 6 chars)' : 'Password'}
                />
                <button
                  type="button"
                  className="pw-toggle"
                  onClick={() => setShowPassword((prev) => !prev)}
                  aria-label={showPassword ? 'Hide password' : 'Show password'}
                >
                  {showPassword ? 'Hide' : 'Show'}
                </button>
              </div>

              {!isSignUp ? (
                <a href="/forgot-password" className="pw-forgot">
                  Forgot password?
                </a>
              ) : null}

              {isSignUp ? (
                <div
                  className="field"
                  style={{
                    top: '338px',
                    height: '52px',
                    background: 'var(--pwFill)',
                    padding: '0 var(--fieldpad)',
                  }}
                >
                  <input
                    id="auth-confirm-password"
                    type={showPassword ? 'text' : 'password'}
                    autoComplete="new-password"
                    aria-label="Confirm password"
                    required
                    minLength={6}
                    value={confirmPassword}
                    onChange={(e) => setConfirmPassword(e.target.value)}
                    placeholder="Confirm password"
                    style={{
                      width: '100%',
                      border: 0,
                      background: 'transparent',
                      outline: 'none',
                      fontSize: 'var(--pph-fs)',
                      color: 'var(--ls-login-ink)',
                    }}
                  />
                </div>
              ) : null}

              <button
                id="loginBtn"
                type="submit"
                aria-label={submitting ? 'Please wait' : isSignUp ? 'Create Citizen Account' : 'Sign In'}
                disabled={submitting || googleSubmitting}
                style={isSignUp ? { top: '402px' } : undefined}
              >
                <span>
                  {submitting
                    ? 'Please wait...'
                    : isSignUp
                      ? 'Create Account'
                      : 'Login'}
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
              <span>{googleSubmitting ? 'Connecting to Google...' : 'Sign in with Google'}</span>
            </button>

            <p id="bottom">
              {isSignUp ? 'Already have an account? ' : 'Don\u2019t have an account? '}
              <button
                type="button"
                onClick={() => {
                  setIsSignUp((prev) => !prev)
                  setErrorMsg(null)
                  setInfoMsg(null)
                  setNeedsVerificationPending(false)
                }}
              >
                {isSignUp ? 'Sign In' : 'Start Free'}
              </button>
            </p>

            <div className="admin-link-row">
              <a href="/admin/login">Administrator sign-in</a>
              {' · '}
              <a href="/">Public website</a>
            </div>
          </div>
        </div>
      </section>
    </div>
  )
}
