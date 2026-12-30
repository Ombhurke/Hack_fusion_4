import enCatalog from './locales/en.json'
import hiCatalog from './locales/hi.json'
import mrCatalog from './locales/mr.json'
import { flattenCatalog } from './i18n'

const CACHE_PREFIX = 'loksuno.tx_cache.v1.'
const MAX_CACHE_ENTRIES = 2500
const BATCH_DELIMITER = '\n[[[LKS]]]\n'
const BATCH_MAX_CHARS = 1400
const BATCH_MAX_ITEMS = 18

type TranslationDict = Map<string, string>

// Lazy-built offline reverse dictionaries from the verified en/hi/mr JSON catalogs
let builtReverseDicts: Record<string, TranslationDict> | null = null

const EXTRA_PHRASE_DICT: Record<string, Record<string, string>> = {
  hi: {
    'Services': 'सेवाएँ',
    'Track Grievance': 'शिकायत ट्रैक करें',
    'How It Works': 'यह कैसे काम करता है',
    'Help & Support': 'सहायता और समर्थन',
    'Public website': 'सार्वजनिक वेबसाइट',
    'Sign in': 'साइन इन करें',
    'Sign In': 'साइन इन करें',
    'Register': 'पंजीकरण करें',
    'Create account': 'खाता बनाएँ',
    'Create Account': 'खाता बनाएँ',
    'Privacy Policy': 'गोपनीयता नीति',
    'Terms of Use': 'उपयोग की शर्तें',
    'Accessibility': 'सुलभता',
    'Accessibility Statement': 'सुलभता विवरण',
    'Return Home': 'होम पर लौटें',
    'Browse Services': 'सेवाएँ देखें',
    'Reload page': 'पेज पुनः लोड करें',
    'Page not found': 'पेज नहीं मिला',
    'Unable to load this screen': 'यह स्क्रीन लोड करने में असमर्थ',
    'Loading...': 'लोड हो रहा है...',
    'Loading page': 'पेज लोड हो रहा है',
    'OFFICER WORKSPACE': 'अधिकारी कार्यक्षेत्र',
    'CITIZEN WORKSPACE': 'नागरिक कार्यक्षेत्र',
    'Maharashtra Civic Redressal': 'महाराष्ट्र नागरिक निवारण',
    'Home': 'होम',
    'Report an issue': 'समस्या की रिपोर्ट करें',
    'My grievances': 'मेरी शिकायतें',
    'AI Assistant': 'AI सहायक',
    'Map View': 'मानचित्र दृश्य',
    'Water Supply': 'जल आपूर्ति',
    'Roads': 'सड़कें',
    'Sanitation': 'स्वच्छता',
    'Electricity': 'बिजली',
    'Street Lighting': 'स्ट्रीट लाइटिंग',
    'Public Safety': 'सार्वजनिक सुरक्षा',
    'Smart Governance': 'स्मार्ट शासन',
    'Utilities': 'उपयोगिताएँ',
    'Infrastructure': 'बुनियादी ढाँचा',
    'Public Health': 'जन स्वास्थ्य',
    'Energy': 'ऊर्जा',
    'Sustainability': 'स्थिरता',
    'Civic Care': 'नागरिक सेवा',
    'Your': 'आपकी',
    'Concerns': 'चिंताओं',
    'Deserve': 'को मिलता है',
    'Action.': 'समाधान।',
    'File a Grievance': 'शिकायत दर्ज करें',
    'Administrator Sign In': 'प्रशासक साइन इन',
    'Email address': 'ईमेल पता',
    'Password': 'पासवर्ड',
    'Submitting...': 'सबमिट हो रहा है...',
    'Contractor Portal': 'ठेकेदार पोर्टल',
    'Accept': 'स्वीकार करें',
    'Reject': 'अस्वीकार करें',
    'Start Work': 'कार्य शुरू करें',
    'Upload Evidence': 'साक्ष्य अपलोड करें',
    'Connect the LokSuno extension': 'लोकसुनो एक्सटेंशन कनेक्ट करें',
    'Connect account': 'खाता कनेक्ट करें',
    'Checking your sign-in…': 'आपका साइन-इन जाँचा जा रहा है…',
    '404 · Route Not Found': '404 · रूट नहीं मिला',
    'Public Redacted Execution Trace': 'सार्वजनिक संपादित निष्पादन ट्रेस',
    'Privacy': 'गोपनीयता',
    'Terms of use': 'उपयोग की शर्तें',
    'Help': 'सहायता',
    'Admin sign-in': 'प्रशासक साइन-इन',
    'Emergency 112': 'आपातकाल 112',
    'Close': 'बंद करें',
    'Call me': 'मुझे कॉल करें',
  },
  mr: {
    'Services': 'सेवा',
    'Track Grievance': 'तक्रार ट्रॅक करा',
    'How It Works': 'हे कसे कार्य करते',
    'Help & Support': 'मदत व सहाय्य',
    'Public website': 'सार्वजनिक संकेतस्थळ',
    'Sign in': 'साइन इन करा',
    'Sign In': 'साइन इन करा',
    'Register': 'नोंदणी करा',
    'Create account': 'खाते तयार करा',
    'Create Account': 'खाते तयार करा',
    'Privacy Policy': 'गोपनीयता धोरण',
    'Terms of Use': 'वापराच्या अटी',
    'Accessibility': 'सुलभता',
    'Accessibility Statement': 'सुलभता विधान',
    'Return Home': 'होमवर परत जा',
    'Browse Services': 'सेवा पहा',
    'Reload page': 'पृष्ठ पुन्हा लोड करा',
    'Page not found': 'पृष्ठ सापडले नाही',
    'Unable to load this screen': 'ही स्क्रीन लोड करता आली नाही',
    'Loading...': 'लोड होत आहे...',
    'Loading page': 'पृष्ठ लोड होत आहे',
    'OFFICER WORKSPACE': 'अधिकारी कार्यक्षेत्र',
    'CITIZEN WORKSPACE': 'नागरिक कार्यक्षेत्र',
    'Maharashtra Civic Redressal': 'महाराष्ट्र नागरिक निवारण',
    'Home': 'होम',
    'Report an issue': 'समस्या नोंदवा',
    'My grievances': 'माझ्या तक्रारी',
    'AI Assistant': 'AI सहाय्यक',
    'Map View': 'नकाशा दृश्य',
    'Water Supply': 'पाणीपुरवठा',
    'Roads': 'रस्ते',
    'Sanitation': 'स्वच्छता',
    'Electricity': 'वीज',
    'Street Lighting': 'पथदिवे',
    'Public Safety': 'सार्वजनिक सुरक्षा',
    'Smart Governance': 'स्मार्ट शासन',
    'Utilities': 'सुविधा',
    'Infrastructure': 'पायाभूत सुविधा',
    'Public Health': 'सार्वजनिक आरोग्य',
    'Energy': 'ऊर्जा',
    'Sustainability': 'शाश्वतता',
    'Civic Care': 'नागरिक सेवा',
    'Your': 'तुमच्या',
    'Concerns': 'समस्यांना',
    'Deserve': 'मिळते',
    'Action.': 'उपाययोजना.',
    'File a Grievance': 'तक्रार दाखल करा',
    'Administrator Sign In': 'प्रशासक साइन इन',
    'Email address': 'ईमेल पत्ता',
    'Password': 'पासवर्ड',
    'Submitting...': 'सबमिट होत आहे...',
    'Contractor Portal': 'कंत्राटदार पोर्टल',
    'Accept': 'स्वीकार करा',
    'Reject': 'नाकारा',
    'Start Work': 'काम सुरू करा',
    'Upload Evidence': 'पुरावा अपलोड करा',
    'Connect the LokSuno extension': 'लोकसुनो एक्स्टेंशन कनेक्ट करा',
    'Connect account': 'खाते कनेक्ट करा',
    'Checking your sign-in…': 'तुमचा साइन-इन तपासला जात आहे…',
    '404 · Route Not Found': '404 · मार्ग सापडला नाही',
    'Public Redacted Execution Trace': 'सार्वजनिक संपादित अंमलबजावणी ट्रेस',
    'Privacy': 'गोपनीयता',
    'Terms of use': 'वापराच्या अटी',
    'Help': 'मदत',
    'Admin sign-in': 'प्रशासक साइन-इन',
    'Emergency 112': 'आणीबाणी 112',
    'Close': 'बंद करा',
    'Call me': 'मला कॉल करा',
  },
}

