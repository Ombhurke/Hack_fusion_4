import type { AuthError, Session, SupabaseClient } from '@supabase/supabase-js'
import { clearGoogleTranslation } from '../i18n/googleTranslate'
import {
  clearAllCitizenDraftBridges,
} from '../features/ai-support/grievanceDraftBridge'
import { purgeAllChatHistory } from '../features/ai-support/chatHistoryStorage'
import { clearOfflineSessionSnapshot } from '../features/offline-drafts/offlineConnectivity'
import { clearAllStoredAvatars } from './avatarStorage'
import {
  getMagicLinkRedirectUrl,
  getSupabaseClient,
  isSupabaseAuthConfigured,
} from '../lib/supabaseClient'

export interface CitizenAuthSession {
  isAuthenticated: boolean
  userId: string | null
  email: string | null
  // Frontend always displays Citizen scope; Officer privilege requires server-side admin provisioning.
  accountRole: 'citizen'
  restoredFromStorage: boolean
  /** True when signed in via Google/OAuth without an email+password identity yet. */
  needsPasswordSetup?: boolean
  /** Suggested display name from OAuth profile metadata (used only when profile name is empty). */
  suggestedDisplayName?: string | null
  /** ISO timestamp of the user's most recent sign-in event for session-level welcome rotation. */
  lastSignInAt?: string | null
}

export type AuthErrorCode =
  | 'not_configured'
  | 'invalid_email'
  | 'rate_limited'
  | 'pkce_verifier_missing'
  | 'expired_or_invalid'
  | 'network_or_unknown'

export interface AuthActionError {
  code: AuthErrorCode
  message: string
  cooldownSeconds?: number
}

export interface CallbackProcessResult {
  session: CitizenAuthSession | null
  callbackOutcome: 'none' | 'signed_in' | 'password_recovery' | 'error'
  error?: AuthActionError
}

export type MinimalAuthClient = Pick<
  SupabaseClient['auth'],
  | 'signInWithOtp'
  | 'getSession'
  | 'signOut'
  | 'onAuthStateChange'
  | 'exchangeCodeForSession'
  | 'verifyOtp'
> &
  Partial<
    Pick<
      SupabaseClient['auth'],
      'setSession' | 'signInWithPassword' | 'signUp' | 'signInWithOAuth' | 'updateUser'
    >
  >

let testOverrideClient: MinimalAuthClient | null = null
let inFlightCallbackKey: string | null = null
let inFlightCallbackPromise: Promise<CallbackProcessResult> | null = null

export function setAuthClientForTests(client: MinimalAuthClient | null): void {
  testOverrideClient = client
  inFlightCallbackKey = null
  inFlightCallbackPromise = null
}

function resolveAuthClient(): MinimalAuthClient | null {
  if (testOverrideClient) return testOverrideClient
  return getSupabaseClient()?.auth ?? null
}

export function isAuthServiceAvailable(): boolean {
  return Boolean(testOverrideClient) || isSupabaseAuthConfigured()
}

function deriveOAuthOnboardingInfo(
  user: Pick<Session['user'], 'app_metadata' | 'user_metadata' | 'identities'>,
): { needsPasswordSetup: boolean; suggestedDisplayName: string | null } {
  const appMeta = (user.app_metadata ?? {}) as { provider?: unknown; providers?: unknown }
  const userMeta = (user.user_metadata ?? {}) as {
    full_name?: unknown
    name?: unknown
    loksuno_password_set?: unknown
  }
  const providersList: string[] = Array.isArray(appMeta.providers)
    ? appMeta.providers.filter((p): p is string => typeof p === 'string').map((p) => p.toLowerCase())
    : typeof appMeta.provider === 'string'
      ? [appMeta.provider.toLowerCase()]
      : []
  const identityProviders: string[] = Array.isArray(user.identities)
    ? user.identities
        .map((id) => (typeof id?.provider === 'string' ? id.provider.toLowerCase() : ''))
        .filter(Boolean)
    : []
  const allProviders = new Set([...providersList, ...identityProviders])
  const hasOAuthGoogle = allProviders.has('google')
  const hasEmailProvider = allProviders.has('email')
  const passwordFlagSet = userMeta.loksuno_password_set === true
  const rawName =
    typeof userMeta.full_name === 'string' && userMeta.full_name.trim()
      ? userMeta.full_name.trim()
      : typeof userMeta.name === 'string' && userMeta.name.trim()
        ? userMeta.name.trim()
        : null

  return {
    needsPasswordSetup: hasOAuthGoogle && !hasEmailProvider && !passwordFlagSet,
    suggestedDisplayName: rawName,
  }
}

