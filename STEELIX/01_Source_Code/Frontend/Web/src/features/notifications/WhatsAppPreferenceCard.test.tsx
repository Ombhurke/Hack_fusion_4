import { describe, expect, it, vi, beforeEach } from 'vitest'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import {
  WhatsAppPreferenceCard,
  formatWhatsAppApiError,
  normalizePhoneInput,
} from './WhatsAppPreferenceCard'

vi.mock('../../services/authService', () => ({
  getCurrentAccessToken: vi.fn().mockResolvedValue('test-token'),
}))

describe('WhatsAppPreferenceCard', () => {
  beforeEach(() => {
    vi.restoreAllMocks()
  })

  it('parses structured FastAPI 422 errors without [object Object]', () => {
    const parsed = formatWhatsAppApiError(
      {
        detail: [
          {
            type: 'value_error',
            loc: ['body', 'whatsapp_e164'],
            msg: 'Value error, Phone number must be valid E.164 format (e.g. +919876543210).',
          },
        ],
      },
      'Fallback',
    )
    expect(parsed).toContain('whatsapp_e164')
    expect(parsed).toContain('E.164')
    expect(parsed).not.toContain('[object Object]')
    expect(formatWhatsAppApiError({ detail: { message: 'Unavailable' } }, 'Fallback')).toBe(
      'Unavailable',
    )
    expect(normalizePhoneInput(' +91 98765-43210 ')).toBe('+919876543210')
  })

  it('shows a real error + Retry when preference fetch fails instead of empty defaults', async () => {
    vi.spyOn(globalThis, 'fetch').mockResolvedValueOnce(
      new Response(JSON.stringify({ detail: 'Database unavailable right now.' }), {
        status: 503,
        headers: { 'Content-Type': 'application/json' },
      }),
    )

    render(<WhatsAppPreferenceCard />)

    await waitFor(() => {
      expect(screen.getByRole('alert')).toHaveTextContent('Database unavailable right now.')
    })
    expect(screen.getByRole('button', { name: 'Retry' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Save Preferences' })).not.toBeInTheDocument()
  })

  it('validates E.164 before submit and starts WhatsApp ownership verification cleanly', async () => {
    const fetchMock = vi.spyOn(globalThis, 'fetch')
    fetchMock.mockResolvedValueOnce(
      new Response(
        JSON.stringify({
          whatsapp_e164: null,
          whatsapp_verified: false,
          whatsapp_opt_in: false,
          whatsapp_opted_out_at: null,
          preferred_language: 'en',
          milestone_events_enabled: true,
          verification_requests_enabled: true,
        }),
        { status: 200, headers: { 'Content-Type': 'application/json' } },
      ),
    )
    fetchMock.mockResolvedValueOnce(
      new Response(
        JSON.stringify({
          status: 'unverified',
          whatsapp_e164: null,
          expires_at: null,
          verified_at: null,
          business_number: '+15551234567',
        }),
        { status: 200, headers: { 'Content-Type': 'application/json' } },
      ),
    )

    render(<WhatsAppPreferenceCard />)

    const input = await screen.findByPlaceholderText('+919876543210')
    fireEvent.change(input, { target: { value: '98765' } })
    expect(screen.getByText(/Use international E\.164 format/i)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Save Preferences' })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Verify via WhatsApp' })).toBeDisabled()
    expect(fetchMock).toHaveBeenCalledTimes(2)

    // Valid E.164 enables verification challenge flow
    fetchMock.mockResolvedValueOnce(
      new Response(
        JSON.stringify({
          status: 'pending',
          whatsapp_e164: '+919876543210',
          verification_code: 'LS-WA-ABCD234567',
          expires_at: new Date(Date.now() + 600_000).toISOString(),
          business_number: '+15551234567',
          already_verified: false,
        }),
        { status: 200, headers: { 'Content-Type': 'application/json' } },
      ),
    )
    fireEvent.change(input, { target: { value: '+91 98765 43210' } })
    fireEvent.click(screen.getByRole('button', { name: 'Verify via WhatsApp' }))

    await waitFor(() => {
      expect(screen.getByText('LS-WA-ABCD234567')).toBeInTheDocument()
    })
    expect(screen.getByText('Pending')).toBeInTheDocument()
    expect(screen.getByText('+15551234567')).toBeInTheDocument()
  })

  it('renders structured 422 errors cleanly on PUT without [object Object]', async () => {
    const fetchMock = vi.spyOn(globalThis, 'fetch')
    fetchMock
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            whatsapp_e164: '+919876543210',
            whatsapp_verified: false,
            whatsapp_opt_in: false,
            whatsapp_opted_out_at: null,
            preferred_language: 'en',
            milestone_events_enabled: true,
            verification_requests_enabled: true,
          }),
          { status: 200, headers: { 'Content-Type': 'application/json' } },
        ),
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            status: 'expired',
            whatsapp_e164: '+919876543210',
            expires_at: new Date(Date.now() - 60_000).toISOString(),
            verified_at: null,
            business_number: null,
          }),
          { status: 200, headers: { 'Content-Type': 'application/json' } },
        ),
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            detail: [{ loc: ['body', 'whatsapp_e164'], msg: 'Value error, Invalid E.164.' }],
          }),
          { status: 422, headers: { 'Content-Type': 'application/json' } },
        ),
      )

    render(<WhatsAppPreferenceCard />)

    await waitFor(() => {
      expect(screen.getByText('Expired')).toBeInTheDocument()
    })
    fireEvent.click(screen.getByRole('button', { name: 'Save Preferences' }))

    await waitFor(() => {
      expect(screen.getByText('whatsapp_e164: Invalid E.164.')).toBeInTheDocument()
    })
    expect(document.body.textContent).not.toContain('[object Object]')
  })

  it('shows explicit Unavailable status when migration or display number is not ready', async () => {
    vi.spyOn(globalThis, 'fetch')
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            whatsapp_e164: '+919876543210',
            whatsapp_verified: false,
            whatsapp_opt_in: false,
            whatsapp_opted_out_at: null,
            preferred_language: 'en',
            milestone_events_enabled: true,
            verification_requests_enabled: true,
          }),
          { status: 200, headers: { 'Content-Type': 'application/json' } },
        ),
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            status: 'unavailable',
            verification_available: false,
            unavailable_reason: 'WhatsApp verification requires migration 20261228001200 to be applied.',
            whatsapp_e164: '+919876543210',
            expires_at: null,
            verified_at: null,
            business_number: null,
          }),
          { status: 200, headers: { 'Content-Type': 'application/json' } },
        ),
      )

    render(<WhatsAppPreferenceCard />)

    await waitFor(() => {
      expect(screen.getByText('Unavailable')).toBeInTheDocument()
    })
    expect(screen.getByText(/migration 20261228001200/i)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Verify via WhatsApp' })).not.toBeInTheDocument()
  })
})
