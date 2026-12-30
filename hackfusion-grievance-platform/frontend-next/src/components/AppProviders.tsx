'use client'

import { Component, type ErrorInfo, type ReactNode, Suspense, lazy, useEffect, useState } from 'react'
import Link from 'next/link'
import { usePathname, useRouter, useSearchParams } from 'next/navigation'
import { AccessibilityProvider } from '@/accessibility/AccessibilityContext'
import {
  navigateSpa,
  registerNextRouterNavigate,
  resumePendingTour,
  startApprovedTour,
} from '@/features/ai-support/tourEngine'
import { LocaleProvider } from '@/i18n/LocaleContext'
import { getCurrentCitizenSession, subscribeCitizenAuthState } from '@/services/authService'
import { ThemeProvider } from '@/theme/ThemeContext'

const CitizenSupportCompanion = lazy(() =>
  import('@/features/ai-support/CitizenSupportCompanion').then((m) => ({
    default: m.CitizenSupportCompanion,
  })),
)

interface BoundaryState {
  hasError: boolean
  errorMessage: string
}

class AppErrorBoundary extends Component<{ children: ReactNode }, BoundaryState> {
  state: BoundaryState = { hasError: false, errorMessage: '' }

  static getDerivedStateFromError(error: Error): BoundaryState {
    return {
      hasError: true,
      errorMessage: error.message || 'An unexpected rendering error occurred.',
    }
  }

  componentDidCatch(error: Error, info: ErrorInfo): void {
    if (process.env.NODE_ENV !== 'production') {
      console.error('LokSuno UI error boundary caught error:', error, info)
    }
  }

  render() {
    if (this.state.hasError) {
      return (
        <main className="flex min-h-screen items-center justify-center bg-[var(--ls-canvas)] px-4 py-12 text-[var(--ls-ink)]">
          <div
            role="alert"
            className="w-full max-w-md space-y-4 rounded-[var(--ls-radius-dialog)] border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-6"
          >
            <h1 className="text-xl font-semibold text-[var(--ls-ink)]">
              Unable to load this screen
            </h1>
            <p className="text-sm text-[var(--ls-muted)]">{this.state.errorMessage}</p>
            <div className="flex flex-wrap gap-3 pt-1">
              <button
                type="button"
                onClick={() => window.location.reload()}
                className="rounded-[var(--ls-radius-control)] bg-[var(--ls-brand)] px-4 py-2 text-sm font-medium text-[var(--ls-on-brand)] hover:bg-[var(--ls-brand-hover)]"
              >
                Reload page
              </button>
              <Link
                href="/"
                className="rounded-[var(--ls-radius-control)] border border-[var(--ls-border-strong)] px-4 py-2 text-sm font-medium text-[var(--ls-ink)] hover:bg-[var(--ls-hover)]"
              >
                Return Home
              </Link>
            </div>
          </div>
        </main>
      )
    }
    return this.props.children
  }
}

const STATIC_DOWNLOAD_EXT_RE = /\.(txt|pdf|png|jpe?g|webp|svg|glb|json|csv|zip)$/i

function CitizenCompanionHost({ isAuthenticated }: { isAuthenticated: boolean }) {
  const rawPathname = usePathname() || '/'
  const searchParams = useSearchParams()
  const pathname =
    rawPathname.length > 1 && rawPathname.endsWith('/')
      ? rawPathname.slice(0, -1)
      : rawPathname || '/'
  const search = searchParams?.toString() ?? ''
  const rawCitizenView = (searchParams?.get('view') ?? '').trim().toLowerCase()

  const hasInlineSahayakSurface =
    (pathname === '/portal' &&
      (!rawCitizenView || rawCitizenView === 'dashboard' || rawCitizenView === 'assistant')) ||
    pathname.startsWith('/assistant') ||
    pathname.startsWith('/portal/assistant')

  const isAuthUtilityRoute =
    pathname.startsWith('/login') ||
    pathname.startsWith('/register') ||
    pathname.startsWith('/forgot-password') ||
    pathname.startsWith('/reset-password') ||
    pathname.startsWith('/auth/confirm') ||
    pathname.startsWith('/auth/callback')

  const showCitizenCompanion =
    !pathname.startsWith('/admin') &&
    !pathname.startsWith('/officer') &&
    !isAuthUtilityRoute &&
    !hasInlineSahayakSurface

  useEffect(() => {
    if (showCitizenCompanion) {
      void resumePendingTour(isAuthenticated)
    }
  }, [showCitizenCompanion, pathname, search, isAuthenticated])

  if (!showCitizenCompanion) return null

  return (
    <Suspense fallback={null}>
      <CitizenSupportCompanion
        hideLauncherButton={pathname.startsWith('/portal/grievances/')}
        onNavigateRoute={navigateSpa}
        onStartTour={(tourId, lang) => {
          void startApprovedTour(tourId, lang, {
            isAuthenticated,
            onNavigate: navigateSpa,
          })
        }}
      />
    </Suspense>
  )
}

