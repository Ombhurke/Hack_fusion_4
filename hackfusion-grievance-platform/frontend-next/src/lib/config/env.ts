/**
 * Centralized public runtime environment configuration for the LokSuno Next.js frontend.
 *
 * SECURITY INVARIANT:
 * - Only `NEXT_PUBLIC_*` browser-safe variables are read here using static property access
 *   so Next.js (Turbopack / Webpack) can inline them cleanly at build time.
 * - Never read or expose backend secrets (service role keys, DB URLs, HMAC secrets,
 *   SMTP passwords, WhatsApp tokens, Twilio/ElevenLabs/n8n/LLM credentials).
 */

const LOCAL_HOSTNAMES = new Set(['localhost', '127.0.0.1', '0.0.0.0', '::1', '[::1]'])

function isLocalHostname(hostname: string): boolean {
  const lower = hostname.trim().toLowerCase()
  return LOCAL_HOSTNAMES.has(lower) || lower.endsWith('.local')
}

function normalizeUrl(raw: string): string {
  return raw.trim().replace(/\/+$/, '')
}

/**
 * Resolves the FastAPI backend base URL (origin only, no trailing slash).
 * Enforces HTTPS + non-localhost when running in a non-local browser origin.
 */
export function resolveApiBaseUrl(): string {
  const configured = normalizeUrl(process.env.NEXT_PUBLIC_API_BASE_URL ?? '')

  if (configured) {
    const isRemoteBrowser =
      typeof window !== 'undefined' &&
      Boolean(window.location?.hostname) &&
      !isLocalHostname(window.location.hostname)

    if (isRemoteBrowser) {
      let parsed: URL
      try {
        parsed = new URL(configured)
      } catch {
        throw new Error('NEXT_PUBLIC_API_BASE_URL must be a valid HTTPS URL in production.')
      }
      if (parsed.protocol !== 'https:') {
        throw new Error('NEXT_PUBLIC_API_BASE_URL must use HTTPS in production.')
      }
      if (isLocalHostname(parsed.hostname)) {
        throw new Error('NEXT_PUBLIC_API_BASE_URL cannot point to localhost or .local in production.')
      }
    }
    return configured
  }

  const isRemoteBrowser =
    typeof window !== 'undefined' &&
    Boolean(window.location?.hostname) &&
    !isLocalHostname(window.location.hostname)

  if (isRemoteBrowser) {
    throw new Error('NEXT_PUBLIC_API_BASE_URL must be explicitly configured for production deployments.')
  }

  return 'http://127.0.0.1:8000'
}

export const API_BASE_URL = resolveApiBaseUrl()
export const API_V1_BASE = `${API_BASE_URL}/api/v1`

export function getSupabaseUrl(): string {
  return (process.env.NEXT_PUBLIC_SUPABASE_URL ?? '').trim()
}

export function getSupabasePublishableKey(): string {
  return (process.env.NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY ?? '').trim()
}

export function getExtensionId(): string {
  return (process.env.NEXT_PUBLIC_EXTENSION_ID ?? '').trim() || 'pndlgcedhndpojencbbliielgkiemilo'
}

export function getMapTileUrl(): string {
  return (
    (process.env.NEXT_PUBLIC_MAP_TILE_URL ?? '').trim() ||
    'https://tile.openstreetmap.org/{z}/{x}/{y}.png'
  )
}

export function getMapTileAttribution(): string {
  return (
    (process.env.NEXT_PUBLIC_MAP_TILE_ATTRIBUTION ?? '').trim() ||
    '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors'
  )
}

export const PUBLIC_BASE_PATH = '/'

export function isDevRuntime(): boolean {
  return process.env.NODE_ENV !== 'production'
}

export function isTestRuntime(): boolean {
  return process.env.NODE_ENV === 'test'
}