export function sessionToCitizenAuth(
  session: Pick<Session, 'user'> | null | undefined,
  restoredFromStorage = false,
): CitizenAuthSession | null {
  if (!session?.user) return null
  const { needsPasswordSetup, suggestedDisplayName } = deriveOAuthOnboardingInfo(session.user)
  const lastSignInAt =
    typeof session.user.last_sign_in_at === 'string' && session.user.last_sign_in_at.trim()
      ? session.user.last_sign_in_at.trim()
      : null
  return {
    isAuthenticated: true,
    userId: session.user.id,
    email: session.user.email ?? null,
    accountRole: 'citizen',
    restoredFromStorage,
    ...(needsPasswordSetup ? { needsPasswordSetup: true } : {}),
    ...(suggestedDisplayName ? { suggestedDisplayName } : {}),
    ...(lastSignInAt ? { lastSignInAt } : {}),
  }
}

export function mapFriendlyAuthError(
  err: Partial<AuthError> | Error | null | undefined,
): AuthActionError {
  const rawMessage = (err?.message ?? '').toLowerCase()
  const code = err && 'code' in err ? String(err.code ?? '').toLowerCase() : ''
  const status = err && 'status' in err ? Number(err.status ?? 0) : 0

  if (
    status === 429 ||
    code.includes('rate_limit') ||
    rawMessage.includes('rate limit') ||
    rawMessage.includes('security purposes') ||
    rawMessage.includes('too many requests')
  ) {
    const secMatch = rawMessage.match(/(\d+)\s*seconds?/)
    const cooldownSeconds = secMatch?.[1] ? Math.max(15, Number(secMatch[1])) : 60
    return {
      code: 'rate_limited',
      cooldownSeconds,
      message: `Please wait about ${cooldownSeconds} seconds before requesting another Magic Link.`,
    }
  }

  if (
    code.includes('pkce_code_verifier_not_found') ||
    rawMessage.includes('code verifier')
  ) {
    return {
      code: 'pkce_verifier_missing',
      message:
        'Could not verify the sign-in link in this browser session. Please open the link in the same browser and exact address (for example http://127.0.0.1:3000 vs http://localhost:3000) where you requested it.',
    }
  }

  if (
    code.includes('email_address_invalid') ||
    code.includes('invalid_email') ||
    ((code.includes('email') || rawMessage.includes('email')) &&
      rawMessage.includes('invalid') &&
      !rawMessage.includes('link') &&
      !rawMessage.includes('token') &&
      !rawMessage.includes('otp'))
  ) {
    return {
      code: 'invalid_email',
      message: 'Please enter a valid email address to receive your sign-in link.',
    }
  }

  if (
    code.includes('access_denied') ||
    rawMessage.includes('access_denied') ||
    rawMessage.includes('access denied')
  ) {
    return {
      code: 'expired_or_invalid',
      message:
        'Google sign-in was cancelled or denied. Please try again and allow access to continue.',
    }
  }

  if (
    code.includes('bad_oauth_state') ||
    code.includes('bad_oauth_callback') ||
    code.includes('oauth_provider_not_supported') ||
    code.includes('unexpected_failure') ||
    code.includes('server_error') ||
    rawMessage.includes('unable to exchange external code') ||
    rawMessage.includes('bad_oauth') ||
    rawMessage.includes('oauth')
  ) {
    const detail = (err?.message ?? '').trim()
    return {
      code: 'expired_or_invalid',
      message: detail
        ? `Google OAuth sign-in failed (${detail}). Verify Supabase Redirect URLs include ${typeof window !== 'undefined' ? `${window.location.origin}/auth/callback` : '/auth/callback'} and Google Cloud Console has the Supabase callback URI.`
        : 'Google OAuth sign-in could not be completed. Verify your Supabase Redirect URLs and Google OAuth Client ID/Secret configuration.',
    }
  }

  if (
    code.includes('otp_expired') ||
    code.includes('flow_state') ||
    rawMessage.includes('expired') ||
    rawMessage.includes('invalid') ||
    rawMessage.includes('already used') ||
    rawMessage.includes('pkce')
  ) {
    return {
      code: 'expired_or_invalid',
      message:
        'This sign-in link has expired or has already been used. Please request a fresh sign-in link or retry Google sign-in below.',
    }
  }

  if (
    rawMessage.includes('provider is not enabled') ||
    rawMessage.includes('unsupported provider')
  ) {
    return {
      code: 'not_configured',
      message:
        'Google sign-in is not enabled on the Supabase project yet. Enable the Google provider in Supabase Authentication settings with your Google OAuth Client ID and Client Secret.',
    }
  }

  return {
    code: 'network_or_unknown',
    message:
      'We could not complete authentication right now. Please check your connection and try again.',
  }
}

