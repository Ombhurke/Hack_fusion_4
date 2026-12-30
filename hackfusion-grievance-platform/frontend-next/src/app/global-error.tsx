'use client'

export default function GlobalError({
  error,
  reset,
}: {
  error: Error & { digest?: string }
  reset: () => void
}) {
  return (
    <html lang="en">
      <body style={{ fontFamily: 'Inter, system-ui, sans-serif', padding: '2rem', background: '#f0f8ff', color: '#12263a' }}>
        <main role="alert" style={{ maxWidth: '28rem', margin: '4rem auto', padding: '1.5rem', background: '#f7fbff', border: '1px solid #cde0f2', borderRadius: '12px' }}>
          <h1 style={{ fontSize: '1.25rem', fontWeight: 600, margin: 0 }}>Unable to load LokSuno</h1>
          <p style={{ fontSize: '0.875rem', color: '#526f8c', marginTop: '0.75rem' }}>
            {error.message || 'An unexpected error occurred.'}
          </p>
          <button
            type="button"
            onClick={() => reset()}
            style={{ marginTop: '1rem', padding: '0.5rem 1rem', borderRadius: '6px', border: 'none', background: '#1d5b79', color: '#f0f8ff', fontWeight: 500, cursor: 'pointer' }}
          >
            Reload
          </button>
        </main>
      </body>
    </html>
  )
}
