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

  it('renders LokSuno Sky Tear landing page on root route', async () => {
    window.history.replaceState({}, '', '/')
    render(<App />)

    expect(await screen.findByText('LokSuno', {}, { timeout: 5000 })).toBeInTheDocument()
    expect(screen.getByText('Marathi · Hindi · English Intake')).toBeInTheDocument()
    expect(screen.getByText('Agentic Redressal')).toBeInTheDocument()
    expect(screen.getByText('for Every Citizen')).toBeInTheDocument()
    expect(screen.getByText('Turn Complaints Into')).toBeInTheDocument()
    expect(screen.getByText('Accountable Action')).toBeInTheDocument()
  })

  it('renders dedicated authentication page at /login with Citizen and Officer/Admin sign-in modes', async () => {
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
      expect(screen.getByRole('tab', { name: 'Citizen Sign In' })).toBeInTheDocument()
    })
    expect(screen.getByRole('tab', { name: 'Officer / Admin Sign In' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Continue with Google' })).toBeInTheDocument()
    expect(screen.getByLabelText('Email address')).toBeInTheDocument()
    expect(screen.getByLabelText('Password')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Sign In' })).toBeInTheDocument()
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
        expect(screen.getByRole('heading', { name: 'LokSuno' })).toBeInTheDocument()
      },
      { timeout: 5000 },
    )
    expect(screen.getByText('Citizen Grievance Portal')).toBeInTheDocument()
    expect(
      screen.getByText("We'll send a secure sign-in link to your email. No password needed."),
    ).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Send Login Link' })).toBeInTheDocument()
    expect(screen.queryByRole('navigation', { name: 'Citizen navigation' })).not.toBeInTheDocument()
  })
})
