import fs from 'node:fs'
import path from 'node:path'
import type { NextConfig } from 'next'

/**
 * Strict allowlist of browser-safe public variables only.
 * Never load backend secrets (service role keys, DB URLs, HMAC secrets,
 * WhatsApp/SMTP/Twilio/ElevenLabs/n8n/LLM credentials) into Next.js config.
 */
const PUBLIC_ENV_ALLOWLIST: Array<[nextKey: string, viteFallbackKey: string]> = [
  ['NEXT_PUBLIC_API_BASE_URL', 'VITE_API_BASE_URL'],
  ['NEXT_PUBLIC_SUPABASE_URL', 'VITE_SUPABASE_URL'],
  ['NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY', 'VITE_SUPABASE_PUBLISHABLE_KEY'],
  ['NEXT_PUBLIC_EXTENSION_ID', 'VITE_EXTENSION_ID'],
  ['NEXT_PUBLIC_MAP_TILE_URL', 'VITE_MAP_TILE_URL'],
  ['NEXT_PUBLIC_MAP_TILE_ATTRIBUTION', 'VITE_MAP_TILE_ATTRIBUTION'],
]

function parseAllowlistedDotenv(filePath: string): Record<string, string> {
  if (!fs.existsSync(filePath)) return {}
  const allowSet = new Set<string>(PUBLIC_ENV_ALLOWLIST.flatMap(([a, b]) => [a, b]))
  const values: Record<string, string> = {}
  const lines = fs.readFileSync(filePath, 'utf8').split(/\r?\n/)
  for (const rawLine of lines) {
    const line = rawLine.trim()
    if (!line || line.startsWith('#') || !line.includes('=')) continue
    const eqIndex = line.indexOf('=')
    const key = line.slice(0, eqIndex).trim()
    if (!allowSet.has(key)) continue
    let val = line.slice(eqIndex + 1).trim()
    if (
      val.length >= 2 &&
      ((val.startsWith('"') && val.endsWith('"')) || (val.startsWith("'") && val.endsWith("'")))
    ) {
      val = val.slice(1, -1)
    }
    if (val) values[key] = val
  }
  return values
}

function loadPublicEnvBridge(): Record<string, string> {
  const repoRootEnv = parseAllowlistedDotenv(path.resolve(process.cwd(), '..', '.env'))
  const localEnv = parseAllowlistedDotenv(path.resolve(process.cwd(), '.env.local'))
  const resolved: Record<string, string> = {}

  for (const [nextKey, viteKey] of PUBLIC_ENV_ALLOWLIST) {
    const value =
      process.env[nextKey] ||
      localEnv[nextKey] ||
      repoRootEnv[nextKey] ||
      process.env[viteKey] ||
      localEnv[viteKey] ||
      repoRootEnv[viteKey] ||
      ''
    if (value) {
      resolved[nextKey] = value
    }
  }
  return resolved
}

const publicEnv = loadPublicEnvBridge()

const nextConfig: NextConfig = {
  reactStrictMode: true,
  poweredByHeader: false,
  turbopack: {
    root: process.cwd(),
  },
  // CRITICAL: Preserve original image bytes without recompression or metadata stripping.
  images: {
    unoptimized: true,
  },
  // Expose strictly allowlisted public variables to client/server bundles.
  env: publicEnv,
  async headers() {
    return [
      {
        source: '/(.*)',
        headers: [
          { key: 'X-Content-Type-Options', value: 'nosniff' },
          { key: 'Referrer-Policy', value: 'strict-origin-when-cross-origin' },
          { key: 'X-Frame-Options', value: 'SAMEORIGIN' },
        ],
      },
    ]
  },
}

export default nextConfig
