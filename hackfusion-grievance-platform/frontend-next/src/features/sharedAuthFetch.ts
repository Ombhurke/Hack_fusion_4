import { API_V1_BASE } from '@/lib/config/env'
import { getCurrentAccessToken } from '../services/authService'

export { API_V1_BASE }

/**
 * Shared authenticated fetch helper for feature modules.
 * Strictly uses the active verified Supabase session access token.
 */
export async function featureAuthFetch(
  path: string,
  options: RequestInit = {},
): Promise<Response> {
  const token = (await getCurrentAccessToken().catch(() => null)) || ''

  const headers = new Headers(options.headers || {})
  if (token) {
    headers.set('Authorization', `Bearer ${token}`)
  }
  const url = path.startsWith('http') ? path : `${API_V1_BASE}${path}`
  return fetch(url, { ...options, headers })
}
