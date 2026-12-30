import {
  lookupCachedOrDict,
  shouldSkipTranslation,
  translateStringsBatch,
} from './translationService'

const SKIP_TAGS = new Set([
  'SCRIPT',
  'STYLE',
  'NOSCRIPT',
  'SVG',
  'MATH',
  'CANVAS',
  'CODE',
  'PRE',
  'TEMPLATE',
  'TEXTAREA',
  'IFRAME',
])

const SKIP_SELECTOR =
  '.notranslate, [translate="no"], [contenteditable="true"], [data-private-content="true"], [data-sensitive="true"], .ls-private-content, #loksuno-google-translate-element'

const TRANSLATABLE_ATTRS = ['placeholder', 'title', 'aria-label', 'alt'] as const

interface TrackedTextEntry {
  original: string
  applied: string
}

interface TrackedAttrEntry {
  original: string
  applied: string
}

const textNodeState = new WeakMap<Text, TrackedTextEntry>()
const attrState = new WeakMap<Element, Map<string, TrackedAttrEntry>>()

let trackedTextNodes = new Set<Text>()
let trackedElements = new Set<Element>()

let activeLang = 'en'
let observer: MutationObserver | null = null
let activeAbort: AbortController | null = null
let scanTimer: ReturnType<typeof setTimeout> | null = null
let epoch = 0
let isMutating = false

function isInsideSkippedElement(node: Node | null): boolean {
  let el: Element | null =
    node instanceof Element ? node : node?.parentElement ?? null
  while (el) {
    if (SKIP_TAGS.has(el.tagName)) return true
    if (el.matches(SKIP_SELECTOR)) return true
    // Skip option labels inside LanguageSelector (they already have .notranslate on select)
    el = el.parentElement
  }
  return false
}

function preserveEdgeWhitespace(raw: string, translated: string): string {
  const leading = raw.match(/^\s*/)?.[0] ?? ''
  const trailing = raw.match(/\s*$/)?.[0] ?? ''
  return `${leading}${translated.trim()}${trailing}`
}

function collectTranslatableItems(root: ParentNode): {
  textNodes: Array<{ node: Text; original: string }>
  attrTargets: Array<{ el: Element; attr: string; original: string }>
} {
  const textNodes: Array<{ node: Text; original: string }> = []
  const attrTargets: Array<{ el: Element; attr: string; original: string }> = []

  // 1. Collect text nodes via TreeWalker
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT, {
    acceptNode(node) {
      if (!(node instanceof Text)) return NodeFilter.FILTER_REJECT
      const parent = node.parentElement
      if (!parent) return NodeFilter.FILTER_REJECT
      if (isInsideSkippedElement(parent)) return NodeFilter.FILTER_REJECT
      const value = node.nodeValue ?? ''
      if (!value.trim()) return NodeFilter.FILTER_SKIP
      return NodeFilter.FILTER_ACCEPT
    },
  })

  let currentNode = walker.nextNode()
  while (currentNode) {
    const textNode = currentNode as Text
    const currentValue = textNode.nodeValue ?? ''
    const state = textNodeState.get(textNode)

    let original = currentValue
    if (state) {
      if (currentValue === state.applied) {
        original = state.original
      } else {
        // React updated this node's text dynamically; treat new text as the new original
        original = currentValue
        textNodeState.set(textNode, { original, applied: currentValue })
      }
    }

    if (!shouldSkipTranslation(original)) {
      textNodes.push({ node: textNode, original })
    }
    currentNode = walker.nextNode()
  }

  // 2. Collect readable attributes (placeholder, title, aria-label, alt)
  const attrSelector = TRANSLATABLE_ATTRS.map((a) => `[${a}]`).join(',')
  const elements: Element[] = []
  if (root instanceof Element && root.matches(attrSelector)) {
    elements.push(root)
  }
  root.querySelectorAll(attrSelector).forEach((el) => elements.push(el))

  for (const el of elements) {
    if (isInsideSkippedElement(el)) continue
    let map = attrState.get(el)
    for (const attr of TRANSLATABLE_ATTRS) {
      if (!el.hasAttribute(attr)) continue
      const currentVal = el.getAttribute(attr) ?? ''
      if (!currentVal.trim()) continue
      const prev = map?.get(attr)
      let original = currentVal
      if (prev) {
        if (currentVal === prev.applied) {
          original = prev.original
        } else {
          original = currentVal
          map!.set(attr, { original, applied: currentVal })
        }
      }
      if (!shouldSkipTranslation(original)) {
        attrTargets.push({ el, attr, original })
      }
    }
    if (map && map.size > 0) {
      trackedElements.add(el)
    }
  }

  return { textNodes, attrTargets }
}

function applyTextTranslation(node: Text, original: string, translated: string): void {
  const nextVal = preserveEdgeWhitespace(original, translated)
  textNodeState.set(node, { original, applied: nextVal })
  trackedTextNodes.add(node)
  if (node.nodeValue !== nextVal) {
    node.nodeValue = nextVal
  }
}

function applyAttrTranslation(el: Element, attr: string, original: string, translated: string): void {
  let map = attrState.get(el)
  if (!map) {
    map = new Map()
    attrState.set(el, map)
  }
  const nextVal = preserveEdgeWhitespace(original, translated)
  map.set(attr, { original, applied: nextVal })
  trackedElements.add(el)
  if (el.getAttribute(attr) !== nextVal) {
    el.setAttribute(attr, nextVal)
  }
}

