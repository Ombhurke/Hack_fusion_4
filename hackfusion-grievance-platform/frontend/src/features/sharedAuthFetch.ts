import { getCurrentAccessToken } from '../services/authService'

export const API_V1_BASE = `${(
  (import.meta.env.VITE_API_BASE_URL as string | undefined)?.trim() || 'http://127.0.0.1:8000'
).replace(/\/+$/, '')}/api/v1`

/**
 * Shared authenticated fetch helper for feature modules.
 * Uses the active Supabase session access token first and falls back to
 * legacy localStorage token if present (e.g. unit test fixtures).
 */
export async function featureAuthFetch(
  path: string,
  options: RequestInit = {},
): Promise<Response> {
  const supabaseToken = await getCurrentAccessToken().catch(() => null)
  const fallbackToken =
    typeof window !== 'undefined' ? window.localStorage.getItem('loksuno_token') : null
  const token = supabaseToken || fallbackToken || ''

  const headers = new Headers(options.headers || {})
  if (token) {
    headers.set('Authorization', `Bearer ${token}`)
  }
  const url = path.startsWith('http') ? path : `${API_V1_BASE}${path}`
  return fetch(url, { ...options, headers })
}