export async function sendCitizenMagicLink(
  emailInput: string,
  redirectUrl = getMagicLinkRedirectUrl(),
): Promise<{ ok: boolean; normalizedEmail: string; error?: AuthActionError }> {
  inFlightCallbackKey = null
  inFlightCallbackPromise = null
  const normalizedEmail = emailInput.trim().toLowerCase()
  if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(normalizedEmail)) {
    return {
      ok: false,
      normalizedEmail,
      error: {
        code: 'invalid_email',
        message: 'Please enter a valid email address.',
      },
    }
  }

  const auth = resolveAuthClient()
  if (!auth) {
    return {
      ok: false,
      normalizedEmail,
      error: {
        code: 'not_configured',
        message: 'Live Supabase Auth environment variables are not configured in this browser.',
      },
    }
  }

  try {
    // Official passwordless Magic Link call (no password, no OAuth, no privileged metadata)
    const { error } = await auth.signInWithOtp({
      email: normalizedEmail,
      options: {
        emailRedirectTo: redirectUrl,
        shouldCreateUser: true,
      },
    })
    if (error) {
      return {
        ok: false,
        normalizedEmail,
        error: mapFriendlyAuthError(error),
      }
    }
    return { ok: true, normalizedEmail }
  } catch (err) {
    return {
      ok: false,
      normalizedEmail,
      error: mapFriendlyAuthError(err instanceof Error ? err : null),
    }
  }
}

