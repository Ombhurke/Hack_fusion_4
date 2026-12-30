import { prepareCaseDraft } from '../ai-case/api'
import { reverseGeocodeCoordinates } from '../../services/loksunoApi'
import type { CategoryMasterItem, JurisdictionItem, LanguageCode } from '../../types/citizen'
import type { AgentGpsPayload } from './grievanceDraftBridge'
import type { PrefilledGrievanceDraft } from './supportTypes'

export interface ConversationSnippet {
  role: 'citizen' | 'assistant'
  content: string
}

export interface DetectedLocationResult {
  locationOn: boolean
  permissionState?: 'granted' | 'denied' | 'unavailable'
  gpsLocation?: AgentGpsPayload
  addressText?: string
  fullDisplayAddress?: string
}

const PLACEHOLDER_LOCALITIES = new Set([
  'current gps location',
  'gps location',
  'current location',
  'live location',
  'user location',
  'my location',
  'location',
  'unknown',
  'not provided',
  'not specified',
  'n/a',
  'na',
  'none',
  'null',
])

const PRIVACY_META_CLAUSE_REGEX =
  /(?:[,;.\s]+(?:and|also|please)?\s*)?(?:don['’]?t|do\s+not|never)\s+save\b.*$/i

const OFF_TOPIC_TAIL_CLAUSE_REGEX =
  /(?:[,;.\s]+(?:and|also|plus|then)\s+(?:also\s+)?(?:please\s+)?(?:order|buy|purchase|shop|book\s+(?:a\s+)?(?:ticket|cab|ride|flight|hotel|movie|pizza|food)|deliver|get\s+me\s+(?:a|two|\d+)|play\s+(?:a\s+)?song|tell\s+(?:me\s+)?a\s+joke|write\s+(?:a\s+)?poem)\b.*$)/i

const OFF_TOPIC_STANDALONE_REGEX =
  /^(?:please\s+)?(?:order|buy|purchase|book\s+(?:a\s+)?(?:ticket|cab|ride|flight|hotel|movie|pizza|food)|play\s+(?:a\s+)?song|tell\s+(?:me\s+)?a\s+joke|write\s+(?:a\s+)?poem)\b/i

export function sanitizeLocalityText(raw: string | null | undefined): string {
  const clean = (raw ?? '')
    .replace(PRIVACY_META_CLAUSE_REGEX, '')
    .replace(/[,;.\s]+$/, '')
    .trim()
  if (!clean) return ''
  const normalized = clean.replace(/\s+/g, ' ').toLowerCase()
  return PLACEHOLDER_LOCALITIES.has(normalized) ? '' : clean
}

const META_CHAT_PATTERNS = [
  /^please draft a clear grievance/i,
  /^draft (the )?grievance/i,
  /^fill (the )?grievance/i,
  /^(yes|no|haan|nahi|ok|okay|done|skip|confirm|submit)\b/i,
  /^(?:he+y|hi+|hello|namaste|namaskar)\b[^a-z0-9]*(?:how are you|there|sahayak|ai)?\s*[!.?]*$/i,
  /^use my live gps location\b/i,
  /^detected address:/i,
  /^try again\b/i,
  /^what (?:does that|do you) mean\b/i,
  /\b(?:how (?:can|do) i use|guide me on how|ai feature of this website|navigate this website)\b/i,
]

const GENERIC_PLACEHOLDER_TITLES = new Set([
  'civic grievance draft',
  'grievance draft',
  'new grievance draft',
  'untitled grievance',
  'civic service request',
  'civic grievance',
  'new grievance',
  'grievance',
])

export function isGenericPlaceholderTitle(text: string | null | undefined): boolean {
  const clean = (text ?? '').trim().toLowerCase()
  return !clean || GENERIC_PLACEHOLDER_TITLES.has(clean)
}

const META_PREFIX_REGEX =
  /^(?:please\s+)?(?:draft|fill)(?:\s+(?:a|the))?\s+grievance(?:\s+(?:for\s+me|for\s+this\s+issue))?\s*[:,-]?\s*/i

const CONVERSATIONAL_GREETING_REGEX =
  /^(?:(?:hey|hi|hello|dear|namaste|namaskar)\s*(?:loksuno\s*)?(?:sahayak|सहायक|ai|assistant|bot|sir|madam)?\s*[,!.:-]?\s*)+(?:so\s+|well\s+|actually\s+|please\s+|plz\s+)?/i

export function cleanCitizenIssueStatement(raw: string): string {
  const strippedMeta = raw.trim().replace(META_PREFIX_REGEX, '').trim()
  const strippedGreeting = strippedMeta.replace(CONVERSATIONAL_GREETING_REGEX, '').trim()
  const strippedPrivacy = strippedGreeting.replace(PRIVACY_META_CLAUSE_REGEX, '').trim()
  const strippedOffTopic = strippedPrivacy.replace(OFF_TOPIC_TAIL_CLAUSE_REGEX, '').trim()
  const strippedLeadingFor = strippedOffTopic
    .replace(/^(?:for|about|regarding)\s+(?=\p{L})/iu, '')
    .replace(/[.!?,\s]+$/, '')
    .trim()
  const chosen = strippedLeadingFor || strippedOffTopic || strippedMeta
  if (!chosen || OFF_TOPIC_STANDALONE_REGEX.test(chosen)) return ''
  return chosen.charAt(0).toUpperCase() + chosen.slice(1)
}

export function looksLikeCivicProblem(text: string): boolean {
  const clean = text.trim()
  if (!clean || clean.length < 6) return false
  if (META_CHAT_PATTERNS.some((rx) => rx.test(clean))) return false
  if (/^(?:how|what|where|when|who|can you explain|show me|find my|check my)\b/i.test(clean)) {
    return false
  }
  const letterWords = tokenizeUnicodeWords(clean).filter((tok) => /\p{L}/u.test(tok))
  if (letterWords.length < 2) return false
  return true
}

export function looksLikeDraftOfferReply(replyText: string): boolean {
  return /(?:draft a grievance|draft.*title.*description|submission form|submit a (?:new )?grievance|raise a grievance|file a grievance)/i.test(
    replyText,
  )
}

export function isBoilerplateDraftDescription(text: string | null | undefined): boolean {
  const clean = (text ?? '').trim()
  if (!clean) return false
  return (
    /^civic grievance reported\b/i.test(clean) ||
    /this issue is causing significant inconvenience and concern for local residents/i.test(clean) ||
    /^your grievance regarding\b.*\bhas been (?:fully )?prepared\b/i.test(clean) ||
    /\bhas been (?:fully )?prepared and is ready (?:for you )?to (?:review and )?submit\b/i.test(clean)
  )
}

export function extractCitizenIssueText(messages: ConversationSnippet[]): string {
  const nonMetaLines = messages
    .filter((m) => m.role === 'citizen')
    .map((m) => cleanCitizenIssueStatement(m.content))
    .filter((text) => text.length >= 4 && !META_CHAT_PATTERNS.some((rx) => rx.test(text)))

  // Keep only substantive civic problem statements so off-topic, greeting, GPS-echo,
  // or navigation chat turns never contaminate the drafted grievance text.
  const seen = new Set<string>()
  const civicLines = nonMetaLines
    .filter((text) => looksLikeCivicProblem(text))
    .map((text) => text.replace(/[.!?\s]+$/, '').trim())
    .filter((text) => {
      const key = text.toLowerCase()
      if (!text || seen.has(key)) return false
      seen.add(key)
      return true
    })
  return civicLines.join('. ').trim()
}

export function extractAiDraftFromMessages(messages: ConversationSnippet[]): {
  title?: string
  description?: string
  departmentHint?: string
} {
  for (let i = messages.length - 1; i >= 0; i -= 1) {
    const msg = messages[i]
    if (msg.role !== 'assistant') continue
    const titleMatch = /\*{0,2}Title:\*{0,2}\s*(.+)/i.exec(msg.content)
    const descMatch =
      /\*{0,2}Description:\*{0,2}\s*([\s\S]+?)(?=\n\s*\*{0,2}(?:Suggested Department|Department|Category|Would you like)|$)/i.exec(
        msg.content,
      )
    const deptMatch = /\*{0,2}(?:Suggested )?Department:\*{0,2}\s*(.+)/i.exec(msg.content)
    if (titleMatch?.[1] || descMatch?.[1]) {
      return {
        title: titleMatch?.[1]?.trim().replace(/^\*+|\*+$/g, ''),
        description: descMatch?.[1]?.trim().replace(/^\*+|\*+$/g, ''),
        departmentHint: deptMatch?.[1]?.trim().replace(/^\*+|\*+$/g, ''),
      }
    }
  }
  return {}
}

function buildSmartTitle(issueText: string): string {
  const cleaned = cleanCitizenIssueStatement(issueText).replace(/\s+/g, ' ').trim()
  if (!cleaned) return ''
  const firstClause = cleaned.split(/[.!?\n]/)[0]?.trim() || cleaned
  const sentence = firstClause.charAt(0).toUpperCase() + firstClause.slice(1)
  return sentence.length > 110 ? `${sentence.slice(0, 107).trim()}...` : sentence
}

function buildDetailedDescription(issueText: string, addressHint?: string): string {
  const cleaned = cleanCitizenIssueStatement(issueText).replace(/\s+/g, ' ').replace(/[.]+$/, '')
  if (!cleaned) return ''
  const locationPhrase = addressHint?.trim() ? ` (Location: ${addressHint.trim()})` : ''
  return `${cleaned}${locationPhrase}`
}

export function formatReadableAddressFromReverse(
  displayAddress?: string | null,
  localityHint?: string | null,
): string {
  const cleanDisplay = displayAddress?.replace(/\s+/g, ' ').trim() ?? ''
  if (cleanDisplay) {
    const parts = cleanDisplay
      .split(',')
      .map((p) => p.trim())
      .filter((p) => {
        if (!p) return false
        if (/^india$/i.test(p)) return false
        if (/^maharashtra$/i.test(p)) return false
        if (/^\d{6}$/.test(p)) return false
        if (/^.+ district$/i.test(p)) return false
        return true
      })

    const deduped: string[] = []
    for (const part of parts) {
      if (!deduped.some((existing) => existing.toLowerCase() === part.toLowerCase())) {
        deduped.push(part)
      }
      if (deduped.length >= 4) break
    }
    const joined = deduped.join(', ').trim()
    if (joined.length >= 2) {
      return joined.slice(0, 200)
    }
  }

  return (localityHint ?? cleanDisplay).replace(/\s+/g, ' ').trim().slice(0, 200)
}

export async function generateStructuredDraftText(params: {
  messages: ConversationSnippet[]
  issueOverride?: string
  addressHint?: string
  language: LanguageCode
  hasAuthToken: boolean
  aiDraftReplyText?: string | null
  langGraphDraft?: PrefilledGrievanceDraft | null
}): Promise<{
  title: string
  description: string
  categoryHint?: string
  departmentHint?: string
}> {
  const rawIssue = (params.issueOverride || extractCitizenIssueText(params.messages)).trim()
  const cleanedIssue = cleanCitizenIssueStatement(rawIssue)

  const combinedMessages: ConversationSnippet[] = params.aiDraftReplyText
    ? [...params.messages, { role: 'assistant', content: params.aiDraftReplyText }]
    : params.messages
  const fromChat = extractAiDraftFromMessages(combinedMessages)
  const lgDraft = params.langGraphDraft ?? null
  const lgTitle = lgDraft?.title?.trim() ?? ''
  const rawLgDesc = lgDraft?.description?.trim() ?? ''
  const lgDesc = isBoilerplateDraftDescription(rawLgDesc) ? '' : rawLgDesc
  const chatDesc =
    fromChat.description && !isBoilerplateDraftDescription(fromChat.description)
      ? fromChat.description
      : ''

  let title =
    lgTitle.length >= 5 && !GENERIC_PLACEHOLDER_TITLES.has(lgTitle.toLowerCase())
      ? lgTitle
      : fromChat.title &&
          fromChat.title.length >= 5 &&
          !GENERIC_PLACEHOLDER_TITLES.has(fromChat.title.toLowerCase())
        ? fromChat.title
        : buildSmartTitle(cleanedIssue)

  let description =
    lgDesc.length >= 40
      ? lgDesc
      : chatDesc.length >= 25
        ? chatDesc
        : buildDetailedDescription(cleanedIssue, params.addressHint)

  let categoryHint: string | undefined =
    lgDraft?.subcategory?.trim() ||
    lgDraft?.category_name?.trim() ||
    lgDraft?.category_hint?.trim() ||
    undefined
  let departmentHint = lgDraft?.department_name?.trim() || fromChat.departmentHint

  // If LangGraph or AI reply draft already gave a detailed description & specific title, skip noisy override
  const hasGoodAiDraft = Boolean(
    (lgTitle.length >= 5 && !GENERIC_PLACEHOLDER_TITLES.has(lgTitle.toLowerCase()) && lgDesc.length >= 40) ||
      (fromChat.title &&
        !GENERIC_PLACEHOLDER_TITLES.has(fromChat.title.toLowerCase()) &&
        fromChat.description &&
        fromChat.description.length >= 40),
  )

  if (!hasGoodAiDraft && params.hasAuthToken && cleanedIssue.length >= 5) {
    try {
      const prepared = await prepareCaseDraft({
        language_code: params.language,
        citizen_message: cleanedIssue,
        location: params.addressHint
          ? { broad_locality: params.addressHint, citizen_confirmed: true }
          : undefined,
      })
      const prepTitle = prepared.title?.trim() ?? ''
      const prepDesc = prepared.description?.trim() ?? ''

      // Never replace a specific title with generic placeholders like "Civic grievance draft"
      if (
        prepTitle.length >= 5 &&
        !GENERIC_PLACEHOLDER_TITLES.has(prepTitle.toLowerCase()) &&
        buildSmartTitle(cleanedIssue) === cleanedIssue
      ) {
        title = prepTitle
      }
      // Only adopt prepared description if it is meaningfully detailed (not merely echoing short citizen text)
      if (
        prepDesc.length > cleanedIssue.length + 25 &&
        prepDesc.length >= 40
      ) {
        description = prepDesc
      }
      categoryHint = prepared.suggested_subcategory || prepared.suggested_category_id || undefined
      departmentHint = departmentHint || prepared.suggested_department_code || undefined
    } catch {
      // Keep smart detailed synthesis
    }
  }

  return {
    title: title.slice(0, 200),
    description: description.slice(0, 5000),
    categoryHint,
    departmentHint,
  }
}

const CATALOG_MATCH_STOPWORDS = new Set([
  'the',
  'and',
  'for',
  'our',
  'from',
  'this',
  'that',
  'with',
  'have',
  'has',
  'had',
  'never',
  'been',
  'are',
  'was',
  'were',
  'will',
  'would',
  'into',
  'not',
  'there',
  'their',
  'your',
  'you',
  'about',
  'causing',
  'please',
  'request',
  'requesting',
  'kindly',
  'issue',
  'issues',
  'problem',
  'problems',
  'service',
  'services',
  'facility',
  'facilities',
  'department',
  'public',
  'civic',
  'concern',
  'concerns',
  'grievance',
  'complaint',
  'proper',
  'severe',
  'daily',
  'ongoing',
  'near',
  'area',
  'ensure',
  'lack',
  'introduce',
  'scheduled',
  'route',
  'help',
  'need',
  'needs',
])

function tokenizeUnicodeWords(text: string): string[] {
  return text
    .toLowerCase()
    .split(/[^\p{L}\p{N}\p{M}]+/u)
    .map((tok) => tok.trim())
    .filter((tok) => tok.length >= 2)
}

function hasWholePhrase(phraseTokens: string[], paddedQuery: string): boolean {
  if (phraseTokens.length === 0) return false
  return paddedQuery.includes(` ${phraseTokens.join(' ')} `)
}

export function matchCategoryFromCatalog(
  issueText: string,
  categories: CategoryMasterItem[],
  hints?: { categoryHint?: string; departmentHint?: string },
): CategoryMasterItem | null {
  if (categories.length === 0) return null

  // Resolve strictly against authoritative catalog fields (no hardcoded keyword rule tables);
  // semantic sorting and classification are performed by the backend LLM.
  const combined = [hints?.categoryHint, hints?.departmentHint, cleanCitizenIssueStatement(issueText)]
    .filter(Boolean)
    .join(' ')
    .toLowerCase()

  const rawQueryTokens = tokenizeUnicodeWords(combined)
  if (rawQueryTokens.length === 0) return null
  const paddedQuery = ` ${rawQueryTokens.join(' ')} `
  const queryTokenSet = new Set(
    rawQueryTokens.filter((tok) => tok.length >= 3 && !CATALOG_MATCH_STOPWORDS.has(tok)),
  )

  let bestItem: CategoryMasterItem | null = null
  let bestScore = 0

  for (const cat of categories) {
    const catList = tokenizeUnicodeWords(cat.category_name)
    const subList = tokenizeUnicodeWords(cat.subcategory)
    const deptList = tokenizeUnicodeWords(cat.responsible_department_name)

    const catTokenSet = new Set(catList.filter((t) => t.length >= 3 && !CATALOG_MATCH_STOPWORDS.has(t)))
    const subTokenSet = new Set(subList.filter((t) => t.length >= 3 && !CATALOG_MATCH_STOPWORDS.has(t)))
    const deptTokenSet = new Set(deptList.filter((t) => t.length >= 3 && !CATALOG_MATCH_STOPWORDS.has(t)))
    let score = 0

    if (hasWholePhrase(subList, paddedQuery)) score += 12
    if (hasWholePhrase(catList, paddedQuery)) score += 8
    if (hasWholePhrase(deptList, paddedQuery)) score += 6
    for (const tok of queryTokenSet) {
      if (subTokenSet.has(tok)) score += 5
      else if (catTokenSet.has(tok)) score += 4
      else if (deptTokenSet.has(tok)) score += 3
    }

    if (score > bestScore) {
      bestScore = score
      bestItem = cat
    }
  }

  return bestScore > 0 && bestItem ? bestItem : null
}

const STREET_LOCALITY_SUFFIX_RE =
  /^\s+(?:road|rd|street|st|lane|chowk|nagar|colony|park|vihar|pur|pura|wadi|peth|layout|society|marg|cross|sector|phase)\b/i

function escapeRegexLiteral(value: string): string {
  return value.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
}

function scoreJurisdictionCandidate(lowerText: string, candidateName: string): number {
  const normalized = candidateName
    .toLowerCase()
    .replace(/[()]/g, ' ')
    .replace(/\s+/g, ' ')
    .trim()
  if (!normalized || normalized.length < 3) return 0

  const strippedParenthetical = candidateName
    .toLowerCase()
    .replace(/\([^)]*\)/g, ' ')
    .replace(/\s+/g, ' ')
    .trim()

  const variants = Array.from(
    new Set(
      [candidateName.toLowerCase().trim(), normalized, strippedParenthetical].filter(
        (v) => v.length >= 3,
      ),
    ),
  )

  let bestScore = 0
  for (const variant of variants) {
    const pattern = new RegExp(`(?<![\\p{L}\\p{N}])${escapeRegexLiteral(variant)}(?![\\p{L}\\p{N}])`, 'giu')
    for (const match of lowerText.matchAll(pattern)) {
      const start = match.index ?? 0
      const end = start + match[0].length
      const before = lowerText.slice(0, start)
      const after = lowerText.slice(end)

      // Guard against street/locality names like "Bharat Nagar" matching Ahilyanagar ("Nagar")
      // or "<Taluka> Road" matching Road as a street suffix.
      if (variant === 'nagar' && /[\p{L}\p{N}]\s+$/u.test(before)) {
        continue
      }
      if (STREET_LOCALITY_SUFFIX_RE.test(after)) {
        continue
      }

      const isExplicitTaluka = /^\s+(?:taluka|tehsil|tahsil|subdistrict|तालुका)\b/iu.test(after)
      const score = (isExplicitTaluka ? 100 : 50) + variant.length
      if (score > bestScore) {
        bestScore = score
      }
    }
  }
  return bestScore
}

export function matchJurisdictionFromText(
  text: string | null | undefined,
  jurisdictions: JurisdictionItem[],
): JurisdictionItem | null {
  if (!text || jurisdictions.length === 0) return null
  const lower = text.toLowerCase().replace(/\s+/g, ' ')

  let bestMatch: JurisdictionItem | null = null
  let bestScore = 0

  for (const j of jurisdictions) {
    let score = scoreJurisdictionCandidate(lower, j.name)
    if (score === 0) {
      const codeSuffix = j.jurisdiction_code.split(/[-_]/).pop()?.trim().toLowerCase() ?? ''
      if (codeSuffix.length >= 3) {
        const suffixScore = scoreJurisdictionCandidate(lower, codeSuffix)
        if (suffixScore > 0) {
          score = Math.max(10, suffixScore - 20)
        }
      }
    }
    if (score > bestScore) {
      bestScore = score
      bestMatch = j
    }
  }
  return bestMatch
}

export async function tryAutoDetectCurrentAddress(
  language: LanguageCode,
  canCallReverseApi: boolean,
): Promise<DetectedLocationResult> {
  if (typeof navigator === 'undefined' || !('geolocation' in navigator)) {
    return { locationOn: false, permissionState: 'unavailable' }
  }

  if ('permissions' in navigator && typeof navigator.permissions?.query === 'function') {
    try {
      const perm = await navigator.permissions.query({ name: 'geolocation' })
      if (perm.state === 'denied') {
        return { locationOn: false, permissionState: 'denied' }
      }
    } catch {
      // Continue with getCurrentPosition if permissions.query is unsupported
    }
  }

  let errorCode: number | null = null
  const pos = await new Promise<GeolocationPosition | null>((resolve) => {
    try {
      navigator.geolocation.getCurrentPosition(
        (position) => resolve(position),
        (err) => {
          errorCode = err?.code ?? null
          resolve(null)
        },
        { enableHighAccuracy: true, timeout: 10000, maximumAge: 0 },
      )
    } catch {
      resolve(null)
    }
  })

  if (!pos) {
    return {
      locationOn: false,
      permissionState: errorCode === 1 ? 'denied' : 'unavailable',
    }
  }

  const latitude = Math.round(pos.coords.latitude * 1_000_000) / 1_000_000
  const longitude = Math.round(pos.coords.longitude * 1_000_000) / 1_000_000
  const accuracyMetres =
    typeof pos.coords.accuracy === 'number' && Number.isFinite(pos.coords.accuracy)
      ? Math.round(pos.coords.accuracy * 100) / 100
      : null
  const capturedAt = new Date(pos.timestamp || Date.now()).toISOString()

  let addressText: string | undefined
  let fullDisplayAddress: string | undefined

  if (canCallReverseApi) {
    try {
      const rev = await reverseGeocodeCoordinates({ latitude, longitude, language })
      if (rev.found && rev.result) {
        fullDisplayAddress = rev.result.display_address
        addressText = formatReadableAddressFromReverse(
          rev.result.display_address,
          rev.result.locality_hint,
        )
      }
    } catch {
      // Fall through to Nominatim direct lookup
    }
  }

  if (!addressText && typeof fetch === 'function') {
    try {
      const url = `https://nominatim.openstreetmap.org/reverse?format=jsonv2&lat=${latitude.toFixed(
        6,
      )}&lon=${longitude.toFixed(6)}&accept-language=${encodeURIComponent(language)}`
      const res = await fetch(url, { headers: { Accept: 'application/json' } })
      if (res.ok) {
        const data = (await res.json()) as {
          display_name?: string
          address?: {
            road?: string
            suburb?: string
            neighbourhood?: string
            village?: string
            town?: string
            city?: string
          }
        }
        fullDisplayAddress = data.display_name || undefined
        const structuredParts = [
          data.address?.road,
          data.address?.neighbourhood || data.address?.suburb,
          data.address?.village || data.address?.town || data.address?.city,
        ].filter((p): p is string => Boolean(p && p.trim()))
        addressText = formatReadableAddressFromReverse(
          data.display_name,
          structuredParts.join(', '),
        )
      }
    } catch {
      // Ignore fallback network failure
    }
  }

  return {
    locationOn: true,
    permissionState: 'granted',
    gpsLocation: {
      latitude,
      longitude,
      accuracyMetres,
      capturedAt,
      displayAddress: fullDisplayAddress ?? addressText ?? null,
    },
    addressText,
    fullDisplayAddress,
  }
}
