import { render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import App from './App'
import { setAuthClientForTests } from './services/authService'

describe('LokSuno App Entry & Protected Boundary', () => {
  afterEach(() => {
    setAuthClientForTests(null)
    vi.restoreAllMocks()
    window.history.replaceState({}, '', '/')
  })

  it('renders redesigned LokSuno Civic Home landing page on root route', async () => {
    window.history.replaceState({}, '', '/')
    render(<App />)

    expect(
      await screen.findByRole('heading', { name: 'Report it. Follow it.' }, { timeout: 12000 }),
    ).toBeInTheDocument()
    for (const link of screen.getAllByRole('link', { name: 'Report an issue' })) {
      expect(link).toHaveAttribute('href', '/login?returnTo=%2Fportal%2Freport')
    }
    expect(screen.getAllByRole('button', { name: 'Ask Sahayak' }).length).toBeGreaterThan(0)
    expect(screen.getByRole('heading', { name: 'What do you want to report?' })).toBeInTheDocument()
    for (const link of screen.getAllByRole('link', { name: 'Services' })) {
      expect(link).toHaveAttribute('href', '/services')
    }
    expect(screen.queryByText('Marathi · Hindi · English Intake')).not.toBeInTheDocument()
    expect(screen.queryByText('Agentic Redressal')).not.toBeInTheDocument()
  })

  it('renders dedicated authentication page at /login without exposing officer sign-in mode', async () => {
    window.history.replaceState({}, '', '/login')
    setAuthClientForTests({
      signInWithOtp: vi.fn().mockResolvedValue({ data: { user: null, session: null }, error: null }),
      getSession: vi.fn().mockResolvedValue({ data: { session: null }, error: null }),
      signOut: vi.fn().mockResolvedValue({ error: null }),
      onAuthStateChange: vi.fn().mockReturnValue({
        data: { subscription: { unsubscribe: vi.fn() } },
      }),
      exchangeCodeForSession: vi.fn().mockResolvedValue({ data: { session: null }, error: null }),
      verifyOtp: vi.fn().mockResolvedValue({ data: { session: null }, error: null }),
    })

    render(<App />)

    await waitFor(() => {
      expect(screen.getByRole('heading', { name: 'Citizen Sign In' })).toBeInTheDocument()
    })
    expect(screen.queryByRole('tab', { name: 'Officer / Admin Sign In' })).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Continue with Google' })).toBeInTheDocument()
    expect(screen.getByLabelText('Email address')).toBeInTheDocument()
    expect(screen.getByLabelText('Password')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Sign In' })).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Forgot password?' })).toHaveAttribute(
      'href',
      '/forgot-password',
    )
  })

  it('renders LokSuno Citizen Grievance Portal login page at /portal and blocks protected navigation when signed out', async () => {
    window.history.replaceState({}, '', '/portal')
    setAuthClientForTests({
      signInWithOtp: vi.fn().mockResolvedValue({ data: { user: null, session: null }, error: null }),
      getSession: vi.fn().mockResolvedValue({ data: { session: null }, error: null }),
      signOut: vi.fn().mockResolvedValue({ error: null }),
      onAuthStateChange: vi.fn().mockReturnValue({
        data: { subscription: { unsubscribe: vi.fn() } },
      }),
      exchangeCodeForSession: vi.fn().mockResolvedValue({ data: { session: null }, error: null }),
      verifyOtp: vi.fn().mockResolvedValue({ data: { session: null }, error: null }),
    })

    render(<App />)

    await waitFor(
      () => {
        expect(screen.getByRole('heading', { name: 'Citizen Sign In' })).toBeInTheDocument()
      },
      { timeout: 5000 },
    )
    expect(screen.getByRole('button', { name: 'Continue with Google' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Sign In' })).toBeInTheDocument()
    expect(screen.queryByRole('navigation', { name: 'Citizen navigation' })).not.toBeInTheDocument()
  })
})
