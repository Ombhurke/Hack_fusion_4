'use client'

import Link from 'next/link'
import { useEffect } from 'react'

export default function AppError({
  error,
  reset,
}: {
  error: Error & { digest?: string }
  reset: () => void
}) {
  useEffect(() => {
    if (process.env.NODE_ENV !== 'production') {
      console.error('LokSuno Next.js route error:', error)
    }
  }, [error])

  return (
    <main className="flex min-h-screen items-center justify-center bg-[var(--ls-canvas)] px-4 py-12 text-[var(--ls-ink)]">
      <div
        role="alert"
        className="w-full max-w-md space-y-4 rounded-[var(--ls-radius-dialog)] border border-[var(--ls-divider)] bg-[var(--ls-surface)] p-6"
      >
        <h1 className="text-xl font-semibold text-[var(--ls-ink)]">
          Unable to load this screen
        </h1>
        <p className="text-sm text-[var(--ls-muted)]">
          {error.message || 'An unexpected rendering error occurred.'}
        </p>
        <div className="flex flex-wrap gap-3 pt-1">
          <button
            type="button"
            onClick={() => reset()}
            className="rounded-[var(--ls-radius-control)] bg-[var(--ls-brand)] px-4 py-2 text-sm font-medium text-[var(--ls-on-brand)] hover:bg-[var(--ls-brand-hover)]"
          >
            Try again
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