function getReverseDict(targetLang: string): TranslationDict {
  if (!builtReverseDicts) {
    builtReverseDicts = {}
    const enFlat = flattenCatalog(enCatalog as unknown as Record<string, unknown>)
    const locales: Array<[string, Record<string, unknown>]> = [
      ['hi', hiCatalog as unknown as Record<string, unknown>],
      ['mr', mrCatalog as unknown as Record<string, unknown>],
    ]
    for (const [code, catalog] of locales) {
      const targetFlat = flattenCatalog(catalog)
      const map: TranslationDict = new Map()
      for (const [key, enVal] of Object.entries(enFlat)) {
        const cleanEn = enVal.trim()
        const targetVal = targetFlat[key]?.trim()
        if (!cleanEn || !targetVal || cleanEn === targetVal) continue
        // Skip templates with interpolation placeholders
        if (/\{\w+\}/.test(cleanEn)) continue
        if (cleanEn.length < 2) continue
        if (!map.has(cleanEn)) {
          map.set(cleanEn, targetVal)
        }
      }
      const extras = EXTRA_PHRASE_DICT[code]
      if (extras) {
        for (const [enText, tx] of Object.entries(extras)) {
          map.set(enText.trim(), tx)
        }
      }
      builtReverseDicts[code] = map
    }
  }
  return builtReverseDicts[targetLang] ?? new Map()
}