async function runAuthCallbackAndRestoreSession(): Promise<CallbackProcessResult> {
  const auth = resolveAuthClient()
  if (!auth) {
    return { session: null, callbackOutcome: 'none' }
  }

  const hasWindow = typeof window !== 'undefined'
  const searchParams = hasWindow ? new URLSearchParams(window.location.search) : new URLSearchParams()
  const hashRaw =
    hasWindow && window.location.hash.startsWith('#') ? window.location.hash.slice(1) : ''
  const hashParams = new URLSearchParams(hashRaw)

  const urlError = searchParams.get('error') ?? hashParams.get('error')
  const urlErrorCode = searchParams.get('error_code') ?? hashParams.get('error_code')
  const urlErrorDesc = searchParams.get('error_description') ?? hashParams.get('error_description')
  const authCode = searchParams.get('code')
  const tokenHash = searchParams.get('token_hash')
  const otpType = searchParams.get('type')
  const hashType = hashParams.get('type')
  const hashAccessToken = hashParams.get('access_token')
  const hashRefreshToken = hashParams.get('refresh_token')
  const isRecoveryFlow =
    otpType === 'recovery' ||
    hashType === 'recovery' ||
    otpType === 'invite' ||
    hashType === 'invite' ||
    searchParams.get('recovery') === '1' ||
    (hasWindow &&
      (window.location.pathname.startsWith('/reset-password') ||
        (window.location.pathname.startsWith('/forgot-password') &&
          searchParams.get('mode') === 'reset')))
  const isCallbackRoute = hasWindow && window.location.pathname.endsWith('/auth/callback')
  const hasCallbackSignal = Boolean(
    isCallbackRoute || urlError || urlErrorCode || authCode || tokenHash || hashAccessToken,
  )

  const scrubCallbackUrl = () => {
    if (!hasWindow || !window.history?.replaceState) return
    const nextPath = isRecoveryFlow
      ? '/forgot-password?mode=reset'
      : isCallbackRoute
        ? '/portal'
        : window.location.pathname || '/portal'
    const prevPathAndSearch = `${window.location.pathname}${window.location.search}`
    window.history.replaceState({}, document.title, nextPath)
    // A13: Notify SPA router immediately when scrubbing redirects to /forgot-password?mode=reset
    // or /portal so React does not stay stuck on the landing page until a manual reload.
    if (prevPathAndSearch !== nextPath && typeof window.dispatchEvent === 'function') {
      window.dispatchEvent(new PopStateEvent('popstate'))
    }
  }

  if (urlError || urlErrorCode) {
    scrubCallbackUrl()
    return {
      session: null,
      callbackOutcome: 'error',
      error: mapFriendlyAuthError({
        message: urlErrorDesc ?? urlError ?? 'expired or invalid link',
        code: urlErrorCode ?? urlError ?? 'otp_expired',
      } as AuthError),
    }
  }

  try {
    if (
      tokenHash &&
      (otpType === 'magiclink' ||
        otpType === 'email' ||
        otpType === 'recovery' ||
        otpType === 'invite')
    ) {
      const { data, error } = await auth.verifyOtp({
        token_hash: tokenHash,
        type: otpType,
      })
      scrubCallbackUrl()
      if (error) {
        return {
          session: null,
          callbackOutcome: 'error',
          error: mapFriendlyAuthError(error),
        }
      }
      const mapped = sessionToCitizenAuth(data.session, false)
      return {
        session: mapped,
        callbackOutcome: mapped ? (isRecoveryFlow ? 'password_recovery' : 'signed_in') : 'error',
        error: mapped
          ? undefined
          : {
              code: 'expired_or_invalid',
              message:
                'This verification link could not establish a session. Please request a fresh link.',
            },
      }
    }

    if (authCode) {
      const { data: exData, error: exErr } = await auth.exchangeCodeForSession(authCode)
      scrubCallbackUrl()
      if (exErr) {
        return {
          session: null,
          callbackOutcome: 'error',
          error: mapFriendlyAuthError(exErr),
        }
      }
      const mapped = sessionToCitizenAuth(exData.session, false)
      return {
        session: mapped,
        callbackOutcome: mapped ? (isRecoveryFlow ? 'password_recovery' : 'signed_in') : 'error',
        error: mapped
          ? undefined
          : {
              code: 'expired_or_invalid',
              message: 'Could not verify the callback link. Please request a new link.',
            },
      }
    }

    if (hashAccessToken && hashRefreshToken && auth.setSession) {
      const { data: setData, error: setErr } = await auth.setSession({
        access_token: hashAccessToken,
        refresh_token: hashRefreshToken,
      })
      scrubCallbackUrl()
      if (setErr) {
        return {
          session: null,
          callbackOutcome: 'error',
          error: mapFriendlyAuthError(setErr),
        }
      }
      const mapped = sessionToCitizenAuth(setData.session, false)
      return {
        session: mapped,
        callbackOutcome: mapped ? (isRecoveryFlow ? 'password_recovery' : 'signed_in') : 'error',
        error: mapped
          ? undefined
          : {
              code: 'expired_or_invalid',
              message: 'Could not establish session from sign-in link. Please request a new link.',
            },
      }
    }

    const { data: initialData, error: initialErr } = await auth.getSession()
    if (initialErr) {
      if (hasCallbackSignal) scrubCallbackUrl()
      return {
        session: null,
        callbackOutcome: hasCallbackSignal ? 'error' : 'none',
        error: hasCallbackSignal ? mapFriendlyAuthError(initialErr) : undefined,
      }
    }

    if (initialData.session) {
      if (hasCallbackSignal) scrubCallbackUrl()
      return {
        session: sessionToCitizenAuth(initialData.session, !hasCallbackSignal),
        callbackOutcome: isRecoveryFlow
          ? 'password_recovery'
          : hasCallbackSignal
            ? 'signed_in'
            : 'none',
      }
    }

    if (isCallbackRoute) {
      scrubCallbackUrl()
      return {
        session: null,
        callbackOutcome: 'error',
        error: {
          code: 'expired_or_invalid',
          message:
            'The sign-in callback is incomplete or expired. Please enter your email for a fresh Magic Link.',
        },
      }
    }

    return { session: null, callbackOutcome: 'none' }
  } catch (err) {
    if (hasCallbackSignal) scrubCallbackUrl()
    return {
      session: null,
      callbackOutcome: hasCallbackSignal ? 'error' : 'none',
      error: hasCallbackSignal
        ? mapFriendlyAuthError(err instanceof Error ? err : null)
        : undefined,
    }
  }
}

