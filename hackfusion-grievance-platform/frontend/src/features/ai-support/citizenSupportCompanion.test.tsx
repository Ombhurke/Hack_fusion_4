import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { CitizenSupportCompanion } from './CitizenSupportCompanion'

describe('CitizenSupportCompanion (A07)', () => {
  beforeEach(() => {
    window.sessionStorage.clear()
    window.history.replaceState({}, '', '/?view=my_grievances')
  })

  afterEach(() => {
    cleanup()
    vi.restoreAllMocks()
  })

  it('expands, sends message via real API contract, preserves conversation on minimise/reopen, and handles human handoff consent', async () => {
    const fetchMock = vi.fn(async (url: RequestInfo | URL) => {
      const urlStr = String(url)
      if (urlStr.endsWith('/sessions')) {
        return new Response(
          JSON.stringify({
            session_id: '11111111-1111-1111-1111-111111111111',
            owner_type: 'anonymous',
            preferred_language: 'en',
            anonymous_session_token: 'anon-tok-123',
            expires_at: '2026-12-01T23:00:00Z',
            messages: [],
          }),
          { status: 201 },
        )
      }
      if (urlStr.endsWith('/messages')) {
        return new Response(
          JSON.stringify({
            message_id: '22222222-2222-2222-2222-222222222222',
            session_id: '11111111-1111-1111-1111-111111111111',
            intent: 'support.app_navigation',
            confidence_band: 'high',
            clarification_needed: false,
            reply: 'Open My Grievances and click Download PDF.',
            language: 'en',
            citations: [
              {
                document_id: 'guide-tracking-and-receipts',
                title: 'LokSuno Citizen Guide: Tracking Grievances & PDF Receipts',
                citation_label: 'Guide v2.0',
                source_origin: 'loksuno_application',
                source_url_or_route: '/?view=my_grievances',
              },
            ],
            suggested_actions: [
              { topic_id: 'my_grievances', label: 'My Grievances', route: '/?view=my_grievances' },
            ],
            tool_executions: [],
            emergency_bypass_triggered: false,
            handoff_recommended: false,
            provider_used: 'gemini',
            model_used: 'gemini-3.5-flash-lite',
            fallback_used: false,
            trace_id: 'tr_123',
          }),
          { status: 200 },
        )
      }
      if (urlStr.endsWith('/handoff')) {
        return new Response(
          JSON.stringify({
            ticket_id: '33333333-3333-3333-3333-333333333333',
            session_id: '11111111-1111-1111-1111-111111111111',
            request_type: 'human_handoff',
            status: 'QUEUED',
            summary: 'Citizen requested help',
            preferred_language: 'en',
            honest_status_note: 'Human support request queued.',
            created_at: '2026-12-01T21:00:00Z',
            updated_at: '2026-12-01T21:00:00Z',
          }),
          { status: 201 },
        )
      }
      return new Response('{}', { status: 404 })
    })
    vi.stubGlobal('fetch', fetchMock)

    render(<CitizenSupportCompanion />)

    // Launcher opens companion
    fireEvent.click(screen.getByRole('button', { name: /Open LokSuno Support Assistant/i }))
    expect(screen.getByText('My Grievances')).toBeInTheDocument()
    expect(screen.getByText('Explain my grievance status')).toBeInTheDocument()

    // Send a message
    const input = screen.getByPlaceholderText('Ask LokSuno Sahayak...')
    fireEvent.change(input, { target: { value: 'How do I download my receipt?' } })
    fireEvent.click(screen.getByRole('button', { name: 'Send' }))

    await waitFor(() => {
      expect(screen.getByText('Open My Grievances and click Download PDF.')).toBeInTheDocument()
    })
    expect(
      screen.getByText('Source: LokSuno Citizen Guide: Tracking Grievances & PDF Receipts'),
    ).toBeInTheDocument()

    // Minimise & reopen preserves conversation
    fireEvent.click(screen.getByRole('button', { name: /Minimise assistant/i }))
    expect(screen.queryByPlaceholderText('Ask LokSuno Sahayak...')).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: /Open LokSuno Support Assistant/i }))
    expect(screen.getByText('Open My Grievances and click Download PDF.')).toBeInTheDocument()

    // Human support requires explicit consent
    fireEvent.click(screen.getByRole('button', { name: /Talk to a person/i }))
    fireEvent.click(screen.getByRole('button', { name: 'Join Human Support Queue' }))
    expect(
      screen.getByText('Please confirm consent to share your conversation summary.'),
    ).toBeInTheDocument()

    fireEvent.click(screen.getByRole('checkbox'))
    fireEvent.click(screen.getByRole('button', { name: 'Join Human Support Queue' }))
    await waitFor(() => {
      expect(screen.getByText('Status: QUEUED')).toBeInTheDocument()
    })
  })
})
