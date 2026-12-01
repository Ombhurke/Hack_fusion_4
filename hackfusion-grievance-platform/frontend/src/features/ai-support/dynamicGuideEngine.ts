import { driver, type Driver } from 'driver.js'
import 'driver.js/dist/driver.css'
import { getRegisteredAppElement } from './appIntelligence'
import type { DynamicGuideAction } from './supportTypes'
import { waitForSupportTarget } from './tourEngine'

let activeDriver: Driver | null = null

export function clearActiveHighlight(): void {
  if (activeDriver) {
    try {
      activeDriver.destroy()
    } catch {
      // Ignore cleanup errors
    }
    activeDriver = null
  }
}

function findElementSafely(targetId: string): HTMLElement | null {
  if (typeof document === 'undefined') return null
  // Validate targetId contains only safe semantic characters (no arbitrary CSS/JS)
  if (!/^[a-zA-Z0-9._-]+$/.test(targetId)) {
    return null
  }
  const byAttr = document.querySelector<HTMLElement>(`[data-support-target="${targetId}"]`)
  if (byAttr) return byAttr

  // Fallback: match registered element's accessible_name on visible interactive controls
  const reg = getRegisteredAppElement(targetId)
  if (reg) {
    const candidates = document.querySelectorAll<HTMLElement>('button, a[href], input, select, h1, h2')
    for (const el of candidates) {
      if (el.closest('[data-support-companion-root="true"]')) continue
      const label = (el.getAttribute('aria-label') || el.textContent || '').trim()
      if (label.toLowerCase() === reg.accessible_name.toLowerCase()) {
        return el
      }
    }
  }
  return null
}

/**
 * Execute a validated DynamicGuideAction on the live DOM using driver.js.
 * Never executes arbitrary JS/CSS and never auto-clicks consequential actions.
 */
export async function executeDynamicGuideAction(
  action: DynamicGuideAction,
  options: {
    onMissingTarget?: (targetId: string) => void
    onClear?: () => void
  } = {},
): Promise<boolean> {
  if (action.action === 'clear_highlight' || action.action === 'stop' || action.action === 'complete') {
    clearActiveHighlight()
    options.onClear?.()
    return true
  }

  if (action.action === 'navigate' && action.route) {
    if (action.route.startsWith('/') && typeof window !== 'undefined') {
      window.location.assign(action.route)
      return true
    }
    return false
  }

  if (!action.target_id || !/^[a-zA-Z0-9._-]+$/.test(action.target_id)) {
    if (action.target_id) options.onMissingTarget?.(action.target_id)
    return false
  }

  let el = findElementSafely(action.target_id)
  if (!el) {
    el = await waitForSupportTarget(action.target_id, 2000)
  }
  if (!el) {
    options.onMissingTarget?.(action.target_id)
    return false
  }

  if (typeof el.scrollIntoView === 'function') {
    el.scrollIntoView({ behavior: 'smooth', block: 'center' })
  }

  if (action.action === 'scroll_to_element') {
    return true
  }

  clearActiveHighlight()
  const reg = getRegisteredAppElement(action.target_id)
  const title = reg?.accessible_name ?? action.target_id
  const desc = action.expected_outcome
    ? `${action.explanation} (Next: ${action.expected_outcome})`
    : action.explanation

  activeDriver = driver({
    showProgress: false,
    allowClose: true,
    allowKeyboardControl: true,
    steps: [
      {
        element: el,
        popover: {
          title,
          description: desc,
        },
      },
    ],
    onDestroyed: () => {
      activeDriver = null
    },
  })
  activeDriver.drive()
  return true
}