// Persistent localStorage cache per language
const memoryCaches = new Map<string, Map<string, string>>()
const dirtyCaches = new Set<string>()
let persistTimer: ReturnType<typeof setTimeout> | null = null

function getCache(lang: string): Map<string, string> {
  let cache = memoryCaches.get(lang)
  if (!cache) {
    cache = new Map<string, string>()
    if (typeof window !== 'undefined') {
      try {
        const raw = window.localStorage.getItem(`${CACHE_PREFIX}${lang}`)
        if (raw) {
          const parsed = JSON.parse(raw) as Record<string, string>
          for (const [k, v] of Object.entries(parsed)) {
            if (typeof v === 'string' && v.trim()) {
              cache.set(k, v)
            }
          }
        }
      } catch {
        // Ignore corrupted or blocked storage
      }
    }
    memoryCaches.set(lang, cache)
  }
  return cache
}

function schedulePersistCache(lang: string): void {
  dirtyCaches.add(lang)
  if (persistTimer || typeof window === 'undefined') return
  persistTimer = setTimeout(() => {
    persistTimer = null
    for (const code of Array.from(dirtyCaches)) {
      dirtyCaches.delete(code)
      const cache = memoryCaches.get(code)
      if (!cache) continue
      // Cap size by keeping the most recent entries
      if (cache.size > MAX_CACHE_ENTRIES) {
        const entries = Array.from(cache.entries()).slice(-MAX_CACHE_ENTRIES)
        cache.clear()
        for (const [k, v] of entries) cache.set(k, v)
      }
      try {
        const obj: Record<string, string> = {}
        cache.forEach((v, k) => {
          obj[k] = v
        })
        window.localStorage.setItem(`${CACHE_PREFIX}${code}`, JSON.stringify(obj))
      } catch {
        // Ignore storage quota errors
      }
    }
  }, 400)
}

/**
 * Returns true if the text should be skipped by machine translation
 * (codes, IDs, URLs, emails, pure numbers, single punctuation, brand word).
 */
