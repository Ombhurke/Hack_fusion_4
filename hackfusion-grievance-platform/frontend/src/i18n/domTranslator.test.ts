import { afterEach, describe, expect, it, vi } from 'vitest'
import { startDomTranslation, stopDomTranslation } from './domTranslator'
import {
  clearTranslationCachesForTests,
  lookupCachedOrDict,
  shouldSkipTranslation,
  translateStringsBatch,
} from './translationService'

describe('Universal React-safe DOM translation engine', () => {
  afterEach(() => {
    stopDomTranslation(true)
    clearTranslationCachesForTests()
    document.body.innerHTML = ''
    window.localStorage.clear()
    vi.restoreAllMocks()
  })

  it('skips non-translatable tokens, IDs, URLs, emails, and non-Latin text', () => {
    expect(shouldSkipTranslation('LokSuno')).toBe(true)
    expect(shouldSkipTranslation('GRV-2026-000123')).toBe(true)
    expect(shouldSkipTranslation('https://loksuno.in/track')).toBe(true)
    expect(shouldSkipTranslation('citizen@example.com')).toBe(true)
    expect(shouldSkipTranslation('12345')).toBe(true)
    expect(shouldSkipTranslation('SLA')).toBe(true)
    expect(shouldSkipTranslation('नागरिक शिकायत पोर्टल')).toBe(true)
    expect(shouldSkipTranslation('Track Grievance')).toBe(false)
    expect(shouldSkipTranslation('Administrator Sign In')).toBe(false)
  })

  it('translates hardcoded UI text and attributes offline via verified reverse dictionary and restores cleanly', async () => {
    document.body.innerHTML = `
      <main>
        <h1 id="title">Track Grievance</h1>
        <button id="btn" aria-label="Close">Sign in</button>
        <input id="inp" placeholder="Email address" />
        <p id="ref" class="notranslate">Track Grievance</p>
        <code id="code">Sign in</code>
        <p id="id">GRV-2026-000123</p>
      </main>
    `

    expect(lookupCachedOrDict('Track Grievance', 'hi')).toBe('शिकायत ट्रैक करें')
    expect(lookupCachedOrDict('Track Grievance', 'mr')).toBe('तक्रार ट्रॅक करा')

    startDomTranslation('hi')
    await Promise.resolve()

    expect(document.getElementById('title')?.textContent).toBe('शिकायत ट्रैक करें')
    expect(document.getElementById('btn')?.textContent).toBe('साइन इन करें')
    expect(document.getElementById('btn')?.getAttribute('aria-label')).toBe('बंद करें')
    expect(document.getElementById('inp')?.getAttribute('placeholder')).toBe('ईमेल पता')

    // Protected nodes remain untouched
    expect(document.getElementById('ref')?.textContent).toBe('Track Grievance')
    expect(document.getElementById('code')?.textContent).toBe('Sign in')
    expect(document.getElementById('id')?.textContent).toBe('GRV-2026-000123')

    // Zero <font> wrapper tags inserted (React 19 safe)
    expect(document.querySelectorAll('font').length).toBe(0)

    // Switch to Marathi directly
    startDomTranslation('mr')
    await Promise.resolve()
    expect(document.getElementById('title')?.textContent).toBe('तक्रार ट्रॅक करा')
    expect(document.getElementById('inp')?.getAttribute('placeholder')).toBe('ईमेल पत्ता')

    // Restore back to English
    stopDomTranslation(true)
    expect(document.getElementById('title')?.textContent).toBe('Track Grievance')
    expect(document.getElementById('btn')?.textContent).toBe('Sign in')
    expect(document.getElementById('btn')?.getAttribute('aria-label')).toBe('Close')
    expect(document.getElementById('inp')?.getAttribute('placeholder')).toBe('Email address')
  })

  it('batches live translation requests and caches results per language', async () => {
    const fetchMock = vi.spyOn(globalThis, 'fetch').mockResolvedValueOnce(
      new Response(
        JSON.stringify([[['தனிப்பயன் தலைப்பு\n[[[LKS]]]\nசேவை விவரம்']]]),
        { status: 200 },
      ),
    )

    const result = await translateStringsBatch(
      ['Custom Heading One', 'Service Description Two'],
      'ta',
      { allowInTest: true },
    )

    expect(fetchMock).toHaveBeenCalledTimes(1)
    expect(result.get('Custom Heading One')).toBe('தனிப்பயன் தலைப்பு')
    expect(result.get('Service Description Two')).toBe('சேவை விவரம்')

    // Second call hits cache without another network request
    const cached = await translateStringsBatch(
      ['Custom Heading One', 'Service Description Two'],
      'ta',
      { allowInTest: true },
    )
    expect(fetchMock).toHaveBeenCalledTimes(1)
    expect(cached.get('Custom Heading One')).toBe('தனிப்பயன் தலைப்பு')
  })
})
