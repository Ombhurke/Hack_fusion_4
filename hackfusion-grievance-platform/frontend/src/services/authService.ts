import type { AuthError, Session, SupabaseClient } from '@supabase/supabase-js'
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
}

export type AuthErrorCode =
  | 'not_configured'
  | 'invalid_email'
  | 'rate_limited'
  | 'expired_or_invalid'
  | 'network_or_unknown'

export interface AuthActionError {
  code: AuthErrorCode
  message: string
  cooldownSeconds?: number
}

export interface CallbackProcessResult {
  session: CitizenAuthSession | null
  callbackOutcome: 'none' | 'signed_in' | 'error'
  error?: AuthActionError
}

export type MinimalAuthClient = Pick<SupabaseClient['auth'], 'signInWithOtp' | 'getSession' | 'signOut' | 'onAuthStateChange' | 'exchangeCodeForSession' | 'verifyOtp'>

let testOverrideClient: MinimalAuthClient | null = null

export function setAuthClientForTests(client: MinimalAuthClient | null): void {
  testOverrideClient = client
}

function resolveAuthClient(): MinimalAuthClient | null {
  if (testOverrideClient) return testOverrideClient
  return getSupabaseClient()?.auth ?? null
}

export function isAuthServiceAvailable(): boolean {
  return Boolean(testOverrideClient) || isSupabaseAuthConfigured()
}

export function sessionToCitizenAuth(
  session: Pick<Session, 'user'> | null | undefined,
  restoredFromStorage = false,
): CitizenAuthSession | null {
  if (!session?.user) return null
  return {
    isAuthenticated: true,
    userId: session.user.id,
    email: session.user.email ?? null,
    accountRole: 'citizen',
    restoredFromStorage,
  }
}

export function mapFriendlyAuthError(err: Partial<AuthError> | Error | null | undefined): AuthActionError {
  const rawMessage = (err?.message ?? '').toLowerCase()
  const code = (err && 'code' in err ? String(err.code ?? '').toLowerCase() : '')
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
    code.includes('otp_expired') ||
    code.includes('bad_oauth_callback') ||
    code.includes('flow_state') ||
    rawMessage.includes('expired') ||
    rawMessage.includes('invalid') ||
    rawMessage.includes('already used') ||
    rawMessage.includes('pkce')
  ) {
    return {
      code: 'expired_or_invalid',
      message:
        'This sign-in link has expired or has already been used. Please request a fresh Magic Link below.',
    }
  }

  if (code.includes('email') && rawMessage.includes('invalid')) {
    return {
      code: 'invalid_email',
      message: 'Please enter a valid email address to receive your sign-in link.',
    }
  }

  return {
    code: 'network_or_unknown',
    message:
      'We could not complete email authentication right now. Please check your connection and try again.',
  }
}

export async function sendCitizenMagicLink(
  emailInput: string,
  redirectUrl = getMagicLinkRedirectUrl(),
): Promise<{ ok: boolean; normalizedEmail: string; error?: AuthActionError }> {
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

export async function processAuthCallbackAndRestoreSession(): Promise<CallbackProcessResult> {
  const auth = resolveAuthClient()
  if (!auth) {
    return { session: null, callbackOutcome: 'none' }
  }

  const hasWindow = typeof window !== 'undefined'
  const searchParams = hasWindow ? new URLSearchParams(window.location.search) : new URLSearchParams()
  const hashRaw = hasWindow && window.location.hash.startsWith('#') ? window.location.hash.slice(1) : ''
  const hashParams = new URLSearchParams(hashRaw)

  const urlError = searchParams.get('error') ?? hashParams.get('error')
  const urlErrorCode = searchParams.get('error_code') ?? hashParams.get('error_code')
  const urlErrorDesc = searchParams.get('error_description') ?? hashParams.get('error_description')
  const authCode = searchParams.get('code')
  const tokenHash = searchParams.get('token_hash')
  const otpType = searchParams.get('type')
  const isCallbackRoute = hasWindow && window.location.pathname.endsWith('/auth/callback')
  const hasCallbackSignal = Boolean(
    isCallbackRoute ||
      urlError ||
      urlErrorCode ||
      authCode ||
      tokenHash ||
      hashParams.get('access_token'),
  )

  const scrubCallbackUrl = () => {
    if (!hasWindow || !window.history?.replaceState) return
    const nextPath = isCallbackRoute ? '/' : window.location.pathname || '/'
    window.history.replaceState({}, document.title, nextPath)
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
    if (tokenHash && (otpType === 'magiclink' || otpType === 'email')) {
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
        callbackOutcome: mapped ? 'signed_in' : 'error',
        error: mapped
          ? undefined
          : {
              code: 'expired_or_invalid',
              message:
                'This sign-in link could not establish a session. Please request a fresh Magic Link.',
            },
      }
    }

    // Check existing or auto-exchanged session (detectSessionInUrl may already handle ?code=)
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
        callbackOutcome: hasCallbackSignal ? 'signed_in' : 'none',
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
        callbackOutcome: mapped ? 'signed_in' : 'error',
        error: mapped
          ? undefined
          : {
              code: 'expired_or_invalid',
              message: 'Could not verify the Magic Link callback. Please request a new link.',
            },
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

export async function signOutCitizenSession(): Promise<{ ok: boolean; error?: AuthActionError }> {
  const auth = resolveAuthClient()
  if (!auth) return { ok: true }
  try {
    const { error } = await auth.signOut()
    if (error) {
      return { ok: false, error: mapFriendlyAuthError(error) }
    }
    return { ok: true }
  } catch (err) {
    return { ok: false, error: mapFriendlyAuthError(err instanceof Error ? err : null) }
  }
}