async function scanAndTranslate(lang: string, currentEpoch: number): Promise<void> {
  if (typeof document === 'undefined' || !document.body) return
  if (lang === 'en' || currentEpoch !== epoch) return

  const { textNodes, attrTargets } = collectTranslatableItems(document.body)
  if (textNodes.length === 0 && attrTargets.length === 0) return

  const missingSet = new Set<string>()

  // Pass 1: apply instant offline/cached hits immediately (0ms, no flicker)
  isMutating = true
  try {
    for (const item of textNodes) {
      const hit = lookupCachedOrDict(item.original, lang)
      if (hit !== null) {
        applyTextTranslation(item.node, item.original, hit)
      } else {
        missingSet.add(item.original.trim())
      }
    }
    for (const item of attrTargets) {
      const hit = lookupCachedOrDict(item.original, lang)
      if (hit !== null) {
        applyAttrTranslation(item.el, item.attr, item.original, hit)
      } else {
        missingSet.add(item.original.trim())
      }
    }
  } finally {
    isMutating = false
  }

  if (missingSet.size === 0 || currentEpoch !== epoch) return

  // Pass 2: fetch live translations for remaining strings
  const fetched = await translateStringsBatch(Array.from(missingSet), lang, {
    signal: activeAbort?.signal,
  })
  if (fetched.size === 0 || currentEpoch !== epoch) return

  isMutating = true
  try {
    for (const item of textNodes) {
      if (!item.node.isConnected) continue
      const tx = fetched.get(item.original.trim())
      if (tx !== undefined) {
        // Ensure React hasn't replaced text with something different while fetching
        const state = textNodeState.get(item.node)
        const now = item.node.nodeValue ?? ''
        if (now === item.original || (state && now === state.applied)) {
          applyTextTranslation(item.node, item.original, tx)
        }
      }
    }
    for (const item of attrTargets) {
      if (!item.el.isConnected) continue
      const tx = fetched.get(item.original.trim())
      if (tx !== undefined) {
        const state = attrState.get(item.el)?.get(item.attr)
        const now = item.el.getAttribute(item.attr) ?? ''
        if (now === item.original || (state && now === state.applied)) {
          applyAttrTranslation(item.el, item.attr, item.original, tx)
        }
      }
    }
  } finally {
    isMutating = false
  }
}

function scheduleScan(): void {
  if (activeLang === 'en') return
  if (scanTimer) clearTimeout(scanTimer)
  const myEpoch = epoch
  const myLang = activeLang
  scanTimer = setTimeout(() => {
    scanTimer = null
    void scanAndTranslate(myLang, myEpoch)
  }, 80)
}

function restoreAllOriginalText(): void {
  isMutating = true
  try {
    for (const node of Array.from(trackedTextNodes)) {
      if (!node.isConnected) continue
      const state = textNodeState.get(node)
      if (state && node.nodeValue === state.applied && state.original !== state.applied) {
        node.nodeValue = state.original
      }
      textNodeState.delete(node)
    }
    trackedTextNodes = new Set()

    for (const el of Array.from(trackedElements)) {
      if (!el.isConnected) continue
      const map = attrState.get(el)
      if (!map) continue
      map.forEach((state, attr) => {
        if (el.getAttribute(attr) === state.applied && state.original !== state.applied) {
          el.setAttribute(attr, state.original)
        }
      })
      attrState.delete(el)
    }
    trackedElements = new Set()
  } finally {
    isMutating = false
  }
}

export function stopDomTranslation(restore = true): void {
  epoch += 1
  if (scanTimer) {
    clearTimeout(scanTimer)
    scanTimer = null
  }
  if (activeAbort) {
    activeAbort.abort()
    activeAbort = null
  }
  if (observer) {
    observer.disconnect()
    observer = null
  }
  activeLang = 'en'
  if (restore) {
    restoreAllOriginalText()
  }
}

/**
 * Starts React-19-safe whole-page DOM translation for any non-English language.
 * Mutates only Text.nodeValue and readable attributes (placeholder/title/aria-label/alt)
 * without inserting <font> wrapper elements, keeping React reconciliation intact.
 */
export function startDomTranslation(lang: string): void {
  if (typeof document === 'undefined' || !document.body) return
  if (!lang || lang === 'en') {
    stopDomTranslation(true)
    return
  }

  // Always restore original English before applying a new target language
  // so language switches (e.g. ta -> gu, or hi -> mr) stay 100% accurate.
  if (activeLang !== lang) {
    restoreAllOriginalText()
  }

  epoch += 1
  if (activeAbort) {
    activeAbort.abort()
  }
  activeAbort = typeof AbortController !== 'undefined' ? new AbortController() : null
  activeLang = lang

  const myEpoch = epoch
  // Run initial pass synchronously for offline/cached strings, then fetch misses asynchronously
  void scanAndTranslate(lang, myEpoch)

  if (!observer && typeof MutationObserver !== 'undefined') {
    observer = new MutationObserver((mutations) => {
      if (isMutating) return
      let shouldRescan = false
      for (const m of mutations) {
        if (m.type === 'childList' && m.addedNodes.length > 0) {
          shouldRescan = true
          break
        }
        if (m.type === 'characterData') {
          shouldRescan = true
          break
        }
        if (m.type === 'attributes') {
          shouldRescan = true
          break
        }
      }
      if (shouldRescan) {
        scheduleScan()
      }
    })

    observer.observe(document.body, {
      childList: true,
      subtree: true,
      characterData: true,
      attributes: true,
      attributeFilter: [...TRANSLATABLE_ATTRS],
    })
  }
}

export function triggerDomTranslationRescan(): void {
  if (activeLang !== 'en') {
    scheduleScan()
  }
}