export function AppProviders({ children }: { children: ReactNode }) {
  const router = useRouter()
  const rawPathname = usePathname() || '/'
  const pathname =
    rawPathname.length > 1 && rawPathname.endsWith('/')
      ? rawPathname.slice(0, -1)
      : rawPathname || '/'
  const [isAuthenticated, setIsAuthenticated] = useState(false)

  // Wire Next.js App Router navigation into navigateSpa() and internal <a> clicks.
  useEffect(() => {
    registerNextRouterNavigate((route: string) => {
      router.push(route)
    })

    const handleInternalLinkClick = (ev: MouseEvent) => {
      if (
        ev.defaultPrevented ||
        ev.button !== 0 ||
        ev.metaKey ||
        ev.ctrlKey ||
        ev.shiftKey ||
        ev.altKey
      ) {
        return
      }
      const target = ev.target as HTMLElement | null
      const anchor = target?.closest('a[href]') as HTMLAnchorElement | null
      if (!anchor) return
      if (anchor.target && anchor.target !== '_self') return
      if (anchor.hasAttribute('download')) return
      const hrefAttr = anchor.getAttribute('href')
      if (
        !hrefAttr ||
        hrefAttr.startsWith('#') ||
        hrefAttr.startsWith('mailto:') ||
        hrefAttr.startsWith('tel:')
      ) {
        return
      }
      try {
        const parsed = new URL(anchor.href, window.location.origin)
        if (parsed.origin !== window.location.origin) return
        if (parsed.pathname.startsWith('/api/')) return
        if (STATIC_DOWNLOAD_EXT_RE.test(parsed.pathname)) return
        ev.preventDefault()
        const nextUrl = `${parsed.pathname}${parsed.search}${parsed.hash}`
        if (nextUrl === `${window.location.pathname}${window.location.search}${window.location.hash}`) {
          return
        }
        router.push(nextUrl)
      } catch {
        // Allow browser default for malformed URLs
      }
    }

    document.addEventListener('click', handleInternalLinkClick)
    return () => {
      document.removeEventListener('click', handleInternalLinkClick)
      registerNextRouterNavigate(null)
    }
  }, [router])

  useEffect(() => {
    let active = true
    void getCurrentCitizenSession().then((session) => {
      if (active) {
        setIsAuthenticated(Boolean(session?.isAuthenticated))
      }
    })
    const unsubscribe = subscribeCitizenAuthState((session) => {
      if (active) {
        setIsAuthenticated(Boolean(session?.isAuthenticated))
      }
    })
    return () => {
      active = false
      unsubscribe()
    }
  }, [])

  const isStaffSurface = pathname.startsWith('/admin') || pathname.startsWith('/officer')
  const portalSurface = isStaffSurface ? 'staff' : 'citizen'

  return (
    <AccessibilityProvider>
      <ThemeProvider defaultSurface={portalSurface}>
        <LocaleProvider>
          <AppErrorBoundary>
            {children}
            <Suspense fallback={null}>
              <CitizenCompanionHost isAuthenticated={isAuthenticated} />
            </Suspense>
          </AppErrorBoundary>
        </LocaleProvider>
      </ThemeProvider>
    </AccessibilityProvider>
  )
}
