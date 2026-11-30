import axe from 'axe-core'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { LocaleProvider } from '../../i18n/LocaleContext'
import { setAuthClientForTests } from '../../services/authService'
import { SupervisorReviewQueue } from './SupervisorReviewQueue'

describe('O14 SupervisorReviewQueue', () => {
  afterEach(() => {
    cleanup()
    setAuthClientForTests(null)
    vi.restoreAllMocks()
  })

  it('loads supervisor queue, approves resolution, and passes axe check', async () => {
    setAuthClientForTests({
      signInWithOtp: vi.fn(),
      getSession: vi.fn().mockResolvedValue({
        data: { session: { access_token: 'tok', user: { id: '1', email: 'sup@gov.in' } } },
        error: null,
      }),
      signOut: vi.fn(),
      onAuthStateChange: vi.fn().mockReturnValue({ data: { subscription: { unsubscribe: vi.fn() } } }),
      exchangeCodeForSession: vi.fn(),
      verifyOtp: vi.fn(),
    })

    vi.spyOn(globalThis, 'fetch')
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            filter_mode: 'pending_review',
            total: 1,
            items: [
              {
                id: 'g-14',
                tracking_ref: 'LS-2026-REV1',
                title: 'Drainage cover replaced',
                canonical_status: 'RESOLUTION_PENDING_REVIEW',
                status_label: 'Resolution Pending Review',
                priority: 'HIGH',
                version: 2,
                department_id: null,
                department_name: 'Sanitation',
                taluka_name: 'Nanded',
                assigned_officer_id: 'off-1',
                sla_due_at: null,
                updated_at: '2026-11-30T10:00:00Z',
              },
            ],
          }),
          { status: 200 },
        ),
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            grievance_id: 'g-14',
            tracking_ref: 'LS-2026-REV1',
            decision: 'APPROVE_RESOLUTION',
            from_status: 'RESOLUTION_PENDING_REVIEW',
            to_status: 'RESOLVED',
            status_label: 'Resolved',
            status_history_id: 'h-14',
            resolved_at: '2026-11-30T11:00:00Z',
            closed_at: null,
            updated_at: '2026-11-30T11:00:00Z',
          }),
          { status: 200 },
        ),
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            filter_mode: 'pending_review',
            total: 0,
            items: [],
          }),
          { status: 200 },
        ),
      )

    const { container } = render(
      <LocaleProvider isAuthenticated>
        <SupervisorReviewQueue />
      </LocaleProvider>,
    )

    await waitFor(() => {
      expect(screen.getByText('LS-2026-REV1')).toBeTruthy()
    })

    const results = await axe.run(container, { rules: { 'color-contrast': { enabled: false } } })
    expect(results.violations).toHaveLength(0)

    fireEvent.click(screen.getByRole('button', { name: 'Review case' }))
    fireEvent.change(screen.getByLabelText(/Decision rationale/), {
      target: { value: 'Inspection report confirmed fix' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Approve resolution' }))

    await waitFor(() => {
      expect(screen.getByRole('status')).toBeTruthy()
    })
  })
})
