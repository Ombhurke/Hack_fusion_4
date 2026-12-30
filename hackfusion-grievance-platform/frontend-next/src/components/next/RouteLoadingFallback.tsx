'use client'

import { usePathname } from 'next/navigation'
import { getOfficerNavItems } from '@/features/officer-portal/officerNav'
import { getCachedOfficerIsAdmin } from '@/features/officer-portal/officerScopeCache'

export function RouteLoadingFallback() {
  const path = usePathname() || '/'
  const isOfficer =
    path.startsWith('/officer') && path !== '/officer/profile' && path !== '/officer/settings'
  const isAssistant = path.startsWith('/assistant') || path.startsWith('/portal/assistant')
  const isMap = path.startsWith('/citizen/map') || path.startsWith('/portal/map')
  const officerNavItems = isOfficer
    ? getOfficerNavItems(path, { isAdmin: getCachedOfficerIsAdmin() })
    : []

  return (
    <div
      role="status"
      aria-live="polite"
      aria-label="Loading page"
      className="min-h-screen bg-[var(--ls-canvas)] text-[var(--ls-ink)]"
    >
      <header className="relative z-30 border-b border-[var(--ls-divider)] bg-[var(--ls-surface)]">
        <div className="flex min-h-14 items-center justify-between px-4 py-2 sm:px-6">
          <span className="ls-serif text-xl font-semibold text-[var(--ls-brand)]">LokSuno</span>
        </div>
      </header>
      <div className="flex min-h-[calc(100vh-3.6rem)]">
        <aside className="hidden w-60 shrink-0 border-r border-[var(--ls-divider)] bg-[var(--ls-surface-subtle)] px-3 py-4 lg:block">
          <div className="space-y-4">
            <div className="border-b border-[var(--ls-divider)] px-2 pb-2.5">
              <p className="text-xs font-semibold text-[var(--ls-ink)]">
                {isOfficer ? 'OFFICER WORKSPACE' : 'CITIZEN WORKSPACE'}
              </p>
              <p className="mt-0.5 text-[11px] text-[var(--ls-muted)]">
                Maharashtra Civic Redressal
              </p>
            </div>
            {isOfficer ? (
              <nav className="space-y-1 text-sm font-medium">
                {officerNavItems.map((item) => (
                  <div
                    key={item.id}
                    className={`rounded-[var(--ls-radius-control)] border-l-[3px] px-3 py-2 ${
                      item.active
                        ? 'border-[var(--ls-brand)] bg-[var(--ls-selected)] font-semibold text-[var(--ls-ink)]'
                        : 'border-transparent text-[var(--ls-ink-secondary)]'
                    }`}
                  >
                    {item.label}
                  </div>
                ))}
              </nav>
            ) : (
              <>
                <nav className="space-y-1 text-sm font-medium">
                  <div className="rounded-[var(--ls-radius-control)] px-3 py-2 text-[var(--ls-ink-secondary)]">
                    Home
                  </div>
                  <div className="rounded-[var(--ls-radius-control)] px-3 py-2 text-[var(--ls-ink-secondary)]">
                    Report an issue
                  </div>
                  <div className="rounded-[var(--ls-radius-control)] px-3 py-2 text-[var(--ls-ink-secondary)]">
                    My grievances
                  </div>
                </nav>
                <div className="space-y-1 border-t border-[var(--ls-divider)] pt-3 text-sm font-medium">
                  <div
                    className={`rounded-[var(--ls-radius-control)] border-l-[3px] px-3 py-2 ${
                      isAssistant
                        ? 'border-[var(--ls-brand)] bg-[var(--ls-selected)] font-semibold text-[var(--ls-ink)]'
                        : 'border-transparent text-[var(--ls-ink-secondary)]'
                    }`}
                  >
                    AI Assistant
                  </div>
                  <div
                    className={`rounded-[var(--ls-radius-control)] border-l-[3px] px-3 py-2 ${
                      isMap
                        ? 'border-[var(--ls-brand)] bg-[var(--ls-selected)] font-semibold text-[var(--ls-ink)]'
                        : 'border-transparent text-[var(--ls-ink-secondary)]'
                    }`}
                  >
                    Map View
                  </div>
                </div>
              </>
            )}
          </div>
        </aside>
        <main className="ls-workspace-pattern-bg min-w-0 flex-1 px-4 py-5 sm:px-6 lg:px-8">
          <div className="motion-safe:animate-pulse mx-auto max-w-[1360px] space-y-6">
            <div className="h-24 space-y-3 rounded-[var(--ls-radius-panel)] border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-6">
              <div className="h-3 w-28 rounded bg-[var(--ls-hover)]" />
              <div className="h-6 w-56 rounded bg-[var(--ls-hover)]" />
            </div>
            <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
              {[0, 1, 2, 3].map((i) => (
                <div
                  key={i}
                  className="h-28 space-y-3 rounded-[var(--ls-radius-panel)] border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-5"
                >
                  <div className="h-3 w-24 rounded bg-[var(--ls-hover)]" />
                  <div className="h-7 w-16 rounded bg-[var(--ls-selected)]" />
                </div>
              ))}
            </div>
            <div className="h-64 space-y-4 rounded-[var(--ls-radius-panel)] border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-6">
              <div className="h-5 w-48 rounded bg-[var(--ls-hover)]" />
              <div className="h-4 w-full rounded bg-[var(--ls-hover)]" />
              <div className="h-4 w-5/6 rounded bg-[var(--ls-hover)]" />
            </div>
          </div>
        </main>
      </div>
      <span className="sr-only">Loading...</span>
    </div>
  )
}
