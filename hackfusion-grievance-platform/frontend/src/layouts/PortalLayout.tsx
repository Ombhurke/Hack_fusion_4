import React from 'react'
import type { PortalRoute } from '../types/citizen'

interface PortalLayoutProps {
  activeRoute: PortalRoute
  showNavigation: boolean
  onNavigate: (route: PortalRoute) => void
  onSignOut: () => void
  children: React.ReactNode
}

export const PortalLayout: React.FC<PortalLayoutProps> = ({
  activeRoute,
  showNavigation,
  onNavigate,
  onSignOut,
  children,
}) => {
  const navItems: { id: Exclude<PortalRoute, 'grievance_detail'>; label: string }[] = [
    { id: 'dashboard', label: 'Dashboard' },
    { id: 'new_grievance', label: 'New Grievance' },
    { id: 'my_grievances', label: 'My Grievances' },
    { id: 'profile', label: 'Profile' },
  ]

  return (
    <div className="min-h-screen bg-slate-50 text-slate-900">
      <a
        href="#main-content"
        className="sr-only focus:not-sr-only focus:fixed focus:left-4 focus:top-4 focus:z-50 focus:rounded focus:bg-blue-700 focus:px-3 focus:py-2 focus:text-xs focus:font-medium focus:text-white"
      >
        Skip to main content
      </a>

      <header className="border-b border-slate-200 bg-white">
        <div className="mx-auto flex max-w-5xl flex-wrap items-center justify-between gap-4 px-4 py-3.5 sm:px-6">
          <div>
            <span className="block text-base font-semibold tracking-tight text-slate-900">
              LokSuno
            </span>
            <span className="block text-xs text-slate-600">Citizen Grievance Portal</span>
          </div>

          {showNavigation ? (
            <nav aria-label="Citizen navigation" className="flex flex-wrap items-center gap-1.5">
              {navItems.map((item) => {
                const isActive =
                  activeRoute === item.id ||
                  (item.id === 'my_grievances' && activeRoute === 'grievance_detail')
                return (
                  <button
                    key={item.id}
                    type="button"
                    onClick={() => onNavigate(item.id)}
                    className={`rounded-md px-3 py-1.5 text-sm font-medium transition-colors ${
                      isActive
                        ? 'bg-slate-900 text-white'
                        : 'text-slate-700 hover:bg-slate-100 hover:text-slate-900'
                    }`}
                  >
                    {item.label}
                  </button>
                )
              })}
              <button
                type="button"
                onClick={onSignOut}
                className="rounded-md border border-slate-200 bg-white px-3 py-1.5 text-sm font-medium text-slate-700 hover:bg-slate-100 hover:text-slate-900"
              >
                Sign Out
              </button>
            </nav>
          ) : (
            <button
              type="button"
              onClick={onSignOut}
              className="rounded-md border border-slate-200 bg-white px-3 py-1.5 text-sm font-medium text-slate-700 hover:bg-slate-100 hover:text-slate-900"
            >
              Sign Out
            </button>
          )}
        </div>
      </header>

      <main id="main-content" className="mx-auto max-w-5xl px-4 py-6 sm:px-6 sm:py-8">
        {children}
      </main>
    </div>
  )
}