export async function processAuthCallbackAndRestoreSession(): Promise<CallbackProcessResult> {
  const hasWindow = typeof window !== 'undefined'
  const currentUrlKey = hasWindow
    ? `${window.location.pathname}${window.location.search}${window.location.hash}`
    : 'ssr'

  const isCallbackUrl =
    hasWindow &&
    (window.location.pathname.endsWith('/auth/callback') ||
      window.location.search.includes('code=') ||
      window.location.search.includes('token_hash=') ||
      window.location.search.includes('error=') ||
      window.location.hash.includes('access_token=') ||
      window.location.hash.includes('error='))

  // Deduplicate callback processing across React StrictMode double-mounts and
  // URL scrubbing (/auth/callback?code=... -> /portal) so a single PKCE code is
  // never exchanged twice or dropped.
  if (
    inFlightCallbackPromise &&
    (inFlightCallbackKey === currentUrlKey || currentUrlKey === '/' || currentUrlKey === '/portal')
  ) {
    return inFlightCallbackPromise
  }

  if (isCallbackUrl) {
    inFlightCallbackKey = currentUrlKey
    inFlightCallbackPromise = runAuthCallbackAndRestoreSession()
    return inFlightCallbackPromise
  }

  return runAuthCallbackAndRestoreSession()
}

export function subscribeCitizenAuthState(
  onSessionChange: (session: CitizenAuthSession | null) => void,
): () => void {
  const auth = resolveAuthClient()
  if (!auth) return () => undefined
  const {
    data: { subscription },
  } = auth.onAuthStateChange((_event, nextSession) => {
    onSessionChange(sessionToCitizenAuth(nextSession, false))
  })
  return () => subscription.unsubscribe()
}

export async function getCurrentAccessToken(): Promise<string | null> {
  const auth = resolveAuthClient()
  if (!auth) return null
  try {
    const { data, error } = await auth.getSession()
    if (error || !data.session?.access_token) {
      return null
    }
    return data.session.access_token
  } catch {
    return null
  }
}

export async function getCurrentCitizenSession(): Promise<CitizenAuthSession | null> {
  const auth = resolveAuthClient()
  if (!auth) return null
  try {
    const { data, error } = await auth.getSession()
    if (error || !data.session) {
      return null
    }
    return sessionToCitizenAuth(data.session, true)
  } catch {
    return null
  }
}

export async function signInWithEmailPassword(
  email: string,
  password: string,
): Promise<{ session: CitizenAuthSession | null; error?: AuthActionError }> {
  inFlightCallbackKey = null
  inFlightCallbackPromise = null
  const auth = resolveAuthClient()
  if (!auth || !auth.signInWithPassword) {
    return {
      session: null,
      error: {
        code: 'not_configured',
        message: 'Supabase authentication is not configured in this environment.',
      },
    }
  }
  const normalizedEmail = email.trim().toLowerCase()
  if (!normalizedEmail || !password) {
    return {
      session: null,
      error: {
        code: 'invalid_email',
        message: 'Please enter both email and password.',
      },
    }
  }

  try {
    const { data, error } = await auth.signInWithPassword({
      email: normalizedEmail,
      password,
    })
    if (error) {
      return {
        session: null,
        error: {
          code: 'expired_or_invalid',
          message: error.message || 'Invalid email or password.',
        },
      }
    }
    return { session: sessionToCitizenAuth(data.session, false) }
  } catch (err) {
    return {
      session: null,
      error: mapFriendlyAuthError(err instanceof Error ? err : null),
    }
  }
}

export async function signUpWithEmailPassword(
  email: string,
  password: string,
): Promise<{ session: CitizenAuthSession | null; needsConfirmation?: boolean; error?: AuthActionError }> {
  const auth = resolveAuthClient()
  if (!auth || !auth.signUp) {
    return {
      session: null,
      error: {
        code: 'not_configured',
        message: 'Supabase authentication is not configured in this environment.',
      },
    }
  }
  const normalizedEmail = email.trim().toLowerCase()
  if (!normalizedEmail || !password) {
    return {
      session: null,
      error: {
        code: 'invalid_email',
        message: 'Please enter both email and password.',
      },
    }
  }

  try {
    const { data, error } = await auth.signUp({
      email: normalizedEmail,
      password,
      options: {
        emailRedirectTo: getMagicLinkRedirectUrl(),
      },
    })
    if (error) {
      return {
        session: null,
        error: {
          code: 'expired_or_invalid',
          message: error.message || 'Unable to create account.',
        },
      }
    }
    if (!data.session) {
      return { session: null, needsConfirmation: true }
    }
    return { session: sessionToCitizenAuth(data.session, false) }
  } catch (err) {
    return {
      session: null,
      error: mapFriendlyAuthError(err instanceof Error ? err : null),
    }
  }
}

