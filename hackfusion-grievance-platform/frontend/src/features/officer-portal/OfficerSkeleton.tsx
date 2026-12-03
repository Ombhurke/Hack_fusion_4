import { getOfficerNavItems } from './officerNav'

interface OfficerSkeletonProps {
  label?: string
}

interface OfficerShellSkeletonProps extends OfficerSkeletonProps {
  activePath?: string
}

export function OfficerContentSkeleton({ label = 'Loading...' }: OfficerSkeletonProps) {
  return (
    <div
      role="status"
      aria-live="polite"
      aria-label={label}
      className="space-y-6 animate-pulse"
    >
      <div className="h-24 rounded-xl border border-[#e5e5e5] bg-white p-6 space-y-3">
        <div className="h-3 w-28 rounded bg-[#e5e5e5]" />
        <div className="h-6 w-56 rounded bg-[#e5e5e5]" />
      </div>
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
        {[0, 1, 2, 3].map((i) => (
          <div key={i} className="h-28 rounded-xl border border-[#e5e5e5] bg-white p-5 space-y-3">
            <div className="h-3 w-24 rounded bg-[#e5e5e5]" />
            <div className="h-7 w-16 rounded bg-[#14213d]/15" />
          </div>
        ))}
      </div>
      <div className="h-64 rounded-xl border border-[#e5e5e5] bg-white p-6 space-y-4">
        <div className="h-5 w-48 rounded bg-[#e5e5e5]" />
        <div className="h-4 w-full rounded bg-[#e5e5e5]" />
        <div className="h-4 w-5/6 rounded bg-[#e5e5e5]" />
        <div className="h-4 w-2/3 rounded bg-[#e5e5e5]" />
      </div>
      <span className="sr-only">{label}</span>
    </div>
  )
}

export function OfficerShellSkeleton({
  label = 'Loading...',
  activePath,
}: OfficerShellSkeletonProps) {
  const currentPath =
    activePath ?? (typeof window !== 'undefined' ? window.location.pathname : '/officer')
  const navItems = getOfficerNavItems(currentPath)

  return (
    <div className="min-h-screen bg-[var(--ls-canvas)] text-[var(--ls-ink)]">
      <header className="relative z-30 border-b-2 border-[var(--ls-border-strong)] bg-[var(--ls-surface)]">
        <div className="flex min-h-16 items-center justify-between px-4 py-2 sm:px-6">
          <span className="ls-serif text-xl font-bold text-[var(--ls-brand-800)]">LokSuno</span>
        </div>
      </header>
      <div className="flex min-h-[calc(100vh-4.1rem)]">
        <aside className="hidden w-62 shrink-0 border-r border-[var(--ls-border)] bg-[var(--ls-surface-paper)] px-3 py-5 lg:block">
          <div className="space-y-4">
            <div className="border-b border-[var(--ls-border)] px-3 pb-2.5">
              <p className="text-[11px] font-bold uppercase tracking-widest text-[var(--ls-ink)]">
                OFFICER WORKSPACE
              </p>
              <p className="mt-0.5 text-[11px] text-[var(--ls-muted)]">
                Nanded Municipal Corporation
              </p>
            </div>
            <nav className="space-y-1 text-sm font-medium">
              {navItems.map((item) => (
                <div
                  key={item.id}
                  className={`rounded-md px-3 py-2 ${
                    item.active
                      ? 'border-l-4 border-[#fca311] bg-[var(--ls-brand-800)] text-white'
                      : 'text-[var(--ls-ink)]'
                  }`}
                >
                  {item.label}
                </div>
              ))}
            </nav>
          </div>
        </aside>
        <main className="ls-workspace-pattern-bg min-w-0 flex-1 px-4 py-6 sm:px-6 lg:px-8">
          <div className="mx-auto max-w-[1360px]">
            <OfficerContentSkeleton label={label} />
          </div>
        </main>
      </div>
    </div>
  )
}
