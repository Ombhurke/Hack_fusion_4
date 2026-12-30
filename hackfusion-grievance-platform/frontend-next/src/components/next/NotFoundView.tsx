'use client'

import Link from 'next/link'
import { usePathname } from 'next/navigation'
import { PublicLayout } from '@/layouts/PublicLayout'

export function NotFoundView() {
  const pathname = usePathname() || '/unknown'

  return (
    <PublicLayout activePath={pathname}>
      <div className="mx-auto flex w-full max-w-lg flex-1 items-center justify-center px-4 py-16">
        <div className="w-full space-y-4 rounded-[var(--ls-radius-dialog)] border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-6 text-center">
          <p className="text-xs font-medium text-[var(--ls-brand)]">404 · Route Not Found</p>
          <h1 className="text-xl font-semibold text-[var(--ls-ink)]">Page not found</h1>
          <p className="text-sm text-[var(--ls-muted)]">
            The requested path{' '}
            <code className="rounded bg-[var(--ls-surface-subtle)] px-1.5 py-0.5 text-xs">
              {pathname}
            </code>{' '}
            does not exist in LokSuno.
          </p>
          <div className="flex justify-center gap-3 pt-2">
            <Link
              href="/"
              className="rounded-[var(--ls-radius-control)] bg-[var(--ls-brand)] px-4 py-2 text-sm font-medium text-[var(--ls-on-brand)] hover:bg-[var(--ls-brand-hover)]"
            >
              Return Home
            </Link>
            <Link
              href="/services"
              className="rounded-[var(--ls-radius-control)] border border-[var(--ls-border-strong)] px-4 py-2 text-sm font-medium text-[var(--ls-ink)] hover:bg-[var(--ls-hover)]"
            >
              Browse Services
            </Link>
          </div>
        </div>
      </div>
    </PublicLayout>
  )
}
