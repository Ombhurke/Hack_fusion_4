import { createClient, type SupabaseClient } from '@supabase/supabase-js'
import { getSupabasePublishableKey, getSupabaseUrl } from './config/env'

let cachedClient: SupabaseClient | null = null

export function isSupabaseAuthConfigured(): boolean {
  return Boolean(getSupabaseUrl() && getSupabasePublishableKey())
}

export function getMagicLinkRedirectUrl(): string {
  if (typeof window !== 'undefined' && window.location?.origin) {
    return `${window.location.origin}/auth/callback`
  }
  return 'http://127.0.0.1:3000/auth/callback'
}

export function getSupabaseClient(): SupabaseClient | null {
  if (!isSupabaseAuthConfigured()) {
    return null
  }
  if (!cachedClient) {
    cachedClient = createClient(getSupabaseUrl(), getSupabasePublishableKey(), {
      auth: {
        flowType: 'pkce',
        autoRefreshToken: true,
        persistSession: true,
        // Auth callback exchange is handled once deterministically by authService
        // to avoid React StrictMode / double-exchange PKCE code_verifier races.
        detectSessionInUrl: false,
      },
    })
  }
  return cachedClient
}
