import { afterEach, describe, expect, it, vi } from 'vitest'
import {
  getExtensionId,
  getMapTileUrl,
  getSupabasePublishableKey,
  getSupabaseUrl,
  resolveApiBaseUrl,
} from './env'

describe('Next.js centralized public env config', () => {
  const originalEnv = { ...process.env }

  afterEach(() => {
    process.env = { ...originalEnv }
    vi.unstubAllGlobals()
  })

  it('defaults API base URL to local FastAPI origin in local development/test', () => {
    delete process.env.NEXT_PUBLIC_API_BASE_URL
    expect(resolveApiBaseUrl()).toBe('http://127.0.0.1:8000')
  })

  it('strips trailing slashes from configured NEXT_PUBLIC_API_BASE_URL', () => {
    process.env.NEXT_PUBLIC_API_BASE_URL = 'https://api.loksuno.example///'
    expect(resolveApiBaseUrl()).toBe('https://api.loksuno.example')
  })

  it('rejects HTTP and localhost API URLs on remote browser origins', () => {
    vi.stubGlobal('window', { location: { hostname: 'portal.loksuno.gov.in' } })

    process.env.NEXT_PUBLIC_API_BASE_URL = 'http://api.loksuno.gov.in'
    expect(() => resolveApiBaseUrl()).toThrow(/HTTPS/)

    process.env.NEXT_PUBLIC_API_BASE_URL = 'https://localhost:8000'
    expect(() => resolveApiBaseUrl()).toThrow(/localhost/)

    process.env.NEXT_PUBLIC_API_BASE_URL = 'https://127.0.0.1:8000'
    expect(() => resolveApiBaseUrl()).toThrow(/localhost/)

    delete process.env.NEXT_PUBLIC_API_BASE_URL
    expect(() => resolveApiBaseUrl()).toThrow(/explicitly configured/)
  })

  it('allows valid HTTPS non-localhost API URLs on remote browser origins', () => {
    vi.stubGlobal('window', { location: { hostname: 'portal.loksuno.gov.in' } })
    process.env.NEXT_PUBLIC_API_BASE_URL = 'https://api.loksuno.gov.in/'
    expect(resolveApiBaseUrl()).toBe('https://api.loksuno.gov.in')
  })

  it('reads public Supabase, extension, and map tile values safely with defaults', () => {
    process.env.NEXT_PUBLIC_SUPABASE_URL = ' https://demo.supabase.co '
    process.env.NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY = ' sb_publishable_demo '
    expect(getSupabaseUrl()).toBe('https://demo.supabase.co')
    expect(getSupabasePublishableKey()).toBe('sb_publishable_demo')
    expect(getExtensionId()).toBe('pndlgcedhndpojencbbliielgkiemilo')
    expect(getMapTileUrl()).toContain('openstreetmap.org')
  })
})
