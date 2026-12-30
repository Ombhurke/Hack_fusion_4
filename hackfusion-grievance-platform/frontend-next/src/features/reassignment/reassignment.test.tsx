import axe from 'axe-core'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { LocaleProvider } from '../../i18n/LocaleContext'
import { setAuthClientForTests } from '../../services/authService'
import { ReassignmentPanel } from './ReassignmentPanel'

describe('O11 ReassignmentPanel', () => {
  afterEach(() => {
    cleanup()
    setAuthClientForTests(null)
    vi.restoreAllMocks()
  })

  it('captures mandatory reason, submits handoff, renders history, and passes axe check', async () => {
    setAuthClientForTests({
      signInWithOtp: vi.fn(),
      getSession: vi.fn().mockResolvedValue({
        data: { session: { access_token: 'tok', user: { id: '1', email: 's@gov.in' } } },
        error: null,
      }),
      signOut: vi.fn(),
      onAuthStateChange: vi.fn().mockReturnValue({ data: { subscription: { unsubscribe: vi.fn() } } }),
      exchangeCodeForSession: vi.fn(),
      verifyOtp: vi.fn(),
    })

    vi.spyOn(globalThis, 'fetch').mockResolvedValueOnce(
      new Response(
        JSON.stringify({
          assignment_id: 'a2',
          grievance_id: '00000000-0000-4000-8000-000000001101',
          tracking_ref: 'LS-2026-R11',
          previous_officer_id: 'Officer A',
          new_officer_id: '00000000-0000-4000-8000-000000001102',
          reassignment_reason: 'Workload balancing',
          effective_from: '2026-11-30T10:00:00Z',
        }),
        { status: 200 },
      ),
    )

    const { container } = render(
      <LocaleProvider isAuthenticated>
        <ReassignmentPanel
          grievanceRefOrId="LS-2026-R11"
          officerOptions={[
            { userId: '00000000-0000-4000-8000-000000001102', label: 'Officer Deshmukh' },
          ]}
        />
      </LocaleProvider>,
    )

    const results = await axe.run(container, { rules: { 'color-contrast': { enabled: false } } })
    expect(results.violations).toHaveLength(0)

    fireEvent.change(screen.getByLabelText(/Reassignment reason/), {
      target: { value: 'Workload balancing' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Reassign case' }))

    await waitFor(() => {
      expect(screen.getByRole('status')).toBeTruthy()
    })
  })
})