export async function signInWithGoogle(): Promise<{ ok: boolean; error?: AuthActionError }> {
  inFlightCallbackKey = null
  inFlightCallbackPromise = null
  const auth = resolveAuthClient()
  if (!auth || !auth.signInWithOAuth) {
    return {
      ok: false,
      error: {
        code: 'not_configured',
        message: 'Supabase authentication is not configured in this environment.',
      },
    }
  }

  try {
    const { error } = await auth.signInWithOAuth({
      provider: 'google',
      options: {
        redirectTo: getMagicLinkRedirectUrl(),
        queryParams: {
          prompt: 'select_account',
        },
      },
    })
    if (error) {
      return {
        ok: false,
        error: mapFriendlyAuthError(error),
      }
    }
    return { ok: true }
  } catch (err) {
    return {
      ok: false,
      error: mapFriendlyAuthError(err instanceof Error ? err : null),
    }
  }
}

export async function updateAccountPassword(
  newPassword: string,
): Promise<{ ok: boolean; error?: AuthActionError }> {
  const auth = resolveAuthClient()
  if (!auth || !auth.updateUser) {
    return {
      ok: false,
      error: {
        code: 'not_configured',
        message: 'Supabase authentication is not configured in this environment.',
      },
    }
  }
  if (newPassword.length < 6) {
    return {
      ok: false,
      error: {
        code: 'expired_or_invalid',
        message: 'Password must be at least 6 characters long.',
      },
    }
  }
  try {
    const { error } = await auth.updateUser({
      password: newPassword,
      data: { loksuno_password_set: true },
    })
    if (error) {
      return {
        ok: false,
        error: {
          code: 'expired_or_invalid',
          message: error.message || 'Could not save your password right now. Please try again.',
        },
      }
    }
    return { ok: true }
  } catch (err) {
    return {
      ok: false,
      error: mapFriendlyAuthError(err instanceof Error ? err : null),
    }
  }
}

export async function updateRecoveredPassword(
  newPassword: string,
): Promise<{ ok: boolean; error?: AuthActionError }> {
  const auth = resolveAuthClient()
  if (!auth || !auth.updateUser) {
    return {
      ok: false,
      error: {
        code: 'not_configured',
        message: 'Supabase authentication is not configured in this environment.',
      },
    }
  }
  if (newPassword.length < 8) {
    return {
      ok: false,
      error: {
        code: 'expired_or_invalid',
        message: 'New password must be at least 8 characters long.',
      },
    }
  }
  try {
    const { error } = await auth.updateUser({ password: newPassword })
    if (error) {
      return { ok: false, error: mapFriendlyAuthError(error) }
    }
    return { ok: true }
  } catch (err) {
    return {
      ok: false,
      error: mapFriendlyAuthError(err instanceof Error ? err : null),
    }
  }
}

export async function signOutCitizenSession(): Promise<{ ok: boolean; error?: AuthActionError }> {
  const auth = resolveAuthClient()
  inFlightCallbackKey = null
  inFlightCallbackPromise = null
  clearGoogleTranslation()
  clearAllCitizenDraftBridges()
  purgeAllChatHistory()
  clearAllStoredAvatars()
  clearOfflineSessionSnapshot()
  if (typeof window !== 'undefined') {
    try {
      window.sessionStorage.removeItem('loksuno_pending_auth_return_to')
      window.sessionStorage.removeItem('loksuno_officer_welcome_session_seen')
    } catch {
      // ignore storage access issues
    }
  }
  if (!auth) return { ok: true }
  try {
    const { error } = await auth.signOut({ scope: 'local' })
    if (error) {
      return { ok: false, error: mapFriendlyAuthError(error) }
    }
    return { ok: true }
  } catch (err) {
    return { ok: false, error: mapFriendlyAuthError(err instanceof Error ? err : null) }
  }
}

export async function signOutAndRedirectToLogin(
  redirectPath = '/login',
): Promise<{ ok: boolean; error?: AuthActionError }> {
  const res = await signOutCitizenSession()
  if (res.ok && typeof window !== 'undefined') {
    window.location.assign(redirectPath)
  }
  return res
}
