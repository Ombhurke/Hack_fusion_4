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

  it('renders LokSuno Citizen Grievance Portal login page and blocks protected navigation when signed out', async () => {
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
      expect(screen.getByRole('heading', { name: 'LokSuno' })).toBeInTheDocument()
    })
    expect(screen.getByText('Citizen Grievance Portal')).toBeInTheDocument()
    expect(
      screen.getByText("We'll send a secure sign-in link to your email. No password needed."),
    ).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Send Login Link' })).toBeInTheDocument()
    expect(screen.queryByRole('navigation', { name: 'Citizen navigation' })).not.toBeInTheDocument()
  })
})