export function shouldSkipTranslation(rawText: string): boolean {
  const text = rawText.trim()
  if (text.length < 2) return true
  // Must contain at least one ASCII letter (if already in Devanagari/Tamil/etc., skip!)
  if (!/[A-Za-z]/.test(text)) return true
  // Preserve brand mark alone
  if (text === 'LokSuno' || text === 'LokSuno.ai') return true
  // Skip URLs, emails, file paths
  if (/^(https?:\/\/|www\.|mailto:|tel:)/i.test(text)) return true
  if (/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(text)) return true
  if (/^\/[a-zA-Z0-9/_-]*$/.test(text)) return true
  // Skip tracking IDs, UUIDs, pure codes (e.g. GRV-2026-000123, C003, D002, WTR, RDS)
  if (/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(text)) return true
  if (/^(GRV|INC|REF|WO|TASK|RUN|EVT|CTR)-[A-Z0-9-]+$/i.test(text)) return true
  if (/^[A-Z0-9_-]{2,6}$/.test(text) && /\d/.test(text)) return true
  // Skip short ALL-CAPS abbreviations/codes like API, SLA, GPS, OTP, CSV, PDF, WTR, RDS, ELC, SAN, ENV, ANM, IST, UTC
  if (/^(API|SLA|GPS|OTP|CSV|PDF|PNG|JPG|SVG|URL|ID|AI|ML|UI|UX|RLS|RBAC|IST|UTC|HTTP|HTTPS|JSON|SQL|WTR|RDS|ELC|SAN|ENV|ANM|DAO|DAG|SMS|OTP|PII|FAQ|OK|AM|PM|HRS|KM|MM|CM)$/.test(text)) {
    return true
  }
  // Skip CSS/date/number patterns
  if (/^[\d\s.,:%+\-/()[\]#₹$€£]+$/.test(text)) return true
  // Skip strings that are overwhelmingly non-Latin (already translated via native catalog)
  const latinCount = (text.match(/[A-Za-z]/g) ?? []).length
  const nonLatinLetterCount = (text.match(/[^\u0000-\u007F\s\d.,;:!?()[\]{}'"`~@#$%^&*+=\-_\\/|<>₹—–…·•°]/g) ?? []).length
  if (nonLatinLetterCount > 0 && nonLatinLetterCount >= latinCount) return true
  return false
}

export function lookupCachedOrDict(text: string, targetLang: string): string | null {
  const clean = text.trim()
  if (!clean) return null
  const dict = getReverseDict(targetLang)
  const dictHit = dict.get(clean)
  if (dictHit) return dictHit
  const cache = getCache(targetLang)
  return cache.get(clean) ?? null
}

function storeCached(targetLang: string, source: string, translated: string): void {
  const cleanSrc = source.trim()
  const cleanTx = translated.trim()
  if (!cleanSrc || !cleanTx) return
  const cache = getCache(targetLang)
  cache.set(cleanSrc, cleanTx)
  schedulePersistCache(targetLang)
}

function isTestMode(): boolean {
  try {
    return import.meta.env?.MODE === 'test'
  } catch {
    return false
  }
}

async function fetchGoogleTranslateText(text: string, targetLang: string, signal?: AbortSignal): Promise<string | null> {
  const url =
    `https://translate.googleapis.com/translate_a/single?client=gtx&sl=en&tl=${encodeURIComponent(targetLang)}&dt=t&q=${encodeURIComponent(text)}`
  const res = await fetch(url, { signal })
  if (!res.ok) return null
  const data = (await res.json()) as unknown
  if (!Array.isArray(data) || !Array.isArray(data[0])) return null
  const parts: string[] = []
  for (const segment of data[0] as unknown[]) {
    if (Array.isArray(segment) && typeof segment[0] === 'string') {
      parts.push(segment[0])
    }
  }
  const joined = parts.join('')
  return joined.trim() ? joined : null
}

async function fetchMyMemoryText(text: string, targetLang: string, signal?: AbortSignal): Promise<string | null> {
  const url =
    `https://api.mymemory.translated.net/get?q=${encodeURIComponent(text)}&langpair=${encodeURIComponent(`en|${targetLang}`)}`
  const res = await fetch(url, { signal })
  if (!res.ok) return null
  const data = (await res.json()) as { responseData?: { translatedText?: string } }
  const tx = data?.responseData?.translatedText
  return typeof tx === 'string' && tx.trim() ? tx.trim() : null
}

const inFlightRequests = new Map<string, Promise<string | null>>()

/**
 * Translates a batch of unique English strings into `targetLang`.
 * Returns a Map<originalTrimmedString, translatedString>.
 */
export async function translateStringsBatch(
  texts: string[],
  targetLang: string,
  options?: { signal?: AbortSignal; allowInTest?: boolean },
): Promise<Map<string, string>> {
  const result = new Map<string, string>()
  if (!targetLang || targetLang === 'en') return result

  const missing: string[] = []
  const seen = new Set<string>()

  for (const raw of texts) {
    const clean = raw.trim()
    if (!clean || seen.has(clean) || shouldSkipTranslation(clean)) continue
    seen.add(clean)
    const hit = lookupCachedOrDict(clean, targetLang)
    if (hit !== null) {
      result.set(clean, hit)
    } else {
      missing.push(clean)
    }
  }

  if (missing.length === 0) return result
  if (isTestMode() && !options?.allowInTest) return result
  if (typeof fetch !== 'function') return result

  // Group missing strings into safe size-bounded chunks
  const chunks: string[][] = []
  let current: string[] = []
  let currentLen = 0
  for (const item of missing) {
    const addLen = item.length + BATCH_DELIMITER.length
    if (current.length > 0 && (current.length >= BATCH_MAX_ITEMS || currentLen + addLen > BATCH_MAX_CHARS)) {
      chunks.push(current)
      current = []
      currentLen = 0
    }
    current.push(item)
    currentLen += addLen
  }
  if (current.length > 0) chunks.push(current)

  for (const chunk of chunks) {
    if (options?.signal?.aborted) break

    if (chunk.length === 1) {
      const single = chunk[0]
      const key = `${targetLang}::${single}`
      let p = inFlightRequests.get(key)
      if (!p) {
        p = (async () => {
          try {
            const g = await fetchGoogleTranslateText(single, targetLang, options?.signal)
            if (g) return g
          } catch {
            // Fall through to MyMemory
          }
          try {
            return await fetchMyMemoryText(single, targetLang, options?.signal)
          } catch {
            return null
          }
        })()
        inFlightRequests.set(key, p)
        void p.finally(() => inFlightRequests.delete(key))
      }
      const tx = await p
      if (tx) {
        storeCached(targetLang, single, tx)
        result.set(single, tx)
      }
      continue
    }

    const combined = chunk.join(BATCH_DELIMITER)
    let splitOk = false
    try {
      const translatedCombined = await fetchGoogleTranslateText(combined, targetLang, options?.signal)
      if (translatedCombined) {
        // Split flexibly in case spaces around delimiter shifted
        const parts = translatedCombined.split(/\s*\[\[\[LKS\]\]\]\s*/i)
        if (parts.length === chunk.length) {
          splitOk = true
          for (let i = 0; i < chunk.length; i += 1) {
            const tx = parts[i].trim()
            if (tx) {
              storeCached(targetLang, chunk[i], tx)
              result.set(chunk[i], tx)
            }
          }
        }
      }
    } catch {
      // Fallback below
    }

    if (!splitOk && !options?.signal?.aborted) {
      // Translate items individually in parallel (small bounded concurrency via chunk)
      await Promise.all(
        chunk.map(async (item) => {
          try {
            const tx =
              (await fetchGoogleTranslateText(item, targetLang, options?.signal)) ??
              (await fetchMyMemoryText(item, targetLang, options?.signal))
            if (tx) {
              storeCached(targetLang, item, tx)
              result.set(item, tx)
            }
          } catch {
            // Skip failed item quietly
          }
        }),
      )
    }
  }

  return result
}

export function clearTranslationCachesForTests(): void {
  memoryCaches.clear()
  dirtyCaches.clear()
  builtReverseDicts = null
  if (persistTimer) {
    clearTimeout(persistTimer)
    persistTimer = null
  }
}
